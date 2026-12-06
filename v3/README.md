# Axpert Monitor v3: hibriede lewendige bron

Lees jou Axpert VM IV elke paar sekondes **direk van die WiFi Plug Pro** af, en val
outomaties terug op die wolk as jy nie by die huis is nie.

| Volgorde | Bron | Wanneer |
|---|---|---|
| 1 | **Direk**: WiFi Plug Pro op jou netwerk | Altyd as die foon by die huis is (elke 5 s) |
| 2 | **SmartESS-wolk** (`android.shinemonitor.com`) | As direk langer as 20 s niks gee nie |
| 3 | **DESS Monitor-wolk** | As SmartESS ook faal |

Die wolk hou aan werk terwyl v3 loop: die diens stuur die logger se verkeer deur
na `ess.eybond.com:502`, so SmartESS en DESS kry steeds hul data.

## Hoe dit werk (kort)

* 'n UDP-boodskap `set>server=<foon>:8899;` na poort 58899 laat die logger na die foon toe bel.
* Die diens open self 'n verbinding na die Eybond-wolk en stuur alles deur (man in die middel).
* Tussenin vra hy self `CMSG INV-HB` en kry 'n 84-greep pakkie met al die lewendige waardes.
* Krag word bereken soos DESS dit doen: **PV W = PV V × laai A**, **Load W = load % × 10 kW**.
* As die diens stop, wys hy die logger terug na die wolk. Selfs sonder dit gaan die
  logger binne minute vanself terug.

## Installeer (Termux)

```bash
cd ~/storage/downloads/axpert-monitor/v3
cp config.example.json config.json
nano config.json          # vul SmartESS en DESS se aanmelding in (vir die wolk-terugval)
bash start_v3.sh
```

Maak `http://127.0.0.1:8002/` oop. v2 (poort 8001) kan intussen langsaan bly loop.

Ander opdragte: `bash start_v3.sh status`, `bash start_v3.sh log`, `bash start_v3.sh stop`.

## App-modus (een tik)

```bash
bash install_app.sh
```

Voeg dan die **Termux:Widget**-widget op jou tuisskerm by en kies **Axpert Solar**.
Een tik begin die diens (as dit nog nie loop nie) en maak die dashboard oop.

Vir 'n eie app sonder blaaierbalk: maak die dashboard in Chrome oop, kies dan
⋮ > **Add to Home screen** > **Install**. Die ikoon open dan direk in sy eie venster.
(Die diens moet steeds loop, en die widget sorg daarvoor.)

## Geskiedenis

* Die diens stoor self elke 30 s ('n direkte meting) of elke 60 s ('n wolkmeting as jy weg is).
* **Gaping-vuller:** 'n minuut ná die begin, en daarna elke 6 uur, kyk hy na die afgelope
  3 dae (`backfill_days`) en vul gapings uit die wolk in (diens af, foon dood, ens.).
* **Eenmalige invoer** van ou geskiedenis (vul net gapings, veilig om te herhaal):

```bash
python axpert_v3.py --import 2026-09-01 2026-12-06
```

## API

| Pad | Gee |
|---|---|
| `/api/live` | Huidige meting, watter bron, ouderdom, status van al drie bronne |
| `/api/day?date=YYYY-MM-DD` | 5-minuut-gemiddeldes vir 'n dag plus kWh-totale |
| `/api/month?ym=YYYY-MM` | kWh per dag vir 'n maand |
| `/api/recent?s=900` | Rou metings van die laaste *s* sekondes |

## Greep-kaart van die INV-HB-pakkie

Bevestig teen SmartESS op 5 en 6 Des 2026. Alle 16-bis-waardes is little-endian.

| Greep | Veld | Skaal |
|---|---|---|
| 0–3 | `VPHB` | merker |
| 14 / 15 | inverter-firmware hoof / sekondêr | |
| 17–18 / 19–20 | grid-insette V / Hz | ÷10 |
| 21–22 / 23–24 | AC-uitset V / Hz | ÷10 |
| 25–26 | battery V | ÷10 |
| 27 | battery % | |
| 28 | inverter- (grid-) laaistroom A | |
| 29 | load % | |
| 30 | inverter-temperatuur °C | |
| 31 | statuskode | |
| 32 / 33–34 | looptyd: tiendes / ure | |
| 35 | moduskode (6 = inverter mode) | |
| 36 | aantal batterye | |
| 37 / 38 | controller-firmware | |
| 39–40 | PV V | heel volt |
| 41 | controller- (PV-) laaistroom A | |
| 42 | controller-temperatuur °C | |

Nog onbekend: greep 5 (8 snags, 12 bedags), 43–49 en 50–83 (status-vlae; greep 71 beweeg met PV).

## Toets sonder die regte logger

```bash
python tools/simulate.py &        # vals logger + vals Eybond-wolk
python tools/fake_cloud_api.py &   # vals SmartESS/DESS-API (kontroleer handtekeninge)
# config.json: {"logger_ip":"127.0.0.1","cloud_host":"127.0.0.1","cloud_port":15502}
python axpert_v3.py
```
