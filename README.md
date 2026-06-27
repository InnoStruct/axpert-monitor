# Axpert VM IV — WiFi Plug Pro Direkte Monitor

Peil jou Axpert VM IV inverter **direk** op jou plaaslike netwerk —
geen wolk, geen Smart ESS, geen Eybond-bediener betrokke nie.

Data gaan direk na 'n plaaslike SQLite-databasis.

---

## Vereistes

```
pip install pymodbus  # opsioneel, net vir uitbreiding
```

Geen derde-party pakkette nodig vir basiese gebruik — net Python 3.11+.

---

## Stap 1: Vind die dongle se IP

### Opsie A — Outomatiese skandering
```bash
python monitor.py --scan
```
Dit skandeer jou /24 netwerk op poort 8899 en wys enige gevonde dongle.

### Opsie B — Router DHCP-lys
1. Gaan na jou router se admin bladsy (tipies 192.168.1.1 of 192.168.0.1)
2. Kyk onder "Connected Devices" of "DHCP Clients"
3. Soek vir 'n apparaat genaamd "Eybond", "PLUG-PRO", of soortgelyk

---

## Stap 2: Stel config.py op

Open `config.py` en verander:
```python
DONGLE_IP = "192.168.1.XXX"   # jou dongle se IP
```

---

## Stap 3: Toets verbinding

```bash
python monitor.py --once
```

As dit werk, sien jy iets soos:
```
==================================================
  Axpert VM IV — 2026-06-27 14:30:00
==================================================

⚡ Grid
  Spanning             230.0 V
  Frekwensie           50.0 Hz

🔋 Batterij
  Spanning             52.4 V
  Kapasiteit           87 %
  ...
```

---

## Stap 4: Begin peil

```bash
# Peil elke 30 sekondes (verstek)
python monitor.py

# Peil elke 60 sekondes
# (verander POLL_INTERVAL in config.py)
```

---

## Nuttige opdragte

| Opdrag | Beskrywing |
|--------|-----------|
| `python monitor.py --scan` | Soek dongle op netwerk |
| `python monitor.py --once` | Peil een keer |
| `python monitor.py --stats` | 24-uur statistieke |
| `python monitor.py --latest` | Laaste 5 lesings |
| `python monitor.py --ip 192.168.1.50` | Oorskryf IP tydelik |
| `python monitor.py --debug` | Wys rou HEX data |

---

## Databasis

Data word gestoor in `axpert_data.db` (SQLite).
Jy kan dit oopmaak met enige SQLite-nutsding:

```bash
# Installeer DB Browser vir SQLite (gratis)
# https://sqlitebrowser.org/

# Of via Python:
python -c "from database import get_stats; print(get_stats('axpert_data.db'))"
```

---

## Probleemoplossing

**Geen verbinding nie:**
- Maak seker die dongle is op dieselfde WiFi-netwerk
- Probeer `--scan` om die regte IP te vind
- Probeer poort 8899, 8888, of 502 in config.py

**Data lyk verkeerd:**
- Voer `--debug` vlag in en deel die rou HEX
- Verskillende firmware-weergawes gebruik soms ander register-offsets

---

## Volgende stap: Eie dashboard

Sodra data in SQLite vloei, kan jy:
- 'n Flask/PHP API bou bo-op die databasis
- Grafieke teken met Chart.js
- SMS/e-pos waarskuwings stuur (bv. batterij < 20%)
