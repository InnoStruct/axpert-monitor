#!/usr/bin/env python3
"""Axpert Monitor v3 — hybrid live source.

Priority:
  1. direct  : WiFi Plug Pro logger on the LAN (every few seconds)
  2. smartess: SmartESS cloud (android.shinemonitor.com) when direct is stale
  3. dess    : DESS Monitor cloud when SmartESS also fails

Run:  python axpert_v3.py            (reads config.json next to this file)
Open: http://127.0.0.1:8002/
"""
import json
import logging
import os
import signal
import sys
import threading
from collections import deque
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cloud  # noqa: E402
import eybond  # noqa: E402
from collector import LoggerLink  # noqa: E402
from store import Store  # noqa: E402

log = logging.getLogger("axpert")

DEFAULT_CFG = {
    "http_port": 8002,
    "logger_ip": "192.168.18.3",
    "rated_w": 10000,
    "max_ac_charge_a": 15,
    "battery_kwh": 9.6,
    "battery_reserve_pct": 25,
    "poll_seconds": 5,
    "store_seconds": 30,
    "stale_seconds": 20,
    "cloud_poll_seconds": 60,
    "backfill_days": 3,
    "proxy_cloud": True,
    "cloud_host": "ess.eybond.com",
    "cloud_port": 502,
    "db": "axpert_v3.db",
    "device": {"pn": "Q0028199477428", "sn": "Q0028199477428099E01", "devcode": 2462, "devaddr": 1},
    "smartess": {"enabled": True, "host": "http://android.shinemonitor.com/public/", "usr": "", "pwd": ""},
    "dess": {"enabled": True, "host": "https://web.dessmonitor.com/public/", "usr": "", "pwd": "",
             "headers": {"Origin": "https://www.dessmonitor.com", "Referer": "https://www.dessmonitor.com/"},
             "client": "web", "app_id": "com.demo.test", "app_version": "1.0.0"},
}


def load_cfg():
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


