#!/data/data/com.termux/files/usr/bin/bash
# ============================================================
# Axpert Monitor — Termux Opstelling (een keer uitvoer)
# ============================================================

echo ""
echo "=== Axpert Monitor Termux Opstelling ==="
echo ""

# Opdateer pakkette
pkg update -y && pkg upgrade -y

# Installeer Python en benodigde tools
pkg install -y python python-pip

# Python pakkette (geen derde party vir kern — alles in stdlib)
# flask vir die klein interne webbediener
pip install flask

# Skep werk-gids
mkdir -p ~/axpert

# Kopieer lêers na ~/axpert (as hierdie skrip van 'n ander plek loop)
# Anders is die lêers reeds hier
echo ""
echo "✓ Opstelling voltooi!"
echo ""
echo "Volgende stappe:"
echo "  1. Stel jou IP in:  nano ~/axpert/config.py"
echo "  2. Soek dongle:     python ~/axpert/monitor.py --scan"
echo "  3. Toets:           python ~/axpert/monitor.py --once"
echo "  4. Begin monitor:   python ~/axpert/monitor.py"
echo "  5. Dashboard:       python ~/axpert/dashboard.py"
echo "     Maak blaaier:    http://localhost:5050"
echo ""
