"""
monitor.py
Hoof-loper vir die Axpert VM IV direkte monitor.

Gebruik:
    python monitor.py              # begin peil-lus
    python monitor.py --once       # peil een keer en wys resultaat
    python monitor.py --stats      # wys 24-uur statistieke
    python monitor.py --latest     # wys laaste 5 lesings
    python monitor.py --scan       # soek dongle op netwerk
"""

import sys
import time
import json
import logging
import argparse
import socket
from datetime import datetime

# Stel logging op
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger(__name__)


def load_config():
    """Laai konfigurasie — probeer config.py, anders gebruik verstek."""
    try:
        import config as cfg
        return {
            "ip":            cfg.DONGLE_IP,
            "port":          cfg.DONGLE_PORT,
            "timeout":       cfg.TIMEOUT,
            "poll_interval": cfg.POLL_INTERVAL,
            "db_path":       cfg.DB_PATH,
        }
    except ImportError:
        logger.warning("config.py nie gevind nie — gebruik verstekwaardes")
        return {
            "ip":            "192.168.1.100",
            "port":          8899,
            "timeout":       10,
            "poll_interval": 30,
            "db_path":       "axpert_data.db",
        }


def scan_network(timeout: int = 2) -> list[str]:
    """
    Eenvoudige netwerk-skandering vir dongle op poort 8899.
    Skandeer jou plaaslike /24 subnet.
    """
    import ipaddress
    import concurrent.futures

    # Vind eie IP om subnet te bepaal
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        own_ip = s.getsockname()[0]
        s.close()
    except Exception:
        own_ip = "192.168.1.1"

    network = str(ipaddress.IPv4Network(own_ip + "/24", strict=False))
    hosts = [str(h) for h in ipaddress.IPv4Network(network).hosts()]

    logger.info(f"Skandeer {network} op poort 8899...")
    found = []

    def check(ip):
        try:
            with socket.create_connection((ip, 8899), timeout=timeout):
                return ip
        except Exception:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as executor:
        results = executor.map(check, hosts)

    for r in results:
        if r:
            found.append(r)
            logger.info(f"  Gevind: {r}:8899")

    return found


def poll_once(cfg: dict) -> dict | None:
    """Peil die inverter een keer en stoor die resultaat."""
    from axpert_protocol import query_inverter, decode_response
    from database import save_reading

    logger.info(f"Peil {cfg['ip']}:{cfg['port']}...")
    raw = query_inverter(cfg["ip"], cfg["port"], cfg["timeout"])

    if raw is None:
        logger.warning("Geen data ontvang nie")
        return None

    data = decode_response(raw)
    if data is None:
        logger.warning("Kon data nie parseer nie")
        logger.debug(f"Rou HEX: {raw.hex()}")
        return None

    row_id = save_reading(cfg["db_path"], data, raw_hex=raw.hex())
    logger.info(f"[ID:{row_id}] Bat: {data.get('battery_capacity_pct', '?')}% | "
                f"PV: {data.get('pv_charging_power_w', '?')}W | "
                f"Las: {data.get('ac_output_w', '?')}W | "
                f"Modus: {data.get('device_mode', '?')}")
    return data


def print_pretty(data: dict) -> None:
    """Druk data in leesbare formaat."""
    print("\n" + "="*50)
    print(f"  Axpert VM IV — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("="*50)

    sections = {
        "⚡ Grid": [("grid_voltage_v", "Spanning", "V"), ("grid_freq_hz", "Frekwensie", "Hz")],
        "🔌 Uitset": [("ac_output_voltage_v", "Spanning", "V"), ("ac_output_freq_hz", "Frekwensie", "Hz"),
                      ("ac_output_w", "Drywing", "W"), ("output_load_pct", "Las", "%")],
        "🔋 Batterij": [("battery_voltage_v", "Spanning", "V"), ("battery_capacity_pct", "Kapasiteit", "%"),
                        ("battery_charge_a", "Laai", "A"), ("battery_discharge_a", "Ontlaai", "A"),
                        ("battery_temp_c", "Temp", "°C")],
        "☀️  Sonpanele": [("pv_input_voltage_v", "Spanning", "V"), ("pv_input_current_a", "Stroom", "A"),
                          ("pv_charging_power_w", "Drywing", "W")],
        "🌡️  Inverter": [("inverter_temp_c", "Temp", "°C"), ("device_mode", "Modus", "")],
    }

    for section, fields in sections.items():
        print(f"\n{section}")
        for key, label, unit in fields:
            val = data.get(key, "—")
            if val != "—" and unit:
                print(f"  {label:<20} {val} {unit}")
            else:
                print(f"  {label:<20} {val}")
    print()


def main():
    parser = argparse.ArgumentParser(description="Axpert VM IV Direkte Monitor")
    parser.add_argument("--once",   action="store_true", help="Peil een keer")
    parser.add_argument("--stats",  action="store_true", help="24-uur statistieke")
    parser.add_argument("--latest", action="store_true", help="Laaste 5 lesings")
    parser.add_argument("--scan",   action="store_true", help="Soek dongle op netwerk")
    parser.add_argument("--ip",     type=str,            help="Oorskryf IP-adres")
    parser.add_argument("--debug",  action="store_true", help="Verbose logging")
    args = parser.parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    cfg = load_config()
    if args.ip:
        cfg["ip"] = args.ip

    # Skandering
    if args.scan:
        found = scan_network()
        if found:
            print(f"\nDongle(s) gevind op poort 8899: {', '.join(found)}")
            print("Stel DONGLE_IP in config.py op een van bogenoemde.")
        else:
            print("\nGeen dongle gevind nie. Kontroleer verbinding.")
        return

    # Initialiseer databasis
    from database import init_db, get_latest, get_stats
    init_db(cfg["db_path"])

    # Statistieke
    if args.stats:
        stats = get_stats(cfg["db_path"], hours=24)
        print("\n=== 24-Uur Statistieke ===")
        for k, v in stats.items():
            print(f"  {k:<25} {v}")
        return

    # Laaste lesings
    if args.latest:
        rows = get_latest(cfg["db_path"], n=5)
        for row in rows:
            print(json.dumps(row, indent=2, ensure_ascii=False))
        return

    # Een keer peil
    if args.once:
        data = poll_once(cfg)
        if data:
            print_pretty(data)
        return

    # Peil-lus
    logger.info(f"Begin peil-lus elke {cfg['poll_interval']}s — druk Ctrl+C om te stop")
    try:
        while True:
            poll_once(cfg)
            time.sleep(cfg["poll_interval"])
    except KeyboardInterrupt:
        logger.info("Monitor gestop.")


if __name__ == "__main__":
    main()
