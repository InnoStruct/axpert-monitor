#!/data/data/com.termux/files/usr/bin/bash
# ============================================================
# Axpert Monitor — Termux Vinnige Opstelling
# Plak hierdie in Termux en druk Enter
# ============================================================

set -e

echo ""
echo "╔══════════════════════════════════════╗"
echo "║   Axpert VM IV — Termux Monitor      ║"
echo "╚══════════════════════════════════════╝"
echo ""

# 1. Pakkette
echo "[1/4] Installeer pakkette..."
pkg update -y -q
pkg install -y python curl 2>/dev/null
pip install flask --quiet

# 2. Gids
echo "[2/4] Skep gids ~/axpert..."
mkdir -p ~/axpert
cd ~/axpert

# 3. Laai lêers af van GitHub (vervang met jou eie repo later)
#    Vir nou: skep lêers direk

echo "[3/4] Skryf skriplêers..."

# --- config.py ---
cat > config.py << 'PYEOF'
# ============================================================
# Axpert Monitor — Konfigurasie
# Verander DONGLE_IP na jou WiFi Plug Pro se IP-adres
# ============================================================

DONGLE_IP     = "192.168.1.100"   # <-- VERANDER HIERDIE
DONGLE_PORT   = 8899
TIMEOUT       = 10
POLL_INTERVAL = 30                 # sekondes tussen lesings
DB_PATH       = "/data/data/com.termux/files/home/axpert/axpert.db"
PYEOF

# --- axpert_protocol.py ---
cat > axpert_protocol.py << 'PYEOF'
import socket, struct, logging
logger = logging.getLogger(__name__)
ALL_IN_ONE_CMD = bytes.fromhex("aaaa00010003001100")

def query_inverter(ip, port, timeout=10):
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.sendall(ALL_IN_ONE_CMD)
            s.settimeout(timeout)
            data = b""
            while True:
                chunk = s.recv(1024)
                if not chunk: break
                data += chunk
                if len(data) >= 60: break
            return data if data else None
    except socket.timeout:
        logger.warning(f"Timeout: {ip}:{port}")
        return None
    except Exception as e:
        logger.error(f"Verbindingsfout: {e}")
        return None

def decode_response(data):
    if not data or len(data) < 20:
        return None
    try:
        # Vind data-offset na ff 04 marker
        offset = None
        for i in range(len(data)-1):
            if data[i] == 0xff and data[i+1] == 0x04:
                offset = i + 3
                break
        if offset is None:
            offset = 11 if data[:2] == bytes([0xaa,0xaa]) else 0

        d = data[offset:]
        def w(p):
            return struct.unpack(">H", d[p:p+2])[0] if p+2 <= len(d) else None
        def sw(p):
            return struct.unpack(">h", d[p:p+2])[0] if p+2 <= len(d) else None
        def div(v, n):
            return round(v/n, 1) if v is not None else None

        modes = {0:"Power On",1:"Standby",2:"Lyne",3:"Battery",4:"Fout",5:"Hybrid",6:"Solar"}
        raw_mode = w(32)

        result = {
            "grid_voltage_v":        div(w(0),10),
            "grid_freq_hz":          div(w(2),10),
            "ac_output_voltage_v":   div(w(4),10),
            "ac_output_freq_hz":     div(w(6),10),
            "ac_output_w":           w(10),
            "output_load_pct":       w(12),
            "battery_voltage_v":     div(w(14),10),
            "battery_charge_a":      w(16),
            "battery_discharge_a":   w(18),
            "battery_capacity_pct":  w(20),
            "pv_input_voltage_v":    div(w(22),10),
            "pv_input_current_a":    div(w(24),10),
            "pv_charging_power_w":   w(26),
            "inverter_temp_c":       sw(28),
            "battery_temp_c":        sw(30),
            "device_mode":           modes.get(raw_mode, f"Onbekend({raw_mode})"),
        }
        return {k:v for k,v in result.items() if v is not None}
    except Exception as e:
        logger.error(f"Parseerfout: {e}")
        return None
PYEOF

# --- monitor.py ---
cat > monitor.py << 'PYEOF'
#!/usr/bin/env python3
"""
Axpert VM IV — Termux Monitor
Gebruik: python monitor.py [--once] [--scan] [--stats]
"""
import sys, time, socket, sqlite3, logging, argparse
from datetime import datetime
from axpert_protocol import query_inverter, decode_response

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger(__name__)

def load_cfg():
    try:
        import config as c
        return {"ip":c.DONGLE_IP,"port":c.DONGLE_PORT,"timeout":c.TIMEOUT,
                "interval":c.POLL_INTERVAL,"db":c.DB_PATH}
    except:
        return {"ip":"192.168.1.100","port":8899,"timeout":10,"interval":30,
                "db":"/data/data/com.termux/files/home/axpert/axpert.db"}

