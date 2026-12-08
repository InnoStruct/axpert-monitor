"""Eybond WiFi Plug Pro protocol (reverse-engineered from SmartESS 3.32 + live tests, Dec 2026).

Frame (big-endian header, 8 bytes):
    tid:2 | devcode:2 | wire_len:2 | devaddr:1 | fcode:1 | payload
    wire_len = len(payload) + 2

The logger is a TCP *client*. It dials the server configured in its params
(ess.eybond.com:502). A UDP datagram "set>server=IP:PORT;" to port 58899 makes
it dial IP:PORT instead, until it reconnects (it falls back by itself).

The cloud does NOT forward inverter commands. It asks the logger to run a
built-in script:  fcode 4, payload b"CMSG" + len + b"INV-HB" + b"\\r".
The logger replies with an 84-byte binary block starting with b"VPHB".
"""
import json
import os
import statistics
import struct
import time
from collections import deque
from datetime import datetime, timezone

FC_HEARTBEAT = 0x01
FC_QUERY_COLLECTOR = 0x02
FC_FORWARD = 0x04

UDP_PORT = 58899
HB_SCRIPT = "INV-HB"


def frame(tid, fcode, payload=b"", devcode=1, devaddr=0xFF):
    return struct.pack(">HHHBB", tid & 0xFFFF, devcode, len(payload) + 2, devaddr, fcode) + payload


def heartbeat(tid, interval=60):
    n = datetime.now(timezone.utc)
    body = bytes([n.year - 2000, n.month, n.day, n.hour, n.minute, n.second]) + struct.pack(">H", interval)
    return frame(tid, FC_HEARTBEAT, body)


def cmsg(tid, script=HB_SCRIPT):
    name = script.encode()
    return frame(tid, FC_FORWARD, b"CMSG" + bytes([len(name)]) + name + b"\r")


class FrameReader:
    """Accumulates a TCP byte stream and yields complete frames."""

    def __init__(self):
        self.buf = b""

    def feed(self, data):
        self.buf += data
        out = []
        while len(self.buf) >= 8:
            total = struct.unpack(">H", self.buf[4:6])[0] + 6
            if total < 8 or total > 4096:  # garbage: resync by dropping a byte
                self.buf = self.buf[1:]
                continue
            if len(self.buf) < total:
                break
            out.append(self.buf[:total])
            self.buf = self.buf[total:]
        return out


def parse(fr):
    tid, devcode, _len, devaddr, fcode = struct.unpack(">HHHBB", fr[:8])
    return tid, devcode, devaddr, fcode, fr[8:]


def _u16(p, o):
    return p[o] | (p[o + 1] << 8)


def decode_hb(p, rated_w=10000):
    """Decode the 84-byte VPHB block. Offsets verified against SmartESS (5-6 Dec 2026).

    Power is not in the block; it is derived the same way DESS/SmartESS do:
      PV W   = PV volts x controller charging amps
      Load W = load % x rated power
    """
    if len(p) < 84 or p[:4] != b"VPHB":
        raise ValueError(f"not a VPHB block ({len(p)} bytes)")
    grid_v = _u16(p, 17) / 10
    d = {
        "grid_v": grid_v,
        "grid_hz": _u16(p, 19) / 10,
        "out_v": _u16(p, 21) / 10,
        "out_hz": _u16(p, 23) / 10,
        "bat_v": _u16(p, 25) / 10,
        "bat_soc": p[27],
        "grid_chg_pct": p[28],        # % of max AC charge current (SmartESS shows "%")
        "load_pct": p[29],
        "inv_temp": p[30],
        "status_code": p[31],
        "runtime_h": _u16(p, 33) + p[32] / 10,
        "mode_code": p[35],
        "batteries": p[36],
        "inv_fw": f"{p[14]}.{p[15]:02d}",   # LCD U0 shows 1.06
        "ctl_fw": f"{p[37]}.{p[38]}",
        "pv_v": _u16(p, 39),          # whole volts
        # whole amps in byte 41, tenths in byte 71 (7 Dec 2026: 7/1, 6/7, 7/2 ... never above 9)
        "pv_a": p[41] + (p[71] / 10 if len(p) > 71 and p[71] < 10 else 0),
        "ctl_temp": p[42],
        "raw": p.hex(),
        "settings": decode_settings(p),
    }
    return derive(d, rated_w)


def decode_settings(p):
    """Inverter settings carried in every VPHB block (read-only).
    Mapped 7 Dec 2026 against the LCD setup menu; battery voltages are per 12 V block."""
    def v(i):
        return p[i] / 10 if len(p) > i else None
    return {
        "ac_charge_pct": p[54],      # menu 04 ACP
        "solar_charge_pct": p[55],   # menu 05 SCP
        "bulk_v": v(56),             # menu 06 CU
        "float_v": v(57),            # menu 07 FLU
        "cutoff_v": v(58),           # menu 08 CoU
        "to_grid_v": v(59),          # menu 09 dtA: back to grid below this
        "to_battery_v": v(60),       # menu 10 Atd: back to battery above this
        "out_v": p[61],              # menu 11 oU
        "out_hz": p[81],             # menu 13 oF
        "blocks": p[36],
    }


# Inverter's own operating mode (byte 35). Only codes seen next to SmartESS's
# "System operating status" are named here; anything else is reported as "Mode <n>"
# so new codes show up instead of being guessed.
MODE_CODES = {6: "Inverter mode"}   # 5-6 Dec 2026: battery/solar carrying the load, grid present but unused

