#!/data/data/com.termux/files/usr/bin/bash
# Installeer die een-tik "Axpert Solar"-ikoon vir Termux:Widget.
#   bash install_app.sh
# Daarna: hou jou vinger op die tuisskerm > Widgets > Termux:Widget, en kies "Axpert Solar".
set -e
V3="$(cd "$(dirname "$0")" && pwd)"
mkdir -p ~/.shortcuts/tasks ~/.shortcuts/icons
cat > ~/.shortcuts/tasks/"Axpert Solar" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
# Begin die diens (as dit nog nie loop nie) en maak die dashboard oop.
bash "$V3/start_v3.sh" >/dev/null 2>&1
for i in \$(seq 1 15); do
  curl -s -o /dev/null http://127.0.0.1:8002/api/live && break
  sleep 1
done
termux-open-url http://127.0.0.1:8002/
EOF
chmod +x ~/.shortcuts/tasks/"Axpert Solar"
cp "$V3/app/icon-192.png" ~/.shortcuts/icons/"Axpert Solar.png" 2>/dev/null || true
echo "Ikoon geïnstalleer: ~/.shortcuts/tasks/Axpert Solar"
echo "Voeg nou die Termux:Widget-widget op jou tuisskerm by (of verfris dit as dit reeds daar is)."
