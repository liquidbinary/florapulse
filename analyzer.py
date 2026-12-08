"""Plant health analysis combining local OpenCV metrics and Gemini Vision."""

import base64
import json
import os
import re
from dataclasses import dataclass, asdict
from typing import Any, Optional

import cv2
import numpy as np


@dataclass
class CVMetrics:
    plant_detected: bool
    health_score: float
    canopy_coverage_pct: float
    green_ratio_pct: float
    yellow_ratio_pct: float
    brown_ratio_pct: float
    mean_exg: float
    mean_gli: float
    brightness: float
    light_status: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_cv_metrics(
    frame_bgr: np.ndarray,
    draw_overlay: bool = False,
    roi_mask: Optional[np.ndarray] = None,
) -> tuple[CVMetrics, Optional[np.ndarray]]:
    """Analyze a BGR frame for plant foliage health using HSV segmentation and RGB indices."""
    h, w = frame_bgr.shape[:2]
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)

    # Default to a center scan zone (middle 56% width x 62% height) so bucket rims,
    # tubing, and outer background are always masked out of scanning.
    center_mask = np.zeros((h, w), dtype=np.uint8)
    cx1, cx2 = int(w * 0.22), int(w * 0.78)
    cy1, cy2 = int(h * 0.19), int(h * 0.81)
    cv2.rectangle(center_mask, (cx1, cy1), (cx2, cy2), 255, -1)

    if roi_mask is not None and cv2.countNonZero(roi_mask) > 0:
        active_mask = cv2.bitwise_and(center_mask, roi_mask)
    else:
        active_mask = center_mask

    total_pixels = float(max(1, cv2.countNonZero(active_mask)))

    # Compute Excess Green (ExG) and channel differences to separate real foliage
    # from orange/tan/brown clay pebbles, rocks, soil, and pots.
    b, g, r = cv2.split(frame_bgr.astype(np.float32))
    exg = (2.0 * g - r - b) / 255.0
    gli = (2.0 * g - r - b) / (2.0 * g + r + b + 1e-6)

    # Healthy green foliage: vivid green hue + strong saturation/brightness + clear Excess Green
    # (excludes dark/grey/black plastic bucket rims and low-saturation shadows)
    green_hsv = cv2.inRange(hsv, np.array([35, 75, 60]), np.array([90, 255, 255]))
    green_dom = ((g > r + 10.0) & (g > b + 10.0) & (exg > 0.08) & (gli > 0.06)).astype(np.uint8) * 255
    green_mask = cv2.bitwise_and(green_hsv, green_dom)

    # Yellowing (chlorosis): yellow-green hue where green is still strong (excludes orange/tan pebbles)
    yellow_hsv = cv2.inRange(hsv, np.array([20, 65, 65]), np.array([34, 255, 255]))
    yellow_dom = ((g >= r * 0.82) & (g > b + 20.0)).astype(np.uint8) * 255
    yellow_mask = cv2.bitwise_and(yellow_hsv, yellow_dom)

    brown_mask = cv2.inRange(hsv, np.array([5, 45, 45]), np.array([19, 255, 200]))

    # Clean small single-pixel noise and restrict green foliage to the center scan zone
    kernel = np.ones((3, 3), np.uint8)
    green_mask = cv2.morphologyEx(green_mask, cv2.MORPH_OPEN, kernel)
    green_mask = cv2.bitwise_and(green_mask, active_mask)

    # Keep only connected plant foliage near the center (drops stray algae/pebble specks)
    if cv2.countNonZero(green_mask) > 0:
        bridged = cv2.morphologyEx(green_mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(bridged, connectivity=8)
        if num_labels > 1:
            # Score each component by area weighted by proximity to frame center
            frame_cx, frame_cy = w / 2.0, h / 2.0
            best_label = -1
            best_score = -1.0
            for lbl in range(1, num_labels):
                area = float(stats[lbl, cv2.CC_STAT_AREA])
                if area < 25:
                    continue
                dx = (centroids[lbl][0] - frame_cx) / w
                dy = (centroids[lbl][1] - frame_cy) / h
                dist2 = dx * dx + dy * dy
                score = area / (1.0 + 12.0 * dist2)
                if score > best_score:
                    best_score = score
                    best_label = lbl
            if best_label > 0:
                keep_region = cv2.dilate((labels == best_label).astype(np.uint8) * 255, np.ones((5, 5), np.uint8))
                green_mask = cv2.bitwise_and(green_mask, keep_region)
            else:
                green_mask[:] = 0

    yellow_mask = cv2.morphologyEx(yellow_mask, cv2.MORPH_OPEN, kernel)
    brown_mask = cv2.morphologyEx(brown_mask, cv2.MORPH_OPEN, kernel)

    # Restrict yellowing & brown/dry detection strictly to the interior/immediate edge
    # of the center green plant so surrounding pebbles, rocks, and soil are never counted.
    if cv2.countNonZero(green_mask) > 0:
        leaf_interior = cv2.morphologyEx(green_mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        leaf_edge = cv2.dilate(leaf_interior, np.ones((3, 3), np.uint8))
        yellow_mask = cv2.bitwise_and(yellow_mask, leaf_edge)
        brown_mask = cv2.bitwise_and(brown_mask, leaf_edge)
    else:
        yellow_mask[:] = 0
        brown_mask[:] = 0

    live_leaf_mask = cv2.bitwise_or(green_mask, yellow_mask)
    foliage_mask = cv2.bitwise_or(live_leaf_mask, brown_mask)
    green_mask = cv2.bitwise_and(green_mask, active_mask)
    yellow_mask = cv2.bitwise_and(yellow_mask, active_mask)
    brown_mask = cv2.bitwise_and(brown_mask, active_mask)
    foliage_mask = cv2.bitwise_and(foliage_mask, active_mask)

    green_px = float(cv2.countNonZero(green_mask))
    yellow_px = float(cv2.countNonZero(yellow_mask))
    brown_px = float(cv2.countNonZero(brown_mask))
    foliage_px = green_px + yellow_px + brown_px

    canopy_coverage_pct = round((foliage_px / total_pixels) * 100.0, 2)
    plant_detected = canopy_coverage_pct >= 0.5

    if foliage_px > 0:
        green_ratio_pct = round((green_px / foliage_px) * 100.0, 1)
        yellow_ratio_pct = round((yellow_px / foliage_px) * 100.0, 1)
        brown_ratio_pct = round((brown_px / foliage_px) * 100.0, 1)
    else:
        green_ratio_pct = 0.0
        yellow_ratio_pct = 0.0
        brown_ratio_pct = 0.0

    if foliage_px > 0:
        mask_bool = foliage_mask > 0
        mean_exg = round(float(np.mean(exg[mask_bool])), 3)
        mean_gli = round(float(np.mean(gli[mask_bool])), 3)
    else:
        roi_bool = active_mask > 0
        mean_exg = round(float(np.mean(exg[roi_bool])), 3)
        mean_gli = round(float(np.mean(gli[roi_bool])), 3)

    # Ambient brightness (0..255) over the active center scan zone
    v_channel = hsv[:, :, 2]
    brightness = round(float(np.mean(v_channel[active_mask > 0])), 1)
    if brightness < 45:
        light_status = "Too Dark"
    elif brightness < 90:
        light_status = "Low Light"
    elif brightness <= 215:
        light_status = "Good"
    else:
        light_status = "Overexposed"

    if plant_detected:
        raw_score = green_ratio_pct - (yellow_ratio_pct * 0.55) - (brown_ratio_pct * 1.15)
        health_score = round(max(0.0, min(100.0, raw_score)), 1)
    else:
        health_score = 0.0

    overlay_frame = None
    if draw_overlay:
        # Mask out everything outside the detected center plant
        dimmed = (frame_bgr.astype(np.float32) * 0.20).astype(np.uint8)
        overlay = frame_bgr.copy()
        overlay[green_mask > 0] = (60, 200, 80)     # Green: healthy
        overlay[yellow_mask > 0] = (0, 215, 255)    # Yellow: chlorosis warning
        overlay[brown_mask > 0] = (40, 60, 220)     # Red-orange: dry/necrotic
        highlighted = cv2.addWeighted(frame_bgr, 0.55, overlay, 0.45, 0)
        plant_px_mask = foliage_mask > 0
        overlay_frame = dimmed
        overlay_frame[plant_px_mask] = highlighted[plant_px_mask]
        cv2.rectangle(overlay_frame, (cx1, cy1), (cx2, cy2), (70, 140, 90), 1)

    metrics = CVMetrics(
        plant_detected=plant_detected,
        health_score=health_score,
        canopy_coverage_pct=canopy_coverage_pct,
        green_ratio_pct=green_ratio_pct,
        yellow_ratio_pct=yellow_ratio_pct,
        brown_ratio_pct=brown_ratio_pct,
        mean_exg=mean_exg,
        mean_gli=mean_gli,
        brightness=brightness,
        light_status=light_status,
    )
    return metrics, overlay_frame


def render_spectrum_view(
    frame_bgr: np.ndarray,
    view: str = "normal",
    roi_mask: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Render false-color RGB-derived plant/light spectrum views for live inspection."""
    mode = (view or "normal").strip().lower()
    if mode == "mask":
        _, overlaid = compute_cv_metrics(frame_bgr, draw_overlay=True, roi_mask=roi_mask)
        return overlaid if overlaid is not None else frame_bgr
    if mode == "normal":
        return frame_bgr

    h, w = frame_bgr.shape[:2]
    b, g, r = cv2.split(frame_bgr.astype(np.float32))

    if mode in ("exg", "gli"):
        if mode == "exg":
            idx = (2.0 * g - r - b) / 255.0
            norm = np.clip(idx / 0.65, 0.0, 1.0)
            label = "ExG Chlorophyll Map (2G - R - B)"
        else:
            idx = (2.0 * g - r - b) / (2.0 * g + r + b + 1e-6)
            norm = np.clip(idx / 0.45, 0.0, 1.0)
            label = "GLI Vigor Map (Normalized)"
        out = cv2.applyColorMap((norm * 255).astype(np.uint8), cv2.COLORMAP_TURBO)
    elif mode == "light":
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        out = cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO)
        label = "Light Intensity Map (Brightness)"
    elif mode == "red":
        z = np.zeros((h, w), dtype=np.uint8)
        out = cv2.merge([z, z, frame_bgr[:, :, 2]])
        label = "Red Band (620-750nm proxy)"
    elif mode == "green":
        z = np.zeros((h, w), dtype=np.uint8)
        out = cv2.merge([z, frame_bgr[:, :, 1], z])
        label = "Green Band (495-570nm proxy)"
    elif mode == "blue":
        z = np.zeros((h, w), dtype=np.uint8)
        out = cv2.merge([frame_bgr[:, :, 0], z, z])
        label = "Blue Band (450-495nm proxy)"
    else:
        return frame_bgr

    cv2.rectangle(out, (10, 10), (320, 36), (6, 12, 10), -1)
    cv2.putText(out, label, (18, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (210, 245, 225), 1, cv2.LINE_AA)
    return out


def _extract_center_plant_mask(frame_bgr: np.ndarray) -> np.ndarray:
    """Extract a binary mask of the main plant in the center of the frame."""
    h, w = frame_bgr.shape[:2]
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    b, g, r = cv2.split(frame_bgr.astype(np.float32))
    exg = (2.0 * g - r - b) / 255.0
    gli = (2.0 * g - r - b) / (2.0 * g + r + b + 1e-6)
    green_hsv = cv2.inRange(hsv, np.array([35, 75, 60]), np.array([90, 255, 255]))
    green_dom = ((g > r + 10.0) & (g > b + 10.0) & (exg > 0.08) & (gli > 0.06)).astype(np.uint8) * 255
    mask = cv2.bitwise_and(green_hsv, green_dom)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    if cv2.countNonZero(mask) == 0:
        return mask

    bridged = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(bridged, connectivity=8)
    if num_labels <= 1:
        return mask

    frame_cx, frame_cy = w / 2.0, h / 2.0
    best_label = -1
    best_score = -1.0
    for lbl in range(1, num_labels):
        area = float(stats[lbl, cv2.CC_STAT_AREA])
        if area < 25:
            continue
        dx = (centroids[lbl][0] - frame_cx) / w
        dy = (centroids[lbl][1] - frame_cy) / h
        score = area / (1.0 + 12.0 * (dx * dx + dy * dy))
        if score > best_score:
            best_score = score
            best_label = lbl

    if best_label > 0:
        keep = cv2.dilate((labels == best_label).astype(np.uint8) * 255, np.ones((5, 5), np.uint8))
        return cv2.bitwise_and(mask, keep)
    return np.zeros((h, w), dtype=np.uint8)


def align_before_to_after(before_bgr: np.ndarray, after_bgr: np.ndarray) -> np.ndarray:
    """Align a 'before' snapshot to an 'after' frame focusing strictly on the plant."""
    ah, aw = after_bgr.shape[:2]
    bh, bw = before_bgr.shape[:2]

    def _fallback_fit() -> np.ndarray:
        scale = max(aw / bw, ah / bh)
        rw, rh = int(round(bw * scale)), int(round(bh * scale))
        resized = cv2.resize(before_bgr, (rw, rh), interpolation=cv2.INTER_LINEAR)
        x0, y0 = (rw - aw) // 2, (rh - ah) // 2
        return resized[y0 : y0 + ah, x0 : x0 + aw]

    try:
        # Match width first so plant scale is consistent across 480p/720p/1080p
        if bw != aw:
            before_scaled = cv2.resize(before_bgr, (aw, int(round(bh * aw / bw))), interpolation=cv2.INTER_LINEAR)
        else:
            before_scaled = before_bgr

        mask_b = _extract_center_plant_mask(before_scaled)
        mask_a = _extract_center_plant_mask(after_bgr)
        ys_b, xs_b = np.where(mask_b > 0)
        ys_a, xs_a = np.where(mask_a > 0)

        if len(xs_b) < 20 or len(xs_a) < 20:
            return _fallback_fit()

        cx_b, cy_b = float(np.mean(xs_b)), float(np.mean(ys_b))
        cx_a, cy_a = float(np.mean(xs_a)), float(np.mean(ys_a))

        # Step 1: Center the Before plant directly onto the After plant centroid
        dx = cx_a - cx_b
        dy = cy_a - cy_b
        M_shift = np.float32([[1.0, 0.0, dx], [0.0, 1.0, dy]])
        aligned = cv2.warpAffine(
            before_scaled, M_shift, (aw, ah),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(6, 10, 8),
        )

        # Step 2: Optional fine rotation/shift refinement strictly inside a tight ROI around the plant
        try:
            plant_roi = cv2.dilate(mask_a, np.ones((65, 65), np.uint8))
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            gray_b = clahe.apply(cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY))
            gray_a = clahe.apply(cv2.cvtColor(after_bgr, cv2.COLOR_BGR2GRAY))

            sift = cv2.SIFT_create(nfeatures=1500)
            kp_b, des_b = sift.detectAndCompute(gray_b, plant_roi)
            kp_a, des_a = sift.detectAndCompute(gray_a, plant_roi)
            if des_b is not None and des_a is not None and len(kp_b) >= 8 and len(kp_a) >= 8:
                bf = cv2.BFMatcher()
                raw_matches = bf.knnMatch(des_b, des_a, k=2)
                good = [m for pair in raw_matches if len(pair) == 2 for m, n in [pair] if m.distance < 0.75 * n.distance]
                if len(good) >= 8:
                    pts_b = np.float32([kp_b[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                    pts_a = np.float32([kp_a[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
                    M_fine, inl = cv2.estimateAffinePartial2D(pts_b, pts_a, method=cv2.RANSAC, ransacReprojThreshold=4.0)
                    if M_fine is not None and inl is not None and int(np.sum(inl)) >= 8:
                        sc = float(np.hypot(M_fine[0, 0], M_fine[0, 1]))
                        # Only apply small local refinements so we preserve true plant growth scale
                        if 0.88 <= sc <= 1.12 and abs(M_fine[0, 2]) < 80 and abs(M_fine[1, 2]) < 80:
                            aligned = cv2.warpAffine(
                                aligned, M_fine, (aw, ah),
                                flags=cv2.INTER_CUBIC,
                                borderMode=cv2.BORDER_CONSTANT,
                                borderValue=(6, 10, 8),
                            )
        except Exception:
            pass

        return aligned
    except Exception:
        return _fallback_fit()


def analyze_with_gemini(
    frame_bgr: np.ndarray,
    cv_metrics: CVMetrics,
    api_key: Optional[str] = None,
    plant_name: str = "Houseplant",
    grow_notes: str = "",
) -> dict[str, Any]:
    """Send a snapshot + CV metrics to Gemini for visual plant health diagnosis."""
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        return {
            "available": False,
            "error": "No GEMINI_API_KEY configured. Add your key in Settings to enable AI diagnosis.",
        }

    try:
        from google import genai
    except ImportError as exc:
        return {"available": False, "error": f"google-genai package not available: {exc}"}

    ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        return {"available": False, "error": "Failed to encode frame as JPEG."}

    b64_image = base64.b64encode(buf.tobytes()).decode("ascii")

    notes_block = f"\nGrower's strain/notebook context:\n{grow_notes.strip()}\n" if grow_notes.strip() else ""
    prompt = (
        f"You are an expert horticulturist and plant pathologist analyzing a live camera snapshot "
        f"labeled '{plant_name}'.\n"
        f"{notes_block}"
        f"Local computer-vision metrics for this frame:\n"
        f"- Canopy coverage: {cv_metrics.canopy_coverage_pct}%\n"
        f"- Healthy green foliage: {cv_metrics.green_ratio_pct}%\n"
        f"- Yellowing foliage: {cv_metrics.yellow_ratio_pct}%\n"
        f"- Browning/dry spots: {cv_metrics.brown_ratio_pct}%\n"
        f"- Excess Green Index (ExG): {cv_metrics.mean_exg}\n"
        f"- Ambient light: {cv_metrics.light_status} (brightness {cv_metrics.brightness}/255)\n\n"
        f"Inspect the image carefully. If no real plant is visible, say so honestly.\n"
        f"Respond ONLY with valid JSON (no markdown fences) matching this exact structure:\n"
        f'{{\n'
        f'  "status": "Healthy" | "Needs Attention" | "Stressed" | "Critical" | "No Plant Visible",\n'
        f'  "species_guess": "string",\n'
        f'  "health_score_ai": 0-100,\n'
        f'  "summary": "1-2 sentence diagnosis",\n'
        f'  "symptoms": ["list of visible symptoms or empty if healthy"],\n'
        f'  "watering_advice": "short actionable advice",\n'
        f'  "light_advice": "short actionable advice",\n'
        f'  "action_items": ["2-4 concrete next steps"]\n'
        f'}}'
    )

    try:
        client = genai.Client(api_key=key)
        interaction = client.interactions.create(
            model="gemini-3.5-flash-lite",
            input=[
                {"type": "text", "text": prompt},
                {"type": "image", "data": b64_image, "mime_type": "image/jpeg"},
            ],
        )
        raw_text = (interaction.output_text or "").strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
        parsed = json.loads(cleaned)
        parsed["available"] = True
        parsed["model"] = "gemini-3.5-flash-lite"
        return parsed
    except json.JSONDecodeError:
        return {
            "available": True,
            "model": "gemini-3.5-flash-lite",
            "status": "Analysis Complete",
            "summary": raw_text[:600],
            "symptoms": [],
            "action_items": [],
        }
    except Exception as exc:
        return {"available": False, "error": str(exc)}