def init_db(path):
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE IF NOT EXISTS readings (
        id INTEGER PRIMARY KEY, ts TEXT,
        grid_v REAL, grid_hz REAL,
        out_v REAL, out_w INTEGER, load_pct INTEGER,
        bat_v REAL, bat_pct INTEGER, bat_charge_a INTEGER, bat_discharge_a INTEGER,
        pv_v REAL, pv_a REAL, pv_w INTEGER,
        inv_temp INTEGER, bat_temp INTEGER, mode TEXT
    )""")
    con.commit()
    return con

def save(con, d):
    con.execute("""INSERT INTO readings
        (ts,grid_v,grid_hz,out_v,out_w,load_pct,bat_v,bat_pct,
         bat_charge_a,bat_discharge_a,pv_v,pv_a,pv_w,inv_temp,bat_temp,mode)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
        datetime.now().isoformat(timespec="seconds"),
        d.get("grid_voltage_v"), d.get("grid_freq_hz"),
        d.get("ac_output_voltage_v"), d.get("ac_output_w"), d.get("output_load_pct"),
        d.get("battery_voltage_v"), d.get("battery_capacity_pct"),
        d.get("battery_charge_a"), d.get("battery_discharge_a"),
        d.get("pv_input_voltage_v"), d.get("pv_input_current_a"), d.get("pv_charging_power_w"),
        d.get("inverter_temp_c"), d.get("battery_temp_c"), d.get("device_mode")
    ))
    con.commit()

def print_data(d):
    b = d.get("battery_capacity_pct","?")
    bar = "█" * (b//10) + "░" * (10 - b//10) if isinstance(b, int) else "?"
    print(f"""
┌─────────────────────────────────┐
│  Axpert VM IV  {datetime.now().strftime('%H:%M:%S')}          │
├─────────────────────────────────┤
│ 🔋 Batterij  [{bar}] {b}%
│    {d.get('battery_voltage_v','?')}V  ↑{d.get('battery_charge_a','?')}A  ↓{d.get('battery_discharge_a','?')}A
├─────────────────────────────────┤
│ ☀️  PV        {d.get('pv_charging_power_w','?')}W
│    {d.get('pv_input_voltage_v','?')}V  {d.get('pv_input_current_a','?')}A
├─────────────────────────────────┤
│ 🔌 Las        {d.get('ac_output_w','?')}W  ({d.get('output_load_pct','?')}%)
│    {d.get('ac_output_voltage_v','?')}V
├─────────────────────────────────┤
│ ⚡ Grid       {d.get('grid_voltage_v','?')}V  {d.get('grid_freq_hz','?')}Hz
│ 🌡  Temp      {d.get('inverter_temp_c','?')}°C
│ 📍 Modus     {d.get('device_mode','?')}
└─────────────────────────────────┘""")

def scan():
    import ipaddress, concurrent.futures
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8",80))
        own = s.getsockname()[0]; s.close()
    except:
        own = "192.168.1.1"
    net = str(ipaddress.IPv4Network(own+"/24", strict=False))
    hosts = [str(h) for h in ipaddress.IPv4Network(net).hosts()]
    print(f"Skandeer {net} op poort 8899...")
    found = []
    def chk(ip):
        try:
            with socket.create_connection((ip,8899),timeout=1): return ip
        except: return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        for r in ex.map(chk, hosts):
            if r: found.append(r); print(f"  ✓ Gevind: {r}")
    if not found: print("  Niks gevind nie — is die dongle op dieselfde WiFi?")
    return found

def stats(con):
    row = con.execute("""
        SELECT COUNT(*), ROUND(AVG(bat_pct),1), MIN(bat_pct), MAX(bat_pct),
               ROUND(AVG(pv_w),0), MAX(pv_w), ROUND(AVG(out_w),0), MAX(out_w)
        FROM readings WHERE ts >= datetime('now','-24 hours','localtime')
    """).fetchone()
    labels = ["Lesings","Gem Bat%","Min Bat%","Max Bat%","Gem PV W","Max PV W","Gem Las W","Max Las W"]
    print("\n=== 24-Uur Statistieke ===")
    for l,v in zip(labels, row): print(f"  {l:<15} {v}")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--once",  action="store_true")
    p.add_argument("--scan",  action="store_true")
    p.add_argument("--stats", action="store_true")
    p.add_argument("--ip",    type=str)
    args = p.parse_args()

    cfg = load_cfg()
    if args.ip: cfg["ip"] = args.ip

    if args.scan:
        scan(); sys.exit()

    con = init_db(cfg["db"])

    if args.stats:
        stats(con); sys.exit()

    def poll():
        raw = query_inverter(cfg["ip"], cfg["port"], cfg["timeout"])
        if not raw: log.warning("Geen respons"); return
        d = decode_response(raw)
        if not d: log.warning(f"Parseer misluk. HEX: {raw.hex()}"); return
        save(con, d)
        print_data(d)

    if args.once:
        poll(); sys.exit()

    log.info(f"Begin peil {cfg['ip']} elke {cfg['interval']}s — Ctrl+C om te stop")
    try:
        while True:
            poll()
            time.sleep(cfg["interval"])
    except KeyboardInterrupt:
        print("\nGestop.")
PYEOF

chmod +x monitor.py

echo "[4/4] Klaar!"
echo ""
echo "╔══════════════════════════════════════╗"
echo "║  Volgende stappe:                    ║"
echo "║                                      ║"
echo "║  1. Stel IP in:                      ║"
echo "║     nano ~/axpert/config.py          ║"
echo "║                                      ║"
echo "║  2. Soek dongle:                     ║"
echo "║     python ~/axpert/monitor.py --scan║"
echo "║                                      ║"
echo "║  3. Toets:                           ║"
echo "║     python ~/axpert/monitor.py --once║"
echo "║                                      ║"
echo "║  4. Begin peil:                      ║"
echo "║     python ~/axpert/monitor.py       ║"
echo "╚══════════════════════════════════════╝"
echo ""