# Real-world AC charge limit at "100 %" (v2: ~3300 W / 222 V measured on the grid breaker).
MAX_AC_CHARGE_A = 15

# In bypass (grid carrying the home) the inverter reports Load 0 %, so the load is unknown.
# Estimate it from the loads actually measured in the last hour (median, so one short spike
# such as a kettle just before the switch-over doesn't stick for the whole night).
_recent_loads = deque(maxlen=2000)   # (ts, watts) of measured, non-zero loads
BYPASS_DEFAULT_W = 400               # used when nothing was measured in the last hour
LEARNED_FILE = None                  # set by the service: where learned mode codes are kept


def load_learned_modes(path):
    global LEARNED_FILE
    LEARNED_FILE = path
    try:
        with open(path, encoding="utf-8") as f:
            for k, v in json.load(f).items():
                k = int(k)
                if k in MODE_CODES or v in MODE_CODES.values():
                    continue   # never let a learned entry shadow or duplicate a known one
                MODE_CODES[k] = v
    except (OSError, ValueError):
        pass


def learn_mode(code, text):
    """Remember what the cloud calls an unseen mode code (e.g. 4 -> 'Mains mode')."""
    if code is None or not text or code in MODE_CODES:
        return False
    if str(text) in MODE_CODES.values():
        return False   # one text, one code: a duplicate means the cloud reading was stale
    MODE_CODES[int(code)] = str(text)
    if LEARNED_FILE:
        learned = {}
        try:
            with open(LEARNED_FILE, encoding="utf-8") as f:
                learned = json.load(f)
        except (OSError, ValueError):
            pass
        learned[str(int(code))] = str(text)
        with open(LEARNED_FILE, "w", encoding="utf-8") as f:
            json.dump(learned, f, indent=1)
    return True


def bypass_load(ts):
    vals = [w for t, w in _recent_loads if ts - 3600 <= t <= ts]
    return round(statistics.median(vals)) if vals else BYPASS_DEFAULT_W


def mode_info(d):
    """-> (mode text, grid_in_use: True/False/None if unknown)"""
    text = d.get("mode_text") or MODE_CODES.get(d.get("mode_code"))
    if text is None and d.get("mode_code") is not None:
        text = f"Mode {d['mode_code']}"
    if text is None:
        return "Unknown", None
    t = text.lower()
    if "inverter" in t or "battery" in t:
        return text, False
    if any(k in t for k in ("line", "mains", "bypass", "utility", "grid")):
        return text, True
    return text, None


def derive(d, rated_w=10000):
    """Add computed power figures (same rules as the v2 dashboard). Works for any source.

    PV W     = PV volts x controller amps
    Load W   = load % x rated power
    Charge W = inverter charging % x MAX_AC_CHARGE_A x grid volts
    Grid W   = no grid voltage (load-shedding) -> 0
               Line/Mains mode                 -> load + charge
               bypass (Load 0 %, grid present) -> median measured load of the last hour + charge
               Inverter mode                   -> charge only
    """
    ts = d.get("ts") or time.time()
    pv_w = round((d.get("pv_v") or 0) * (d.get("pv_a") or 0))
    load_w = round((d.get("load_pct") or 0) * rated_w / 100) if d.get("load_w") is None else d["load_w"]
    grid_v = d.get("grid_v") or 0
    out_v = d.get("out_v") or 0
    grid_available = grid_v >= 100
    charge_w = round((d.get("grid_chg_pct") or 0) / 100 * MAX_AC_CHARGE_A * grid_v) if grid_available else 0
    mode, in_use = mode_info(d)
    if in_use is None:
        d["mode_uncertain"] = True
    estimated = ["bat_w"]
    bypass = False
    if not grid_available:
        grid_w = 0
    elif in_use:
        if load_w == 0:                    # Line/Mains with Load 0 %: load not visible
            load_w = bypass_load(ts)
            estimated.append("load_w")
        grid_w = load_w + charge_w
        bypass = True
    elif load_w == 0 and in_use is not False and (out_v < 100 or "standby" in mode.lower() or in_use is None):
        load_w = bypass_load(ts)           # inverter can't see the load in bypass
        grid_w = load_w + charge_w
        bypass = True
        estimated.append("load_w")
    else:
        grid_w = charge_w
    if grid_w:
        estimated.append("grid_w")
    if d.get("load_w") is None and (d.get("load_pct") or 0) > 0 and "load_w" not in estimated:
        _recent_loads.append((ts, load_w))
    soc = d.get("bat_soc") or 0
    full = soc >= 99
    if bypass:                             # grid carries the home; PV and charger feed the battery
        bat_w = pv_w + charge_w
    else:
        bat_w = pv_w - load_w + charge_w
        if full and bat_w > 0 and not charge_w:   # full battery: charger throttles PV to the load
            bat_w = 0
        # Load is reported in whole percent (100 W steps on 10 kW), so a full battery that seems to
        # give or take less than one step is just rounding: e.g. PV 420 W vs "5 %" = 500 W.
        if full and not charge_w and abs(bat_w) <= rated_w / 100:
            bat_w = 0
    d.update(pv_w=pv_w, load_w=load_w, grid_w=grid_w, bat_w=bat_w, charge_w=charge_w, full=full,
             mode=mode, grid_available=grid_available, grid_in_use=bypass, estimated=estimated,
             bat_state="charging" if bat_w > 30 else "discharging" if bat_w < -30 else "idle")
    return d
