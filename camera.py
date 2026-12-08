"""Thread-safe camera manager supporting USB/built-in webcams, RTSP/IP streams, and Demo mode."""

import json
import math
import os
import threading
import time
from typing import Optional

import cv2
import numpy as np


def _render_demo_plant(tick: float) -> np.ndarray:
    """Render a synthetic potted houseplant frame for testing without a physical camera."""
    w, h = 640, 480
    frame = np.full((h, w, 3), (30, 34, 38), dtype=np.uint8)

    # Soft wall/table gradient
    frame[330:, :] = (42, 46, 52)
    cv2.line(frame, (0, 330), (w, 330), (60, 65, 72), 2)

    # Terracotta pot
    pot_pts = np.array([[255, 310], [385, 310], [365, 430], [275, 430]], np.int32)
    cv2.fillPoly(frame, [pot_pts], (65, 102, 168))
    cv2.rectangle(frame, (245, 295), (395, 318), (78, 120, 192), -1)

    # Soil
    cv2.ellipse(frame, (320, 295), (68, 12), 0, 0, 360, (36, 46, 58), -1)

    # Stems & leaves with gentle breathing sway
    sway = math.sin(tick * 1.2) * 3.0
    leaves = [
        ((320, 295), (255 + int(sway), 215), (56, 26), -25, (48, 155, 58)),
        ((320, 295), (385 + int(sway), 210), (58, 25), 24, (52, 165, 62)),
        ((320, 265), (225 + int(sway * 1.2), 165), (62, 24), -35, (44, 148, 52)),
        ((320, 265), (410 + int(sway * 1.2), 160), (60, 24), 32, (54, 170, 64)),
        ((320, 240), (320 + int(sway * 0.7), 125), (32, 64), 0, (58, 178, 68)),
        ((320, 255), (275 + int(sway), 140), (46, 22), -55, (46, 158, 56)),
        ((320, 255), (365 + int(sway), 138), (46, 22), 55, (50, 162, 60)),
    ]
    for base, tip, axes, angle, color in leaves:
        cv2.line(frame, base, tip, (42, 118, 48), 4)
        cv2.ellipse(frame, tip, axes, angle, 0, 360, color, -1)
        cv2.line(frame, base, tip, (72, 195, 82), 1)

    # Add a small yellowing & dry tip on one leaf so CV metrics show realistic variance
    cv2.ellipse(frame, (200 + int(sway * 1.2), 148), (18, 10), -35, 0, 360, (42, 196, 215), -1)
    cv2.ellipse(frame, (186 + int(sway * 1.2), 138), (8, 6), -35, 0, 360, (48, 86, 138), -1)

    cv2.putText(
        frame,
        "DEMO PLANT FEED (Connect Webcam or RTSP in Source Panel)",
        (16, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (185, 200, 190),
        1,
        cv2.LINE_AA,
    )
    return frame


CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "camera_config.json")


class CameraManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mode: str = "demo"  # "demo" | "webcam" | "rtsp"
        self._target: str = ""
        self._source_label: str = "Demo Plant"
        self._cap: Optional[cv2.VideoCapture] = None
        self._last_frame: Optional[np.ndarray] = None
        self._last_error: Optional[str] = None
        self._flip_180: bool = False
        self._mirror: bool = False
        self._brightness: int = 0
        self._contrast: float = 1.0
        self._saturation: float = 1.0
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._resolution: str = "1280x720"
        self._fps: int = 30
        self._supported_resolutions: list[str] = ["640x480", "1280x720", "1920x1080"]
        self._supported_fps: list[int] = [15, 24, 30, 60]
        self._roi_cols: int = 6
        self._roi_rows: int = 4
        self._roi_cells: list[int] = []
        self._running = True
        self._load_config()
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def _status_unlocked(self) -> dict[str, object]:
        return {
            "mode": self._mode,
            "target": self._target,
            "source": self._source_label,
            "connected": self._mode == "demo" or (self._cap is not None and self._cap.isOpened()),
            "flip_180": self._flip_180,
            "settings": {
                "flip_180": self._flip_180,
                "mirror": self._mirror,
                "brightness": self._brightness,
                "contrast": self._contrast,
                "saturation": self._saturation,
                "zoom": self._zoom,
                "pan_x": self._pan_x,
                "pan_y": self._pan_y,
                "resolution": self._resolution,
                "fps": self._fps,
            },
            "capabilities": {
                "resolutions": list(self._supported_resolutions),
                "fps": list(self._supported_fps),
            },
            "roi": {
                "cols": self._roi_cols,
                "rows": self._roi_rows,
                "cells": list(self._roi_cells),
            },
            "error": self._last_error,
        }

    def save_config(self) -> dict[str, object]:
        with self._lock:
            payload = {
                "mode": self._mode,
                "target": self._target,
                "settings": {
                    "flip_180": self._flip_180,
                    "mirror": self._mirror,
                    "brightness": self._brightness,
                    "contrast": self._contrast,
                    "saturation": self._saturation,
                    "zoom": self._zoom,
                    "pan_x": self._pan_x,
                    "pan_y": self._pan_y,
                    "resolution": self._resolution,
                    "fps": self._fps,
                },
                "roi": {
                    "cols": self._roi_cols,
                    "rows": self._roi_rows,
                    "cells": list(self._roi_cells),
                },
            }
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return {"ok": True, "saved": True, **self.status()}

    def _load_config(self) -> None:
        if not os.path.isfile(CONFIG_PATH):
            for idx in (0, 1, 2):
                res = self.connect("webcam", str(idx))
                if res.get("ok"):
                    return
            return
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            s = data.get("settings") or {}
            self._flip_180 = bool(s.get("flip_180", self._flip_180))
            self._mirror = bool(s.get("mirror", self._mirror))
            self._brightness = int(s.get("brightness", self._brightness))
            self._contrast = float(s.get("contrast", self._contrast))
            self._saturation = float(s.get("saturation", self._saturation))
            self._zoom = float(s.get("zoom", self._zoom))
            self._pan_x = float(s.get("pan_x", self._pan_x))
            self._pan_y = float(s.get("pan_y", self._pan_y))
            self._resolution = str(s.get("resolution", self._resolution))
            self._fps = int(s.get("fps", self._fps))
            roi = data.get("roi") or {}
            self._roi_cols = max(2, min(12, int(roi.get("cols", 6))))
            self._roi_rows = max(2, min(12, int(roi.get("rows", 4))))
            max_idx = self._roi_cols * self._roi_rows
            self._roi_cells = sorted({int(c) for c in (roi.get("cells") or []) if 0 <= int(c) < max_idx})
            mode = str(data.get("mode") or "demo")
            target = str(data.get("target") or "")
            if mode in ("webcam", "rtsp"):
                self.connect(mode, target)
        except Exception:
            pass

    def status(self) -> dict[str, object]:
        with self._lock:
            return self._status_unlocked()

    def connect(self, mode: str, target: str = "0") -> dict[str, object]:
        mode = mode.strip().lower()
        with self._lock:
            if self._cap is not None:
                self._cap.release()
                self._cap = None
            self._last_error = None

            if mode == "demo":
                self._mode = "demo"
                self._target = ""
                self._source_label = "Demo Plant"
                self._last_frame = _render_demo_plant(time.time())
                return {"ok": True, **self._status_unlocked()}

            if mode == "webcam":
                idx = int(target) if str(target).isdigit() else 0
                cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
                if not cap.isOpened():
                    cap = cv2.VideoCapture(idx)
                if not cap.isOpened():
                    self._last_error = f"Could not open webcam index {idx}."
                    self._mode = "demo"
                    self._target = ""
                    self._source_label = "Demo Plant (webcam fallback)"
                    return {"ok": False, "error": self._last_error, **self._status_unlocked()}
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                self._cap = cap
                self._mode = "webcam"
                self._probe_capabilities_unlocked()
                self._apply_capture_props_unlocked()
                self._target = str(idx)
                self._source_label = f"Webcam #{idx}"
                return {"ok": True, **self._status_unlocked()}

            if mode == "rtsp":
                url = target.strip()
                if not url:
                    return {"ok": False, "error": "Stream URL is required."}
                cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
                if not cap.isOpened():
                    cap = cv2.VideoCapture(url)
                if not cap.isOpened():
                    self._last_error = f"Could not connect to stream: {url}"
                    self._mode = "demo"
                    self._target = ""
                    self._source_label = "Demo Plant (stream fallback)"
                    return {"ok": False, "error": self._last_error, **self._status_unlocked()}
                self._cap = cap
                self._mode = "rtsp"
                self._target = url
                self._source_label = url
                return {"ok": True, **self._status_unlocked()}

            return {"ok": False, "error": f"Unknown mode: {mode}"}

    def set_flip_180(self, enabled: bool) -> dict[str, object]:
        with self._lock:
            self._flip_180 = bool(enabled)
            return {"ok": True, **self._status_unlocked()}

    def _probe_capabilities_unlocked(self) -> None:
        if self._cap is None or self._mode != "webcam":
            return
        found_res = []
        for w, h in ((640, 480), (1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
            self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            aw = int(round(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH)))
            ah = int(round(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
            tag = f"{aw}x{ah}"
            if aw > 0 and ah > 0 and tag not in found_res:
                found_res.append(tag)
        if found_res:
            self._supported_resolutions = found_res
            if self._resolution not in found_res:
                self._resolution = "1280x720" if "1280x720" in found_res else found_res[-1]

        found_fps = []
        for f in (15, 24, 30, 60):
            self._cap.set(cv2.CAP_PROP_FPS, f)
            af = int(round(self._cap.get(cv2.CAP_PROP_FPS)))
            if af > 0 and af not in found_fps:
                found_fps.append(af)
        if found_fps:
            self._supported_fps = sorted(found_fps)
            if self._fps not in self._supported_fps:
                self._fps = 30 if 30 in self._supported_fps else self._supported_fps[-1]

    def _apply_capture_props_unlocked(self) -> None:
        if self._cap is None or self._mode != "webcam":
            return
        try:
            w_str, h_str = self._resolution.lower().split("x")
            self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(w_str))
            self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(h_str))
            self._cap.set(cv2.CAP_PROP_FPS, int(self._fps))
        except Exception:
            pass

    def update_settings(
        self,
        flip_180: Optional[bool] = None,
        mirror: Optional[bool] = None,
        brightness: Optional[int] = None,
        contrast: Optional[float] = None,
        saturation: Optional[float] = None,
        zoom: Optional[float] = None,
        pan_x: Optional[float] = None,
        pan_y: Optional[float] = None,
        resolution: Optional[str] = None,
        fps: Optional[int] = None,
    ) -> dict[str, object]:
        with self._lock:
            if flip_180 is not None:
                self._flip_180 = bool(flip_180)
            if mirror is not None:
                self._mirror = bool(mirror)
            if brightness is not None:
                self._brightness = max(-100, min(100, int(brightness)))
            if contrast is not None:
                self._contrast = max(0.5, min(2.0, float(contrast)))
            if saturation is not None:
                self._saturation = max(0.0, min(2.0, float(saturation)))
            if zoom is not None:
                self._zoom = max(1.0, min(3.0, float(zoom)))
                if self._zoom <= 1.01:
                    self._pan_x = 0.0
                    self._pan_y = 0.0
            if pan_x is not None:
                self._pan_x = max(-1.0, min(1.0, float(pan_x)))
            if pan_y is not None:
                self._pan_y = max(-1.0, min(1.0, float(pan_y)))
            hw_changed = False
            if resolution is not None and "x" in resolution.lower():
                self._resolution = resolution.lower().strip()
                hw_changed = True
            if fps is not None:
                self._fps = max(5, min(60, int(fps)))
                hw_changed = True
            if hw_changed:
                self._apply_capture_props_unlocked()
            return {"ok": True, **self._status_unlocked()}

    def set_roi(self, cols: int, rows: int, cells: list[int]) -> dict[str, object]:
        with self._lock:
            self._roi_cols = max(2, min(12, int(cols)))
            self._roi_rows = max(2, min(12, int(rows)))
            max_idx = self._roi_cols * self._roi_rows
            self._roi_cells = sorted({int(c) for c in cells if 0 <= int(c) < max_idx})
            return {"ok": True, **self._status_unlocked()}

    def get_roi_mask(self, height: int, width: int) -> Optional[np.ndarray]:
        with self._lock:
            cols, rows, cells = self._roi_cols, self._roi_rows, list(self._roi_cells)
        if not cells or len(cells) >= cols * rows:
            return None
        mask = np.zeros((height, width), dtype=np.uint8)
        cell_w = width / cols
        cell_h = height / rows
        for idx in cells:
            r, c = divmod(idx, cols)
            x1, x2 = int(round(c * cell_w)), int(round((c + 1) * cell_w))
            y1, y2 = int(round(r * cell_h)), int(round((r + 1) * cell_h))
            mask[y1:y2, x1:x2] = 255
        return mask

    def _apply_transforms(self, frame: np.ndarray, is_demo: bool, include_zoom: bool = True) -> np.ndarray:
        if self._flip_180 and not is_demo:
            frame = cv2.rotate(frame, cv2.ROTATE_180)
        if self._mirror:
            frame = cv2.flip(frame, 1)
        if include_zoom and self._zoom > 1.01:
            h, w = frame.shape[:2]
            cw, ch = int(w / self._zoom), int(h / self._zoom)
            max_dx = max(0, (w - cw) // 2)
            max_dy = max(0, (h - ch) // 2)
            x1 = max(0, min(w - cw, (w - cw) // 2 + int(round(self._pan_x * max_dx))))
            y1 = max(0, min(h - ch, (h - ch) // 2 + int(round(self._pan_y * max_dy))))
            frame = cv2.resize(frame[y1 : y1 + ch, x1 : x1 + cw], (w, h), interpolation=cv2.INTER_LINEAR)
        if self._contrast != 1.0 or self._brightness != 0:
            frame = cv2.convertScaleAbs(frame, alpha=self._contrast, beta=self._brightness)
        if abs(self._saturation - 1.0) > 0.01:
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV).astype(np.float32)
            hsv[:, :, 1] = np.clip(hsv[:, :, 1] * self._saturation, 0, 255)
            frame = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
        return frame

    def get_frame(self, include_zoom: bool = True) -> Optional[np.ndarray]:
        with self._lock:
            if self._last_frame is not None:
                return self._apply_transforms(
                    self._last_frame.copy(),
                    is_demo=(self._mode == "demo"),
                    include_zoom=include_zoom,
                )
        return _render_demo_plant(time.time())

    def _capture_loop(self) -> None:
        while self._running:
            with self._lock:
                mode = self._mode
                cap = self._cap

            if mode == "demo" or cap is None:
                frame = _render_demo_plant(time.time())
                with self._lock:
                    self._last_frame = frame
                time.sleep(0.1)
                continue

            ok, frame = cap.read()
            if ok and frame is not None:
                with self._lock:
                    self._last_frame = frame
                    self._last_error = None
                time.sleep(0.03)
            else:
                with self._lock:
                    self._last_error = "Waiting for frames from camera..."
                time.sleep(0.25)

    def stop(self) -> None:
        self._running = False
        with self._lock:
            if self._cap is not None:
                self._cap.release()
                self._cap = None
