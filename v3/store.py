"""SQLite history: one row per stored sample, plus energy integration."""
import sqlite3
import threading
import time
from datetime import datetime, timedelta

COLS = ["pv_v", "pv_a", "pv_w", "load_pct", "load_w", "bat_v", "bat_soc", "bat_w",
        "grid_v", "grid_hz", "grid_w", "out_v", "out_hz", "inv_temp", "ctl_temp"]


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute(f"""CREATE TABLE IF NOT EXISTS samples (
                ts INTEGER NOT NULL, source TEXT, {', '.join(c + ' REAL' for c in COLS)})""")
            self.db.execute("CREATE INDEX IF NOT EXISTS ix_ts ON samples(ts)")
            self.db.commit()

    def add(self, d, source):
        row = [int(d.get("ts", time.time())), source] + [d.get(c) for c in COLS]
        with self.lock:
            self.db.execute(f"INSERT INTO samples VALUES ({','.join('?' * len(row))})", row)
            self.db.commit()

    def _rows(self, t0, t1):
        with self.lock:
            cur = self.db.execute(f"SELECT ts, {', '.join(COLS)} FROM samples WHERE ts>=? AND ts<? ORDER BY ts",
                                  (t0, t1))
            return cur.fetchall()

    def day(self, date, bucket_s=300):
        """Averages per bucket for one local day, plus energy totals (kWh)."""
        start = datetime.strptime(date, "%Y-%m-%d")
        t0 = int(start.timestamp())
        t1 = int((start + timedelta(days=1)).timestamp())
        rows = self._rows(t0, t1)
        buckets = {}
        for r in rows:
            b = (r[0] - t0) // bucket_s
            buckets.setdefault(b, []).append(r)
        series = []
        for b in sorted(buckets):
            rs = buckets[b]
            item = {"t": t0 + b * bucket_s}
            for i, c in enumerate(COLS, start=1):
                vals = [x[i] for x in rs if x[i] is not None]
                item[c] = round(sum(vals) / len(vals), 1) if vals else None
            series.append(item)
        return {"date": date, "bucket_s": bucket_s, "series": series, "energy": self._energy(rows)}

    @staticmethod
    def _energy(rows, max_gap=600):
        """Trapezoid integration of W over time; gaps longer than max_gap are skipped."""
        tot = {"pv_kwh": 0.0, "load_kwh": 0.0, "grid_kwh": 0.0, "bat_in_kwh": 0.0, "bat_out_kwh": 0.0}
        idx = {c: COLS.index(c) + 1 for c in ("pv_w", "load_w", "grid_w", "bat_w")}
        for a, b in zip(rows, rows[1:]):
            dt = b[0] - a[0]
            if dt <= 0 or dt > max_gap:
                continue
            h = dt / 3600
            for key, col in (("pv_kwh", "pv_w"), ("load_kwh", "load_w"), ("grid_kwh", "grid_w")):
                va, vb = a[idx[col]] or 0, b[idx[col]] or 0
                tot[key] += (va + vb) / 2 * h / 1000
            bw = ((a[idx["bat_w"]] or 0) + (b[idx["bat_w"]] or 0)) / 2
            tot["bat_in_kwh" if bw > 0 else "bat_out_kwh"] += abs(bw) * h / 1000
        return {k: round(v, 2) for k, v in tot.items()}

    def month(self, ym):
        """Daily energy totals for a month (YYYY-MM)."""
        start = datetime.strptime(ym + "-01", "%Y-%m-%d")
        nxt = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        days, d = [], start
        while d < nxt:
            t0 = int(d.timestamp())
            e = self._energy(self._rows(t0, t0 + 86400))
            days.append({"date": d.strftime("%Y-%m-%d"), **e})
            d += timedelta(days=1)
        return {"month": ym, "days": days}

    def timestamps(self, t0, t1):
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT ts FROM samples WHERE ts>=? AND ts<? ORDER BY ts", (t0, t1))]

    def add_many(self, items, source):
        rows = [[int(d["ts"]), source] + [d.get(c) for c in COLS] for d in items]
        with self.lock:
            self.db.executemany(f"INSERT INTO samples VALUES ({','.join('?' * (len(COLS) + 2))})", rows)
            self.db.commit()
        return len(rows)

    def recent(self, seconds=900):
        now = int(time.time())
        return [dict(zip(["t"] + COLS, r)) for r in self._rows(now - seconds, now + 1)]