class Hub:
    """Holds the current snapshot and decides which source is live."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.store = Store(os.path.join(HERE, cfg["db"]))
        self.lock = threading.Lock()
        self.snapshot = None
        self.last_store = {}
        self.history_status = {}
        self.learn_tried = {}
        self.settings = None
        self.day_cache = {}
        self.blank_since = None
        self.code_seen = deque(maxlen=20000)   # (ts, mode_code) from the logger, for mode learning
        self.raw_path = os.path.join(os.path.dirname(os.path.join(HERE, cfg["db"])), "raw_packets.csv")
        self.raw_last = 0
        eybond.load_learned_modes(os.path.join(os.path.dirname(os.path.join(HERE, cfg["db"])), "learned_modes.json"))
        eybond.BYPASS_DEFAULT_W = cfg.get("bypass_default_load_w", 400)
        self.sources = {"direct": {"ok": None, "last": 0, "error": None},
                        "smartess": {"ok": None, "last": 0, "error": None},
                        "dess": {"ok": None, "last": 0, "error": None}}
        cfg.setdefault("cloud_frame_log", os.path.join(os.path.dirname(os.path.join(HERE, cfg["db"])), "cloud_frames.log"))
        self.link = LoggerLink(cfg, lambda d: self.ingest(d, "direct"))
        self.clouds = []
        for name in ("smartess", "dess"):
            c = cfg[name]
            if c.get("enabled") and c.get("usr") and c.get("pwd"):
                self.clouds.append(cloud.ShineClient(
                    name, c["host"], c["usr"], c["pwd"], cfg["device"], headers=c.get("headers"),
                    app_id=c.get("app_id", "wifiapp.volfw.smartess"),
                    app_version=c.get("app_version", "3.32.0.0"), client=c.get("client", "android")))
            else:
                self.sources[name]["error"] = "disabled or no credentials"

    def learn_mode(self, code):
        """Learn what the cloud calls a new mode code. Only cloud readings whose own timestamp
        falls in a stretch where the logger reported this code count, and at least two of
        them must agree; the latest-data snapshot is never used (it can be minutes old)."""
        seen = [t for t, c in list(self.code_seen) if c == code]
        if not seen:
            return
        def code_at(ts):
            best = None
            for t, c in list(self.code_seen):
                if t <= ts:
                    best = (t, c)
                else:
                    break
            return best[1] if best and ts - best[0] < 120 else None
        for c in self.clouds:
            try:
                rows = c.day_rows(datetime.now().strftime("%Y-%m-%d"))
            except Exception as e:
                log.warning("mode learn via %s failed: %s", c.name, e)
                continue
            texts = [r["mode_text"] for r in rows
                     if r.get("mode_text") and r["ts"] >= seen[0] + 30 and code_at(r["ts"]) == code]
            if len(texts) < 2:
                log.info("mode %s: not enough matching cloud readings yet (%d)", code, len(texts))
                return
            text = max(set(texts), key=texts.count)
            if texts.count(text) < 2 or texts.count(text) < 0.8 * len(texts):
                log.info("mode %s: cloud readings disagree %s", code, texts)
                return
            if eybond.learn_mode(code, text):
                log.info("learned mode code %s = %s (from %s, %d readings)", code, text, c.name, len(texts))
            else:
                log.warning("mode %s: cloud says %r, refused (text already used by another code)", code, text)
            return

    def log_raw(self, d, now):
        """Interim research log: raw VPHB packets while the grid carries the home (every poll),
        plus one per minute in Inverter mode as a baseline. Looking for a hidden load field."""
        if not self.cfg.get("raw_log", True) or not d.get("raw"):
            return
        bypass = bool(d.get("grid_in_use")) or bool(d.get("mode_uncertain"))
        if not bypass and now - self.raw_last < 60:
            return
        self.raw_last = now
        try:
            if os.path.exists(self.raw_path) and os.path.getsize(self.raw_path) > 20_000_000:
                os.replace(self.raw_path, self.raw_path + ".old")
            new = not os.path.exists(self.raw_path)
            with open(self.raw_path, "a", encoding="utf-8") as f:
                if new:
                    f.write("time,mode_code,mode,load_pct,grid_v,out_v,bat_v,pv_w,grid_chg_pct,raw\n")
                f.write(f"{datetime.fromtimestamp(now):%Y-%m-%d %H:%M:%S},{d.get('mode_code')},{d.get('mode')},"
                        f"{d.get('load_pct')},{d.get('grid_v')},{d.get('out_v')},{d.get('bat_v')},{d.get('pv_w')},"
                        f"{d.get('grid_chg_pct')},{d['raw']}\n")
        except OSError as e:
            log.warning("raw log failed: %s", e)

    def ingest(self, d, source):
        now = time.time()
        if source == "direct":
            self.log_raw(d, now)
            # Right after the logger (re)connects its INV-HB block is only partly filled:
            # SOC is there but output, PV and load still read 0 until it has polled the inverter.
            # An inverter that runs always has output voltage, so hold such blocks back;
            # only if it lasts over a minute is it real (inverter off) and shown.
            if (d.get("out_v") or 0) < 100:
                self.blank_since = self.blank_since or now
                if now - self.blank_since < 60:
                    return
            else:
                self.blank_since = None
        code = d.get("mode_code")
        if source == "direct" and code is not None:
            self.code_seen.append((now, code))
        if source == "direct" and d.get("mode_uncertain") and code is not None and self.clouds \
                and now - self.learn_tried.get(code, 0) > 300:
            self.learn_tried[code] = now
            threading.Thread(target=self.learn_mode, args=(code,), daemon=True).start()
        d["ts"] = now
        if d.get("settings"):
            self.settings = dict(d["settings"], ts=now)
        with self.lock:
            self.snapshot = {"source": source, "data": d, "ts": now}
            self.sources[source].update(ok=True, last=now, error=None)
        if now - self.last_store.get(source, 0) >= self.cfg["store_seconds"] or source != "direct":
            self.store.add(d, source)
            self.last_store[source] = now

    def direct_fresh(self):
        return time.time() - self.sources["direct"]["last"] < self.cfg["stale_seconds"]

    def cloud_loop(self):
        while True:
            if not self.direct_fresh():
                incomplete = False
                for c in self.clouds:
                    try:
                        d = c.last_data()
                        self.fill_from_day_rows(c, d)
                        if d.get("bat_v") is None:
                            raise cloud.CloudError(f"{c.name}: no usable fields")
                        eybond.derive(d, self.cfg["rated_w"])
                        if not self.direct_fresh():
                            self.ingest(d, c.name)
                        incomplete = d.get("load_pct") is None
                        break
                    except Exception as e:  # network, auth, parse
                        self.sources[c.name].update(ok=False, error=str(e)[:200])
                        log.warning("%s failed: %s", c.name, e)
                # an incomplete reading (load % missing) is retried sooner
                time.sleep(20 if incomplete else self.cfg["cloud_poll_seconds"])
            else:
                time.sleep(5)

    def fill_from_day_rows(self, c, d):
        """SmartESS' latest-data call can lack fields such as load % and input voltage.
        Fill what is missing from the newest stored reading of today (cached 2 min)."""
        need = [k for k in ("load_pct", "grid_v", "grid_hz", "pv_a", "grid_chg_pct") if d.get(k) is None]
        if not need and d.get("mode_text"):
            return
        cache = self.day_cache.get("fill")
        if not cache or time.time() - cache[0] > 120:
            rows = None
            # SmartESS' day-page call often fails (err=3, timeouts); DESS serves the same logger
            for src in [c] + [x for x in self.clouds if x is not c]:
                try:
                    rows = src.day_rows(datetime.now().strftime("%Y-%m-%d"))
                    break
                except Exception as e:
                    log.warning("%s day rows for fill failed: %s", src.name, e)
            if rows is None:
                return
            cache = (time.time(), max(rows, key=lambda r: r["ts"]) if rows else None)
            self.day_cache["fill"] = cache
        row = cache[1]
        if not row or time.time() - row["ts"] > 900:
            return
        for k in need + ["mode_text"]:
            if d.get(k) is None and row.get(k) is not None:
                d[k] = row[k]
        d.setdefault("filled_from", datetime.fromtimestamp(row["ts"]).strftime("%H:%M"))

    # -- history ----------------------------------------------------------------
    def backfill_day(self, date):
        """Fill gaps in one day from the cloud. Only readings with no local sample within 4 min are added."""
        if not self.clouds:
            return 0, "no cloud credentials"
        start = datetime.strptime(date, "%Y-%m-%d")
        t0 = int(start.timestamp())
        have = self.store.timestamps(t0, t0 + 86400)
        last_err = None
        for c in self.clouds:
            try:
                rows = c.day_rows(date)
            except Exception as e:
                last_err = f"{c.name}: {e}"
                continue
            new, j = [], 0
            for r in sorted(rows, key=lambda x: x["ts"]):
                while j < len(have) and have[j] < r["ts"] - 240:
                    j += 1
                if j < len(have) and abs(have[j] - r["ts"]) <= 240:
                    continue
                new.append(eybond.derive(r, self.cfg["rated_w"]))
            n = self.store.add_many(new, f"{c.name}-history") if new else 0
            return n, f"{c.name}: {len(rows)} cloud readings, {n} added"
        return 0, last_err

    def gap_loop(self):
        time.sleep(60)
        while True:
            for back in range(int(self.cfg.get("backfill_days", 3))):
                day = datetime.fromtimestamp(time.time() - back * 86400).strftime("%Y-%m-%d")
                n, msg = self.backfill_day(day)
                self.history_status = {"last_run": time.time(), "day": day, "result": msg}
                log.info("history %s: %s", day, msg)
            time.sleep(6 * 3600)

    def live(self):
        with self.lock:
            snap = dict(self.snapshot) if self.snapshot else None
        if snap:
            snap["age_s"] = round(time.time() - snap["ts"], 1)
            snap["data"] = {k: v for k, v in snap["data"].items() if k not in ("raw", "settings")}
        return {"snapshot": snap, "sources": self.sources, "link": self.link.status(),
                "rated_w": self.cfg["rated_w"], "battery_kwh": self.cfg["battery_kwh"],
                "reserve_pct": self.cfg["battery_reserve_pct"], "history": self.history_status,
                "settings": self.settings, "server_time": time.time()}


def make_handler(hub):
    dash_path = os.path.join(HERE, "dashboard.html")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html", "/dashboard.html"):
                    with open(dash_path, "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                if u.path == "/sw.js" or u.path.startswith("/app/"):
                    name = os.path.basename(u.path)
                    fp = os.path.join(HERE, "app", name)
                    if os.path.isfile(fp):
                        ctype = {"png": "image/png", "js": "text/javascript",
                                 "webmanifest": "application/manifest+json"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
                        with open(fp, "rb") as f:
                            return self._send(200, f.read(), ctype)
                if u.path == "/api/live":
                    return self._send(200, hub.live())
                if u.path == "/api/recent":
                    return self._send(200, hub.store.recent(int(q.get("s", 900))))
                if u.path == "/api/day":
                    return self._send(200, hub.store.day(q.get("date") or datetime.now().strftime("%Y-%m-%d"),
                                                         int(q.get("bucket", 300))))
                if u.path == "/api/month":
                    return self._send(200, hub.store.month(q.get("ym") or datetime.now().strftime("%Y-%m")))
                return self._send(404, {"error": "not found"})
            except Exception as e:
                log.exception("request failed")
                return self._send(500, {"error": str(e)})

    return H


def import_range(cfg, first, last):
    """python axpert_v3.py --import 2026-11-01 2026-12-05  (fills gaps only, safe to repeat)"""
    eybond.MAX_AC_CHARGE_A = cfg["max_ac_charge_a"]
    hub = Hub(cfg)
    d = datetime.strptime(first, "%Y-%m-%d")
    end = datetime.strptime(last, "%Y-%m-%d")
    total = 0
    while d <= end:
        n, msg = hub.backfill_day(d.strftime("%Y-%m-%d"))
        total += n
        print(d.strftime("%Y-%m-%d"), msg)
        d += timedelta(days=1)
    print(f"Klaar: {total} metings bygevoeg.")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    cfg = load_cfg()
    if len(sys.argv) >= 2 and sys.argv[1] == "--import":
        first = sys.argv[2] if len(sys.argv) > 2 else (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        last = sys.argv[3] if len(sys.argv) > 3 else datetime.now().strftime("%Y-%m-%d")
        return import_range(cfg, first, last)
    eybond.MAX_AC_CHARGE_A = cfg["max_ac_charge_a"]
    hub = Hub(cfg)
    hub.link.start()
    threading.Thread(target=hub.cloud_loop, name="cloud", daemon=True).start()
    threading.Thread(target=hub.gap_loop, name="history", daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", cfg["http_port"]), make_handler(hub))

    def shutdown(*_):
        log.info("stopping: pointing logger back to the cloud")
        hub.link.stop()
        hub.link.release()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    log.info("dashboard: http://127.0.0.1:%s/", cfg["http_port"])
    srv.serve_forever()


if __name__ == "__main__":
    main()
