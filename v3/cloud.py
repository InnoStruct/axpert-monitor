"""Shinemonitor-family cloud client (used by both SmartESS and DESS Monitor).

SmartESS 3.32 and DESS share the same backend and company-key; only the host
(and for DESS the Origin/Referer headers) differ.

  login : action=authSource, sign = sha1(salt + sha1(password) + params)
  call  : sign = sha1(salt + secret + token + params)
  live  : action=querySPDeviceLastData -> dat.pars.{gd_,pv_,bt_,bc_,sy_,by_}[] {par,val,unit}
"""
import hashlib
import json
import threading
import time
import urllib.parse
import urllib.request

COMPANY_KEY = "bnrl_frRFjEz8Mkn"


def _sha1(s):
    return hashlib.sha1(s.encode()).hexdigest()


class CloudError(Exception):
    pass


class ShineClient:
    def __init__(self, name, host, usr, pwd, device, headers=None, app_id="wifiapp.volfw.smartess",
                 app_version="3.32.0.0", client="android", timeout=20):
        self.name = name
        self.base = f"https://{host}/public/" if not host.startswith("http") else host
        self.usr, self.pwd = usr, pwd
        self.device = device  # dict pn, sn, devcode, devaddr
        self.headers = headers or {}
        self.tail = f"&i18n=en_US&lang=en_US&source=1&_app_client_={client}&_app_id_={app_id}&_app_version_={app_version}"
        self.timeout = timeout
        self.token = self.secret = None
        self.token_exp = 0
        self.lock = threading.Lock()

    # -- transport ---------------------------------------------------------
    def _get(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **self.headers})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            res = json.loads(r.read().decode("utf-8"))
        if res.get("err") not in (0, "0"):
            raise CloudError(f"{self.name}: err={res.get('err')} {res.get('desc')}")
        return res.get("dat")

    def login(self):
        if not (self.usr and self.pwd):
            raise CloudError(f"{self.name}: no credentials configured")
        params = (f"&action=authSource&usr={urllib.parse.quote(self.usr)}"
                  f"&company-key={COMPANY_KEY}&source=1&lang=en_US")
        salt = str(int(time.time() * 1000))
        sign = _sha1(salt + _sha1(self.pwd) + params)
        dat = self._get(f"{self.base}?sign={sign}&salt={salt}{params}")
        self.token, self.secret = dat["token"], dat["secret"]
        self.token_exp = time.time() + int(dat.get("expire", 3600 * 24)) - 300

    def call(self, params):
        with self.lock:
            if not self.token or time.time() > self.token_exp:
                self.login()
            full = params + self.tail
            salt = str(int(time.time() * 1000))
            sign = _sha1(salt + self.secret + self.token + full)
            try:
                return self._get(f"{self.base}?sign={sign}&salt={salt}&token={self.token}{full}")
            except CloudError as e:
                if "TOKEN" in str(e).upper() or "SIGN" in str(e).upper():
                    self.token = None  # force re-login next time
                raise

    # -- data --------------------------------------------------------------
    def last_data(self):
        d = self.device
        dat = self.call(f"&action=querySPDeviceLastData&pn={d['pn']}&devcode={d['devcode']}"
                        f"&devaddr={d['devaddr']}&sn={d['sn']}")
        return parse_last_data(dat)

    def day_rows(self, date, pagesize=200, max_pages=30):
        """All stored readings for one day (YYYY-MM-DD) as a list of dicts with 'ts'."""
        d = self.device
        sn = urllib.parse.quote(d["sn"])
        out, page = [], 0
        while page < max_pages:
            dat = self.call(f"&action=queryDeviceDataOneDayPaging&pn={d['pn']}&devcode={d['devcode']}"
                            f"&sn={sn}&devaddr={d['devaddr']}&page={page}&pagesize={pagesize}"
                            f"&date={urllib.parse.quote(date)}")
            rows = parse_day_page(dat)
            out.extend(rows)
            total = int((dat or {}).get("total") or 0)
            page += 1
            if not rows or len(out) >= total:
                break
        return out


# Field names as SmartESS shows them (lang=en_US). Matched case-insensitively.
FIELD_MAP = [
    ("grid_v", ["input voltage", "grid voltage"]),
    ("grid_hz", ["input frequency", "grid frequency"]),
    ("out_v", ["output voltage", "ac output voltage"]),
    ("out_hz", ["output frequency", "ac output frequency"]),
    ("bat_v", ["battery voltage"]),
    ("bat_soc", ["battery capacity", "soc"]),
    ("grid_chg_pct", ["inverter charging current"]),
    ("load_pct", ["load percentage", "output load percent"]),
    ("inv_temp", ["machine temperature", "inverter temperature"]),
    ("pv_v", ["pv voltage", "pv input voltage"]),
    ("pv_a", ["controller charging current", "pv charging current"]),
    ("ctl_temp", ["controller temperature"]),
    ("load_w", ["ac output active power", "output active power", "load power"]),
]


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def parse_day_page(dat):
    """queryDeviceDataOneDayPaging -> [{ts, field...}]. title[] names the columns of row[].field[]."""
    from datetime import datetime
    titles = [str(t.get("title", "")).strip().lower() for t in (dat or {}).get("title", [])]
    col = {}
    for key, names in FIELD_MAP:
        for n in names:
            if n in titles:
                col[key] = titles.index(n)
                break
    t_idx = next((i for i, t in enumerate(titles) if "time" in t or "date" in t), 1)
    m_idx = next((i for i, t in enumerate(titles) if t in ("system operating status", "operating mode", "work mode")), None)
    out = []
    for r in (dat or {}).get("row", []):
        f = r.get("field") or []
        try:
            ts = datetime.strptime(str(f[t_idx])[:19], "%Y-%m-%d %H:%M:%S").timestamp()
        except (ValueError, IndexError):
            continue
        item = {"ts": ts}
        for key, i in col.items():
            if i < len(f) and _num(f[i]) is not None:
                item[key] = _num(f[i])
        if m_idx is not None and m_idx < len(f) and f[m_idx]:
            item["mode_text"] = str(f[m_idx])
        if item.get("bat_v") is not None:
            out.append(item)
    return out


def parse_last_data(dat):
    items = []
    pars = (dat or {}).get("pars", {})
    for group in pars.values():
        if isinstance(group, list):
            items.extend(group)
    by_name = {str(i.get("par", "")).strip().lower(): i.get("val") for i in items}
    out = {"cloud_fields": {i.get("par"): f"{i.get('val')}{i.get('unit') or ''}" for i in items}}
    for key, names in FIELD_MAP:
        for n in names:
            if n in by_name and _num(by_name[n]) is not None:
                out[key] = _num(by_name[n])
                break
    for n in ("system operating status", "operating mode", "work mode"):
        if by_name.get(n):
            out["mode_text"] = str(by_name[n])  # e.g. "Inverter mode" / "Line mode"
            break
    return out
