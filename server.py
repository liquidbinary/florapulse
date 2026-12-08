"""FastAPI server for the Plant Health Monitor web dashboard."""

import csv
import io
import json
import os
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Optional

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from analyzer import align_before_to_after, analyze_with_gemini, compute_cv_metrics, render_spectrum_view
from camera import CameraManager
from storage import SNAPSHOTS_DIR, delete_check, get_history, init_storage, save_check

BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")

app = FastAPI(title="Plant Health Monitor")
camera = CameraManager()

GROW_NOTES_PATH = os.path.join(BASE_DIR, "data", "grow_notes.txt")


def _load_grow_notes() -> str:
    if os.path.isfile(GROW_NOTES_PATH):
        with open(GROW_NOTES_PATH, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def _save_grow_notes(notes: str) -> None:
    os.makedirs(os.path.dirname(GROW_NOTES_PATH), exist_ok=True)
    with open(GROW_NOTES_PATH, "w", encoding="utf-8") as f:
        f.write(notes.strip() + "\n")


APP_SETTINGS_PATH = os.path.join(BASE_DIR, "data", "app_settings.json")


def _load_app_settings() -> dict:
    if os.path.isfile(APP_SETTINGS_PATH):
        try:
            with open(APP_SETTINGS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_app_settings() -> None:
    os.makedirs(os.path.dirname(APP_SETTINGS_PATH), exist_ok=True)
    with open(APP_SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(
            {
                "plant_name": state["plant_name"],
                "auto_interval_min": state["auto_interval_min"],
                "last_auto_snap_ts": state["last_auto_snap_ts"],
            },
            f,
            indent=2,
        )


_saved = _load_app_settings()
state = {
    "plant_name": _saved.get("plant_name") or "My Plant",
    "grow_notes": _load_grow_notes(),
    "gemini_api_key": os.environ.get("GEMINI_API_KEY", ""),
    "auto_interval_min": int(_saved["auto_interval_min"]) if "auto_interval_min" in _saved else 30,
    "last_auto_snap_ts": float(_saved.get("last_auto_snap_ts") or 0.0),
}


class ConnectRequest(BaseModel):
    mode: str
    target: str = "0"


class AnalyzeRequest(BaseModel):
    use_ai: bool = True


class SettingsRequest(BaseModel):
    plant_name: Optional[str] = None
    grow_notes: Optional[str] = None
    gemini_api_key: Optional[str] = None
    auto_interval_min: Optional[int] = None


def _save_snapshot(frame: np.ndarray, prefix: str = "plant") -> str:
    init_storage()
    filename = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.jpg"
    path = os.path.join(SNAPSHOTS_DIR, filename)
    cv2.imwrite(path, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    return filename


def _auto_monitor_loop() -> None:
    while True:
        time.sleep(5)
        try:
            interval = int(state.get("auto_interval_min") or 0)
            if interval <= 0:
                continue
            now = time.time()
            last_run = float(state.get("last_auto_snap_ts") or 0.0)
            if now - last_run >= interval * 60:
                frame = camera.get_frame(include_zoom=False)
                if frame is not None:
                    roi_mask = camera.get_roi_mask(frame.shape[0], frame.shape[1])
                    metrics, _ = compute_cv_metrics(frame, draw_overlay=False, roi_mask=roi_mask)
                    snap = _save_snapshot(frame, prefix="auto")
                    save_check(
                        plant_name=state["plant_name"],
                        source=str(camera.status()["source"]),
                        snapshot_file=snap,
                        cv_metrics=metrics.to_dict(),
                        ai_diagnosis=None,
                    )
                    state["last_auto_snap_ts"] = now
                    _save_app_settings()
                    with open(os.path.join(BASE_DIR, "data", "auto_snap.log"), "a", encoding="utf-8") as lf:
                        lf.write(f"{datetime.now().isoformat()} | OK | {snap} | interval={interval}m\n")
        except Exception as exc:
            try:
                with open(os.path.join(BASE_DIR, "data", "auto_snap.log"), "a", encoding="utf-8") as lf:
                    lf.write(f"{datetime.now().isoformat()} | ERR | {exc}\n")
            except Exception:
                pass


@app.on_event("startup")
def on_startup() -> None:
    init_storage()
    threading.Thread(target=_auto_monitor_loop, daemon=True).start()


@app.get("/api/status")
def api_status():
    frame = camera.get_frame()
    roi_mask = camera.get_roi_mask(frame.shape[0], frame.shape[1]) if frame is not None else None
    cv_metrics = compute_cv_metrics(frame, draw_overlay=False, roi_mask=roi_mask)[0].to_dict() if frame is not None else None
    history = get_history(limit=1)
    return {
        "camera": camera.status(),
        "plant_name": state["plant_name"],
        "grow_notes": state["grow_notes"],
        "gemini_configured": bool((state["gemini_api_key"] or os.environ.get("GEMINI_API_KEY") or "").strip()),
        "auto_interval_min": state["auto_interval_min"],
        "live_cv": cv_metrics,
        "latest_check": history[0] if history else None,
    }


class FlipRequest(BaseModel):
    flip_180: bool


class CameraSettingsRequest(BaseModel):
    flip_180: Optional[bool] = None
    mirror: Optional[bool] = None
    brightness: Optional[int] = None
    contrast: Optional[float] = None
    saturation: Optional[float] = None
    zoom: Optional[float] = None
    pan_x: Optional[float] = None
    pan_y: Optional[float] = None
    resolution: Optional[str] = None
    fps: Optional[int] = None


class RoiRequest(BaseModel):
    cols: int = 6
    rows: int = 4
    cells: list[int] = []


@app.post("/api/camera/connect")
def api_camera_connect(req: ConnectRequest):
    return camera.connect(req.mode, req.target)


@app.post("/api/camera/flip")
def api_camera_flip(req: FlipRequest):
    return camera.set_flip_180(req.flip_180)


@app.post("/api/camera/settings")
def api_camera_settings(req: CameraSettingsRequest):
    return camera.update_settings(
        flip_180=req.flip_180,
        mirror=req.mirror,
        brightness=req.brightness,
        contrast=req.contrast,
        saturation=req.saturation,
        zoom=req.zoom,
        pan_x=req.pan_x,
        pan_y=req.pan_y,
        resolution=req.resolution,
        fps=req.fps,
    )


@app.post("/api/camera/roi")
def api_camera_roi(req: RoiRequest):
    return camera.set_roi(req.cols, req.rows, req.cells)


@app.post("/api/camera/save")
def api_camera_save():
    return camera.save_config()


@app.get("/api/stream")
def api_stream(overlay: bool = False, view: str = "normal"):
    active_view = "mask" if (overlay and view == "normal") else view

    def generate():
        while True:
            frame = camera.get_frame(include_zoom=True)
            if frame is not None:
                if active_view != "normal":
                    roi_mask = camera.get_roi_mask(frame.shape[0], frame.shape[1]) if active_view == "mask" else None
                    frame = render_spectrum_view(frame, view=active_view, roi_mask=roi_mask)
                ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                if ok:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n" + jpg.tobytes() + b"\r\n"
                    )
            time.sleep(0.08)

    return StreamingResponse(generate(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/analyze")
def api_analyze(req: AnalyzeRequest):
    frame = camera.get_frame(include_zoom=False)
    if frame is None:
        return JSONResponse({"ok": False, "error": "No frame available from camera."}, status_code=400)

    roi_mask = camera.get_roi_mask(frame.shape[0], frame.shape[1])
    metrics, _ = compute_cv_metrics(frame, draw_overlay=False, roi_mask=roi_mask)
    snap = _save_snapshot(frame, prefix="check")
    ai_res = None
    if req.use_ai:
        ai_res = analyze_with_gemini(
            frame,
            metrics,
            api_key=state["gemini_api_key"],
            plant_name=state["plant_name"],
            grow_notes=state["grow_notes"],
        )

    record = save_check(
        plant_name=state["plant_name"],
        source=str(camera.status()["source"]),
        snapshot_file=snap,
        cv_metrics=metrics.to_dict(),
        ai_diagnosis=ai_res,
    )
    return {"ok": True, "check": record}


@app.post("/api/analyze-upload")
async def api_analyze_upload(file: UploadFile = File(...), use_ai: bool = Form(True)):
    raw = await file.read()
    arr = np.frombuffer(raw, np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        return JSONResponse({"ok": False, "error": "Could not decode uploaded image."}, status_code=400)

    metrics, _ = compute_cv_metrics(frame, draw_overlay=False)
    snap = _save_snapshot(frame, prefix="upload")
    ai_res = None
    if use_ai:
        ai_res = analyze_with_gemini(
            frame,
            metrics,
            api_key=state["gemini_api_key"],
            plant_name=state["plant_name"],
            grow_notes=state["grow_notes"],
        )

    record = save_check(
        plant_name=state["plant_name"],
        source=f"Upload: {file.filename}",
        snapshot_file=snap,
        cv_metrics=metrics.to_dict(),
        ai_diagnosis=ai_res,
    )
    return {"ok": True, "check": record}


@app.get("/api/history")
def api_history(limit: int = 30):
    checks = get_history(limit=limit)
    growth = None
    real_checks = [c for c in checks if c.get("cv", {}).get("plant_detected")]
    if len(real_checks) >= 2:
        newest = real_checks[0]
        now_dt = datetime.fromisoformat(newest["timestamp"])
        cutoff = now_dt - timedelta(hours=24)
        baseline = next(
            (c for c in reversed(real_checks) if datetime.fromisoformat(c["timestamp"]) >= cutoff),
            real_checks[-1],
        )
        if baseline["id"] == newest["id"]:
            baseline = real_checks[-1]
        base_cov = float(baseline["cv"]["canopy_coverage_pct"] or 0.0)
        new_cov = float(newest["cv"]["canopy_coverage_pct"] or 0.0)
        delta = round(new_cov - base_cov, 2)
        rel_pct = round(((new_cov - base_cov) / base_cov) * 100.0, 1) if base_cov > 0 else 0.0
        growth = {
            "baseline_cov": base_cov,
            "current_cov": new_cov,
            "delta_pct": delta,
            "relative_pct": rel_pct,
        }
    return {"ok": True, "checks": checks, "growth": growth}


@app.delete("/api/checks/{check_id}")
def api_delete_check(check_id: int):
    if not delete_check(check_id):
        return JSONResponse({"ok": False, "error": "Check not found."}, status_code=404)
    return {"ok": True, "deleted_id": check_id}


@app.get("/api/frame.jpg")
def api_live_frame(unzoomed: bool = False):
    frame = camera.get_frame(include_zoom=not unzoomed)
    if frame is None:
        return JSONResponse({"error": "No frame available"}, status_code=404)
    ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        return JSONResponse({"error": "Encode failed"}, status_code=500)
    return Response(content=jpg.tobytes(), media_type="image/jpeg")


@app.get("/api/compare-before.jpg")
def api_compare_before(before_id: int, after_id: str = "live", align: bool = True):
    checks = {c["id"]: c for c in get_history(limit=500)}
    before_c = checks.get(before_id)
    if not before_c or not before_c.get("snapshot_file"):
        return JSONResponse({"error": "Before snapshot not found"}, status_code=404)
    before_path = os.path.join(SNAPSHOTS_DIR, os.path.basename(before_c["snapshot_file"]))
    before_img = cv2.imread(before_path)
    if before_img is None:
        return JSONResponse({"error": "Could not read before snapshot"}, status_code=404)

    if after_id == "live":
        after_img = camera.get_frame(include_zoom=False)
    else:
        after_c = checks.get(int(after_id)) if after_id.isdigit() else None
        if not after_c or not after_c.get("snapshot_file"):
            after_img = None
        else:
            after_img = cv2.imread(os.path.join(SNAPSHOTS_DIR, os.path.basename(after_c["snapshot_file"])))

    if align and after_img is not None:
        out_img = align_before_to_after(before_img, after_img)
    else:
        out_img = before_img

    ok, jpg = cv2.imencode(".jpg", out_img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    if not ok:
        return JSONResponse({"error": "Encode failed"}, status_code=500)
    return Response(content=jpg.tobytes(), media_type="image/jpeg")


@app.get("/api/timelapse")
def api_timelapse(format: str = "gif", fps: int = 8, align: bool = False):
    checks = list(reversed(get_history(limit=500)))
    items = [
        (c, os.path.join(SNAPSHOTS_DIR, os.path.basename(c["snapshot_file"])))
        for c in checks
        if c.get("snapshot_file") and os.path.isfile(os.path.join(SNAPSHOTS_DIR, os.path.basename(c["snapshot_file"])))
    ]
    if not items:
        return JSONResponse({"ok": False, "error": "No saved snapshots yet for a time-lapse."}, status_code=400)

    fps = max(1, min(30, int(fps)))
    # 1920x1080 (1080p Full HD 16:9) for YouTube-ready MP4; 640x360 for lightweight GIF
    target_w, target_h = (1920, 1080) if format.lower() == "mp4" else (640, 360)

    def _fit_frame(bgr: np.ndarray) -> np.ndarray:
        ih, iw = bgr.shape[:2]
        scale = max(target_w / iw, target_h / ih)
        rw, rh = int(round(iw * scale)), int(round(ih * scale))
        resized = cv2.resize(bgr, (rw, rh), interpolation=cv2.INTER_LANCZOS4)
        x0, y0 = (rw - target_w) // 2, (rh - target_h) // 2
        return resized[y0 : y0 + target_h, x0 : x0 + target_w].copy()

    ref_frame = None
    if align:
        last_img = cv2.imread(items[-1][1])
        if last_img is not None:
            ref_frame = _fit_frame(last_img)

    frames_bgr = []
    for c, fpath in items:
        img = cv2.imread(fpath)
        if img is None:
            continue
        if align and ref_frame is not None:
            frame = align_before_to_after(img, ref_frame)
        else:
            frame = _fit_frame(img)

        ts_str = c["timestamp"][:16].replace("T", " ")
        label = f"{c.get('plant_name') or state['plant_name']}  |  {ts_str} UTC"
        cv2.rectangle(frame, (14, target_h - 42), (430, target_h - 12), (10, 16, 12), -1)
        cv2.putText(frame, label, (22, target_h - 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (210, 240, 220), 1, cv2.LINE_AA)
        frames_bgr.append(frame)

    if not frames_bgr:
        return JSONResponse({"ok": False, "error": "No readable snapshots found."}, status_code=400)

    if format.lower() == "mp4":
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        tmp_path = tmp.name
        tmp.close()
        writer = cv2.VideoWriter(tmp_path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (target_w, target_h))
        for f in frames_bgr:
            writer.write(f)
        writer.release()
        with open(tmp_path, "rb") as f:
            data = f.read()
        os.remove(tmp_path)
        return Response(
            content=data,
            media_type="video/mp4",
            headers={"Content-Disposition": 'attachment; filename="florapulse_timelapse.mp4"'},
        )

    pil_frames = [Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)) for f in frames_bgr]
    buf = io.BytesIO()
    pil_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=pil_frames[1:],
        duration=int(1000 / fps),
        loop=0,
    )
    return Response(
        content=buf.getvalue(),
        media_type="image/gif",
        headers={"Content-Disposition": 'attachment; filename="florapulse_timelapse.gif"'},
    )


@app.get("/api/archive")
def api_export_archive():
    checks = list(reversed(get_history(limit=10000)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("checks.json", json.dumps(checks, indent=2))

        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf)
        writer.writerow([
            "id", "timestamp", "plant_name", "source", "snapshot_file",
            "health_score", "canopy_coverage_pct", "green_ratio_pct",
            "yellow_ratio_pct", "brown_ratio_pct", "mean_exg", "mean_gli",
            "brightness", "light_status", "ai_status", "ai_score", "ai_summary",
        ])
        for c in checks:
            cv = c.get("cv") or {}
            ai = c.get("ai") or {}
            writer.writerow([
                c.get("id"), c.get("timestamp"), c.get("plant_name"), c.get("source"),
                c.get("snapshot_file"), cv.get("health_score"), cv.get("canopy_coverage_pct"),
                cv.get("green_ratio_pct"), cv.get("yellow_ratio_pct"), cv.get("brown_ratio_pct"),
                cv.get("mean_exg"), cv.get("mean_gli"), cv.get("brightness"), cv.get("light_status"),
                ai.get("status", ""), ai.get("health_score_ai", ""), ai.get("summary", ""),
            ])
        zf.writestr("checks.csv", csv_buf.getvalue())

        data_dir = os.path.join(BASE_DIR, "data")
        for fname in ("plant_monitor.db", "grow_notes.txt", "app_settings.json", "camera_config.json"):
            fpath = os.path.join(data_dir, fname)
            if os.path.isfile(fpath):
                zf.write(fpath, arcname=fname)

        if os.path.isdir(SNAPSHOTS_DIR):
            for sname in sorted(os.listdir(SNAPSHOTS_DIR)):
                spath = os.path.join(SNAPSHOTS_DIR, sname)
                if os.path.isfile(spath):
                    zf.write(spath, arcname=os.path.join("snapshots", sname))

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="florapulse_archive_{stamp}.zip"'},
    )


@app.post("/api/settings")
def api_settings(req: SettingsRequest):
    if req.plant_name is not None and req.plant_name.strip():
        state["plant_name"] = req.plant_name.strip()
    if req.grow_notes is not None:
        state["grow_notes"] = req.grow_notes.strip()
        _save_grow_notes(state["grow_notes"])
    if req.gemini_api_key is not None:
        state["gemini_api_key"] = req.gemini_api_key.strip()
    if req.auto_interval_min is not None:
        state["auto_interval_min"] = max(0, int(req.auto_interval_min))
    _save_app_settings()
    return {
        "ok": True,
        "plant_name": state["plant_name"],
        "grow_notes": state["grow_notes"],
        "gemini_configured": bool((state["gemini_api_key"] or os.environ.get("GEMINI_API_KEY") or "").strip()),
        "auto_interval_min": state["auto_interval_min"],
    }


@app.get("/api/snapshots/{filename}")
def api_snapshot(filename: str):
    safe_name = os.path.basename(filename)
    path = os.path.join(SNAPSHOTS_DIR, safe_name)
    if not os.path.isfile(path):
        return JSONResponse({"error": "Not found"}, status_code=404)
    return FileResponse(path, media_type="image/jpeg")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
