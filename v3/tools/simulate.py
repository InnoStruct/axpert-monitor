"""Local simulator: a fake WiFi Plug Pro logger and a fake Eybond cloud.

  python tools/simulate.py
then run axpert_v3.py with config: logger_ip=127.0.0.1, cloud_host=127.0.0.1, cloud_port=15502
"""
import math
import random
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import eybond  # noqa: E402

# Real capture from 5 Dec 2026 21:50 (night: 220.2 V out, battery 49.3 V)
REAL = bytes.fromhex("565048424F080000000000000000010664000000009A08F401ED016400052C1408145D0604010100000027147D7D7D7D7D7D0102030264648E87697487DC020101030102020100000073820401010A145F32002B")


def fake_block():
    p = bytearray(REAL)
    t = time.time()
    pv_v = int(70 + 15 * math.sin(t / 7))
    pv_a = max(0, int(6 + 4 * math.sin(t / 5) + random.random() * 2))
    p[39:41] = struct.pack("<H", pv_v)
    p[41] = pv_a
    p[29] = 4 + (1 if random.random() > 0.7 else 0)
    p[25:27] = struct.pack("<H", 482 + random.randint(-1, 1))
    p[27] = 86 + random.randint(0, 2)
    return bytes(p)


def logger():
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.bind(("127.0.0.1", eybond.UDP_PORT))
    target = ("127.0.0.1", 15502)
    while True:
        u.settimeout(1)
        try:
            data, src = u.recvfrom(256)
            host, port = data.decode().split("=")[1].rstrip(";").split(":")
            target = (host, int(port))
            u.sendto(b"rsp>server=1;", src)
        except socket.timeout:
            pass
        try:
            c = socket.create_connection(target, timeout=3)
        except OSError:
            continue
        print("[logger] connected to", target)
        r = eybond.FrameReader()
        c.settimeout(1)
        cur = target
        try:
            while True:
                try:
                    data = c.recv(4096)
                except socket.timeout:
                    u.settimeout(0.01)
                    try:  # a new redirect while connected: drop and reconnect
                        d2, src = u.recvfrom(256)
                        h, p = d2.decode().split("=")[1].rstrip(";").split(":")
                        target = (h, int(p))
                        u.sendto(b"rsp>server=1;", src)
                        if target != cur:
                            break
                    except socket.timeout:
                        pass
                    continue
                if not data:
                    break
                for fr in r.feed(data):
                    tid, dc, da, fc, pl = eybond.parse(fr)
                    time.sleep(0.3)
                    if fc == 1:
                        c.sendall(struct.pack(">HHHBB", tid, 0x0102, 16, 0xFF, 1) + b"Q0028199477428")
                    elif fc == 4 and pl.startswith(b"CMSG"):
                        blk = fake_block()
                        c.sendall(struct.pack(">HHHBB", tid, 1, len(blk) + 2, 0xFF, 4) + blk)
        except OSError:
            pass
        c.close()
        print("[logger] disconnected")


def cloud():
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 15502))
    s.listen(4)
    while True:
        c, _ = s.accept()
        print("[cloud] client connected")

        def serve(c):
            tid = 0x5000
            r = eybond.FrameReader()
            c.settimeout(0.5)
            last = 0
            try:
                while True:
                    if time.time() - last > 12:
                        tid += 1
                        c.sendall(eybond.cmsg(tid))
                        last = time.time()
                    try:
                        data = c.recv(4096)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    for fr in r.feed(data):
                        print("[cloud] got reply tid=%04X len=%d" % (eybond.parse(fr)[0], len(fr)))
            except OSError:
                pass

        threading.Thread(target=serve, args=(c,), daemon=True).start()


threading.Thread(target=cloud, daemon=True).start()
logger()
