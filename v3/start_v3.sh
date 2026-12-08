#!/data/data/com.termux/files/usr/bin/bash
# Axpert Monitor v3 — begin / stop / status / log
#   bash start_v3.sh          begin (in agtergrond)
#   bash start_v3.sh stop     stop (logger word terug na die wolk gewys)
#   bash start_v3.sh status   kyk of dit loop
#   bash start_v3.sh log      volg die log
cd "$(dirname "$0")"
PID=v3.pid
LOG=v3.log

running() { [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; }

case "${1:-start}" in
  stop)
    if running; then kill -TERM "$(cat "$PID")"; sleep 3; echo "Gestop."
    elif pgrep -f "python.*axpert_v3.py" >/dev/null; then pkill -TERM -f "python.*axpert_v3.py"; sleep 3; echo "Gestop (sonder PID-lêer)."
    else echo "Loop nie."; fi
    rm -f "$PID"; command -v termux-wake-unlock >/dev/null && termux-wake-unlock ;;
  status)
    if running; then echo "Loop (PID $(cat "$PID"))"; curl -s "http://127.0.0.1:8002/api/live" | python -c "
import json,sys
j=json.load(sys.stdin); s=j.get('snapshot') or {}; l=j['link']
print('Bron:', s.get('source'), '| ouderdom:', s.get('age_s'), 's | logger:', l['state'], '| polls', l['ok'], '/', l['polls'])"
    else echo "Loop nie."; fi ;;
  log) tail -f "$LOG" ;;
  start)
    if running; then echo "Loop reeds (PID $(cat "$PID"))."; exit 0; fi
    if pgrep -f "python.*axpert_v3.py" >/dev/null; then echo "'n Ou v3 loop nog sonder PID-lêer; stop dit eers: bash start_v3.sh stop"; exit 1; fi
    [ -f config.json ] || { echo "Skep eers config.json (kopieer config.example.json)."; exit 1; }
    command -v termux-wake-lock >/dev/null && termux-wake-lock
    nohup python axpert_v3.py >> "$LOG" 2>&1 &
    echo $! > "$PID"
    sleep 4
    tail -5 "$LOG"
    echo
    echo "Dashboard: http://127.0.0.1:8002/" ;;
  *) echo "Gebruik: bash start_v3.sh [start|stop|status|log]" ;;
esac
