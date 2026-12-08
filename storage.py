"""SQLite persistence for plant health snapshots, metrics, and AI diagnoses."""

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "plant_monitor.db")
SNAPSHOTS_DIR = os.path.join(os.path.dirname(__file__), "data", "snapshots")


def init_storage() -> None:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    os.makedirs(SNAPSHOTS_DIR, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                plant_name TEXT NOT NULL,
                source TEXT NOT NULL,
                snapshot_file TEXT,
                plant_detected INTEGER NOT NULL,
                health_score REAL NOT NULL,
                canopy_coverage_pct REAL NOT NULL,
                green_ratio_pct REAL NOT NULL,
                yellow_ratio_pct REAL NOT NULL,
                brown_ratio_pct REAL NOT NULL,
                mean_exg REAL NOT NULL,
                mean_gli REAL NOT NULL,
                brightness REAL NOT NULL,
                light_status TEXT NOT NULL,
                ai_json TEXT
            )
            """
        )
        conn.commit()


def save_check(
    plant_name: str,
    source: str,
    snapshot_file: Optional[str],
    cv_metrics: dict[str, Any],
    ai_diagnosis: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    init_storage()
    ts = datetime.now(timezone.utc).isoformat()
    ai_str = json.dumps(ai_diagnosis) if ai_diagnosis else None
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """
            INSERT INTO checks (
                timestamp, plant_name, source, snapshot_file,
                plant_detected, health_score, canopy_coverage_pct,
                green_ratio_pct, yellow_ratio_pct, brown_ratio_pct,
                mean_exg, mean_gli, brightness, light_status, ai_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                plant_name,
                source,
                snapshot_file,
                1 if cv_metrics["plant_detected"] else 0,
                cv_metrics["health_score"],
                cv_metrics["canopy_coverage_pct"],
                cv_metrics["green_ratio_pct"],
                cv_metrics["yellow_ratio_pct"],
                cv_metrics["brown_ratio_pct"],
                cv_metrics["mean_exg"],
                cv_metrics["mean_gli"],
                cv_metrics["brightness"],
                cv_metrics["light_status"],
                ai_str,
            ),
        )
        conn.commit()
        row_id = cur.lastrowid
    return {
        "id": row_id,
        "timestamp": ts,
        "plant_name": plant_name,
        "source": source,
        "snapshot_file": snapshot_file,
        "cv": cv_metrics,
        "ai": ai_diagnosis,
    }


def get_history(limit: int = 50) -> list[dict[str, Any]]:
    init_storage()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM checks ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()

    results = []
    for row in rows:
        ai_data = json.loads(row["ai_json"]) if row["ai_json"] else None
        results.append(
            {
                "id": row["id"],
                "timestamp": row["timestamp"],
                "plant_name": row["plant_name"],
                "source": row["source"],
                "snapshot_file": row["snapshot_file"],
                "cv": {
                    "plant_detected": bool(row["plant_detected"]),
                    "health_score": row["health_score"],
                    "canopy_coverage_pct": row["canopy_coverage_pct"],
                    "green_ratio_pct": row["green_ratio_pct"],
                    "yellow_ratio_pct": row["yellow_ratio_pct"],
                    "brown_ratio_pct": row["brown_ratio_pct"],
                    "mean_exg": row["mean_exg"],
                    "mean_gli": row["mean_gli"],
                    "brightness": row["brightness"],
                    "light_status": row["light_status"],
                },
                "ai": ai_data,
            }
        )
    return results


def delete_check(check_id: int) -> bool:
    init_storage()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT snapshot_file FROM checks WHERE id = ?", (check_id,)).fetchone()
        if not row:
            return False
        snap_file = row[0]
        conn.execute("DELETE FROM checks WHERE id = ?", (check_id,))
        conn.commit()
    if snap_file:
        snap_path = os.path.join(SNAPSHOTS_DIR, os.path.basename(snap_file))
        if os.path.isfile(snap_path):
            os.remove(snap_path)
    return True
