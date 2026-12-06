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
import struct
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
        "grid_chg_a": p[28],
        "load_pct": p[29],
        "inv_temp": p[30],
        "status_code": p[31],
        "runtime_h": _u16(p, 33) + p[32] / 10,
        "mode_code": p[35],
        "batteries": p[36],
        "inv_fw": f"{p[14]}.{p[15]}",
        "ctl_fw": f"{p[37]}.{p[38]}",
        "pv_v": _u16(p, 39),          # whole volts
        "pv_a": p[41],
        "ctl_temp": p[42],
        "raw": p.hex(),
    }
    return derive(d, rated_w)


def derive(d, rated_w=10000):
    """Add computed power figures. Works for any source that fills the base fields."""
    pv_w = round((d.get("pv_v") or 0) * (d.get("pv_a") or 0))
    load_w = round((d.get("load_pct") or 0) * rated_w / 100) if d.get("load_w") is None else d["load_w"]
    bat_v = d.get("bat_v") or 0
    grid_chg_w = round((d.get("grid_chg_a") or 0) * bat_v)
    on_grid = (d.get("grid_v") or 0) > 100
    soc = d.get("bat_soc") or 0
    full = soc >= 99
    # The block has no battery current, so on grid these are estimates:
    #   battery not full -> PV (+ grid charger) goes into the battery, grid carries the home
    #   battery full     -> PV can't go into the battery, so it helps carry the home
    if on_grid:
        pv_to_bat = 0 if full else pv_w
        bat_w = pv_to_bat + grid_chg_w
        grid_w = max(0, load_w + grid_chg_w - (pv_w - pv_to_bat))
        d["estimated"] = ["bat_w", "grid_w"]
    else:
        bat_w = pv_w - load_w
        if full and bat_w > 0:             # full battery: charger throttles PV to the load
            bat_w = 0
        grid_w = 0
        d["estimated"] = ["bat_w"]
    d.update(pv_w=pv_w, load_w=load_w, grid_w=grid_w, bat_w=bat_w, full=full,
             mode="Line mode" if on_grid else "Inverter mode",
             bat_state="charging" if bat_w > 30 else "discharging" if bat_w < -30 else "idle")
    return d
