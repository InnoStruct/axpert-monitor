"""Fake shinemonitor API for offline tests. Verifies signatures the way SmartESS 3.32 builds them.

  python tools/fake_cloud_api.py      -> http://127.0.0.1:18080/public/
"""
import hashlib
import json
import math
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USR, PWD, TOKEN, SECRET = "reon", "geheim", "tok123", "sec456"
sha1 = lambda s: hashlib.sha1(s.encode()).hexdigest()
TITLES = ["Id", "Timestamp", "Battery Voltage", "Battery Capacity", "PV Voltage", "Controller charging current",
          "Load percentage", "Input Voltage", "Output Voltage"]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        raw = self.path.split("?", 1)[1]
        q = dict(urllib.parse.parse_qsl(raw))
        sign, salt = q["sign"], q["salt"]
        rest = raw.split(f"salt={salt}", 1)[1]
        if q["action"] == "authSource":
            if sign != sha1(salt + sha1(PWD) + rest) or q["usr"] != USR:
                return self.reply({"err": 1, "desc": "ERR_USR_OR_PWD"})
            return self.reply({"err": 0, "dat": {"token": TOKEN, "secret": SECRET, "expire": 604800}})
        params = rest.split(f"token={TOKEN}", 1)[1]
        if sign != sha1(salt + SECRET + TOKEN + params):
            return self.reply({"err": 2, "desc": "ERR_SIGN"})
        if q["action"] == "querySPDeviceLastData":
            return self.reply({"err": 0, "dat": {"pars": {
                "bt_": [{"par": "Battery Voltage", "val": "48.6", "unit": "V"}, {"par": "Battery Capacity", "val": "91", "unit": "%"}],
                "pv_": [{"par": "PV Voltage", "val": "82", "unit": "V"}, {"par": "Controller charging current", "val": "11", "unit": "A"}],
                "gd_": [{"par": "Input Voltage", "val": "0.0", "unit": "V"}],
                "bc_": [{"par": "Load percentage", "val": "6", "unit": "%"}, {"par": "Output Voltage", "val": "220.1", "unit": "V"}]}}})
        if q["action"] == "queryDeviceDataOneDayPaging":
            day = datetime.strptime(q["date"], "%Y-%m-%d")
            rows = []
            for i in range(288):  # every 5 min
                t = day + timedelta(minutes=5 * i)
                h = t.hour + t.minute / 60
                sun = max(0, math.sin((h - 6) / 13 * math.pi))
                rows.append({"field": [str(i), t.strftime("%Y-%m-%d %H:%M:%S"), "49.1", "80", str(int(80 * (sun > 0))),
                                       str(int(40 * sun)), "5", "0.0", "220.0"]})
            page, size = int(q["page"]), int(q["pagesize"])
            return self.reply({"err": 0, "dat": {"total": len(rows), "page": page, "pagesize": size,
                                                 "title": [{"title": t} for t in TITLES], "row": rows[page * size:(page + 1) * size]}})
        self.reply({"err": 404, "desc": "unknown action"})


ThreadingHTTPServer(("127.0.0.1", 18080), H).serve_forever()
