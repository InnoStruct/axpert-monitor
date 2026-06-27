"""
database.py
SQLite databasis handler vir Axpert monitor data.
"""

import sqlite3
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def init_db(db_path: str) -> None:
    """Skep die databasis en tabel as dit nie bestaan nie."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS inverter_readings (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp             TEXT NOT NULL,

                -- Grid / AC inset
                grid_voltage_v        REAL,
                grid_freq_hz          REAL,

                -- AC uitset
                ac_output_voltage_v   REAL,
                ac_output_freq_hz     REAL,
                ac_output_va          INTEGER,
                ac_output_w           INTEGER,
                output_load_pct       INTEGER,

                -- Batterij
                battery_voltage_v     REAL,
                battery_charge_a      INTEGER,
                battery_discharge_a   INTEGER,
                battery_capacity_pct  INTEGER,
                battery_temp_c        INTEGER,

                -- Sonpanele (PV)
                pv_input_voltage_v    REAL,
                pv_input_current_a    REAL,
                pv_charging_power_w   INTEGER,

                -- Inverter
                inverter_temp_c       INTEGER,
                device_mode           TEXT,
                device_mode_raw       INTEGER,

                -- Meta
                raw_hex               TEXT
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_timestamp
            ON inverter_readings(timestamp)
        """)
        conn.commit()
    logger.info(f"Databasis gereed: {db_path}")


def save_reading(db_path: str, data: dict, raw_hex: str = None) -> int:
    """
    Stoor 'n leesing na die databasis.
    Gee die nuwe ry se ID terug.
    """
    now = datetime.now().isoformat(timespec="seconds")

    columns = ["timestamp"] + list(data.keys())
    values = [now] + list(data.values())

    if raw_hex:
        columns.append("raw_hex")
        values.append(raw_hex)

    placeholders = ", ".join(["?"] * len(values))
    col_str = ", ".join(columns)

    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            f"INSERT INTO inverter_readings ({col_str}) VALUES ({placeholders})",
            values
        )
        conn.commit()
        row_id = cursor.lastrowid

    logger.debug(f"Leesing gestoor: ID {row_id} @ {now}")
    return row_id


def get_latest(db_path: str, n: int = 10) -> list[dict]:
    """Haal die n mees onlangse lesings op."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(
            "SELECT * FROM inverter_readings ORDER BY timestamp DESC LIMIT ?",
            (n,)
        )
        return [dict(row) for row in cursor.fetchall()]


def get_stats(db_path: str, hours: int = 24) -> dict:
    """Basiese statistieke oor die laaste N ure."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute("""
            SELECT
                COUNT(*)                        AS total_readings,
                ROUND(AVG(battery_capacity_pct), 1) AS avg_battery_pct,
                MIN(battery_capacity_pct)       AS min_battery_pct,
                MAX(battery_capacity_pct)       AS max_battery_pct,
                ROUND(AVG(pv_charging_power_w), 0) AS avg_pv_power_w,
                MAX(pv_charging_power_w)        AS max_pv_power_w,
                ROUND(AVG(ac_output_w), 0)      AS avg_load_w,
                MAX(ac_output_w)                AS max_load_w
            FROM inverter_readings
            WHERE timestamp >= datetime('now', ?, 'localtime')
        """, (f"-{hours} hours",))
        row = cursor.fetchone()
        return dict(row) if row else {}
