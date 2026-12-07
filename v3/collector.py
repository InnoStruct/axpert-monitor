"""Direct link to the WiFi Plug Pro logger.

The logger is redirected (UDP set>server) to this machine. When it connects we
open our own connection to the real cloud and relay everything both ways, so
SmartESS/DESS keep working. In between we inject our own INV-HB requests
(tid range 0xF000-0xFFFF) and consume their answers locally.

If the cloud cannot be reached we keep the logger anyway (direct mode) and
answer its keep-alive ourselves.
"""
import logging
import select
import socket
import threading
import time

import eybond

log = logging.getLogger("collector")

OUR_TID_BASE = 0xF000


class LoggerLink:
    def __init__(self, cfg, on_sample):
        self.cfg = cfg
        self.on_sample = on_sample          # callback(dict)
        self.logger_ip = cfg["logger_ip"]
        self.listen_port = cfg.get("listen_port", 8899)
        self.cloud = (cfg.get("cloud_host", "ess.eybond.com"), int(cfg.get("cloud_port", 502)))
        self.proxy_cloud = cfg.get("proxy_cloud", True)
        self.poll_s = float(cfg.get("poll_seconds", 5))
        self.rated_w = cfg.get("rated_w", 10000)
        self.state = "starting"
        self.connected_since = None
        self.cloud_connected = False
        self.last_ok = 0
        self.errors = 0
        self.stats = {"polls": 0, "ok": 0, "cloud_frames": 0}
        self._stop = threading.Event()
        self._send_lock = threading.Lock()
        self._pending = {}                  # tid -> [event, payload]
        self._cloud_busy_until = 0
        self._tid = 0
        self.cloud_log = cfg.get("cloud_frame_log")   # path; set by the service
        self._watch = {}                              # tid -> time, cloud requests we log the answer to

    # -- public ---------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._run, name="logger-link", daemon=True).start()

    def stop(self):
        self._stop.set()

    def status(self):
        return {
            "state": self.state,
            "logger_ip": self.logger_ip,
            "cloud_relay": self.cloud_connected,
            "connected_since": self.connected_since,
            "last_ok": self.last_ok,
            **self.stats,
        }

    # -- helpers --------------------------------------------------------------
    def _my_ip(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((self.logger_ip, 1))
            return s.getsockname()[0]
        finally:
            s.close()

    def _redirect(self, host, port):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        u.settimeout(2)
        try:
            u.sendto(f"set>server={host}:{port};".encode(), (self.logger_ip, eybond.UDP_PORT))
            reply, _ = u.recvfrom(128)
            return reply
        except OSError:
            return None
        finally:
            u.close()

    def release(self):
        """Point the logger back at the cloud (used on shutdown)."""
        return self._redirect(*self.cloud)

    def _log_frame(self, direction, fr):
        """Research log: every cloud<->logger exchange except the routine heartbeat / INV-HB poll."""
        if not self.cloud_log:
            return
        tid, dc, da, fc, pl = eybond.parse(fr)
        routine = fc == eybond.FC_HEARTBEAT or (fc == eybond.FC_FORWARD and pl.startswith(b"CMSG\x06INV-HB"))
        if direction == "CLOUD->LOGGER":
            if routine:
                return
            self._watch[tid] = time.time()
        elif tid not in self._watch:
            return
        txt = "".join(chr(c) if 32 <= c < 127 else "." for c in pl)
        try:
            with open(self.cloud_log, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {direction} tid={tid:04X} dc={dc:04X} da={da:02X} "
                        f"fc={fc:02X} len={len(pl)} | {pl.hex(' ')} | {txt}\n")
        except OSError:
            pass
        if direction == "LOGGER->CLOUD":
            self._watch.pop(tid, None)

    def _next_tid(self):
        self._tid = (self._tid + 1) % 0x0FFF
        return OUR_TID_BASE + self._tid

    # -- main loop ------------------------------------------------------------
    def _run(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.listen_port))
        srv.listen(1)
        srv.settimeout(10)
        while not self._stop.is_set():
            self.state = "redirecting"
            try:
                me = self._my_ip()
            except OSError:
                self.state = "no network"
                time.sleep(15)
                continue
            self._redirect(me, self.listen_port)
            try:
                conn, peer = srv.accept()
            except socket.timeout:
                self.state = "logger not answering"
                time.sleep(5)
                continue
            log.info("logger connected from %s", peer)
            try:
                self._session(conn)
            except Exception as e:  # keep the service alive whatever happens
                log.warning("session ended: %s", e)
            finally:
                self.cloud_connected = False
                self.connected_since = None
                try:
                    conn.close()
                except OSError:
                    pass
            time.sleep(2)

    def _session(self, conn):
        self.connected_since = time.time()
        cloud = None
        if self.proxy_cloud:
            try:
                cloud = socket.create_connection(self.cloud, timeout=10)
                self.cloud_connected = True
                log.info("cloud relay up %s", self.cloud)
            except OSError as e:
                log.warning("cloud unreachable (%s): direct mode", e)
        self.state = "relay" if cloud else "direct"

        def send_logger(data):
            with self._send_lock:
                conn.sendall(data)

        poller = threading.Thread(target=self._poll_loop, args=(send_logger, cloud is None), daemon=True)
        alive = {"v": True}
        self._alive = alive
        poller.start()

        r_logger, r_cloud = eybond.FrameReader(), eybond.FrameReader()
        socks = [conn] + ([cloud] if cloud else [])
        last_rx = time.time()
        try:
            while not self._stop.is_set():
                ready, _, _ = select.select(socks, [], [], 5)
                if not ready and time.time() - last_rx > 180:
                    raise ConnectionError("logger silent for 3 minutes")
                for s in ready:
                    data = s.recv(8192)
                    if not data:
                        raise ConnectionError("logger closed" if s is conn else "cloud closed")
                    if s is conn:
                        last_rx = time.time()
                        for fr in r_logger.feed(data):
                            tid = eybond.parse(fr)[0]
                            slot = self._pending.get(tid)
                            if slot:
                                slot[1] = fr
                                slot[0].set()
                            elif cloud:
                                self._log_frame("LOGGER->CLOUD", fr)
                                cloud.sendall(fr)
                    else:
                        for fr in r_cloud.feed(data):
                            self.stats["cloud_frames"] += 1
                            self._log_frame("CLOUD->LOGGER", fr)
                            self._cloud_busy_until = time.time() + 4  # let the cloud's request finish
                            send_logger(fr)
        finally:
            alive["v"] = False
            if cloud:
                try:
                    cloud.close()
                except OSError:
                    pass

    def _request(self, send, frame_bytes, tid, timeout=8):
        ev = threading.Event()
        self._pending[tid] = [ev, None]
        try:
            send(frame_bytes)
            if ev.wait(timeout):
                return self._pending[tid][1]
            return None
        finally:
            self._pending.pop(tid, None)

    def _poll_loop(self, send, direct):
        alive = self._alive
        time.sleep(2)
        last_hb = 0
        while alive["v"] and not self._stop.is_set():
            t0 = time.time()
            if direct and t0 - last_hb > 50:   # nobody else keeps the logger happy
                tid = self._next_tid()
                self._request(send, eybond.heartbeat(tid), tid, timeout=5)
                last_hb = t0
            if time.time() < self._cloud_busy_until:
                time.sleep(0.5)
                continue
            tid = self._next_tid()
            self.stats["polls"] += 1
            try:
                fr = self._request(send, eybond.cmsg(tid), tid)
            except OSError:
                return
            if fr:
                try:
                    d = eybond.decode_hb(eybond.parse(fr)[4], self.rated_w)
                    self.stats["ok"] += 1
                    self.last_ok = time.time()
                    self.on_sample(d)
                except ValueError as e:
                    log.debug("bad block: %s", e)
            time.sleep(max(0.5, self.poll_s - (time.time() - t0)))
