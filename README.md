# FloraPulse — Plant Health Camera Monitor

Watch your plant live from any browser, track its health and growth automatically, build 1080p time-lapse videos, and get optional AI plant-care advice.

> **No AI key required:** Everything (live camera, plant health score, canopy growth tracking, time-lapse videos, before/after comparison) works 100% locally on your PC. You only need a free Gemini API key if you want the written **AI Plant Pathologist** diagnosis.

---

## Step 1: What You Need
- A **Windows, Mac, or Linux** computer
- A **USB webcam** (or built-in laptop camera) plugged in
- **Python 3.10 or newer** installed ([download Python](https://www.python.org/downloads/) — on Windows, check **"Add Python to PATH"** during install)

---

## Step 2: Install & Start FloraPulse

1. **Download** or clone this folder to your computer.
2. Open **Terminal** (Mac/Linux) or **PowerShell / Command Prompt** (Windows) inside the `florapulse-release` folder.
3. Run these commands one at a time:

**On Windows:**
```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn server:app --host 0.0.0.0 --port 8766
```

**On Mac / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn server:app --host 0.0.0.0 --port 8766
```

4. Open your web browser and go to:
   **`http://127.0.0.1:8766`**

Your webcam will be detected automatically and appear live on screen.

---

## Step 3: Using FloraPulse

- **Auto-Snap & Time-Lapse:** Set **Auto-Snap** (top of the *Health & Growth Trend* box) to **15m**, **30m**, or **60m** to automatically save snapshots. Click **MP4** (with **Align** checked) anytime to download a 1080p YouTube-ready time-lapse video.
- **Compare Before & After:** Click **Compare** to wipe-compare any earlier day/time against your live camera. Use your mouse wheel (or pinch on a phone) to zoom both images together.
- **Camera Settings:** Flip, mirror, adjust brightness/contrast/saturation, pick your resolution & FPS, zoom with your scroll wheel, and click **Save Camera Settings** so they stick after restarts.
- **Spectrum Views:** Use the **Spectrum** dropdown above the video to switch between Normal RGB, CV Foliage Mask, ExG Chlorophyll Map, GLI Vigor Map, and Light Intensity Map.
- **View from Your Phone:** On the same Wi-Fi, open `http://<YOUR-PC-IP>:8766` in your phone's browser.

---

## Optional: Enable AI Plant Diagnosis

1. Get a free Gemini API key from [Google AI Studio](https://aistudio.google.com/).
2. In FloraPulse, click **Settings** (top-right corner).
3. Paste your key into **Gemini API Key** (and optionally add your plant name and grow notes), then click **Save Settings**.
4. Click **Capture & Diagnose (CV + AI)** to get a full visual health report.
