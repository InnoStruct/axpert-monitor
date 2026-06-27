# ============================================================
# Axpert VM IV — WiFi Plug Pro Direkte Monitor
# Configureer hierdie lêer voor gebruik
# ============================================================

# IP-adres van die WiFi Plug Pro op jou netwerk
# Kyk in jou router se DHCP-lys vir die Eybond/Plug Pro apparaat
DONGLE_IP = "192.168.1.100"   # <-- verander hierdie

# TCP poort (tipies 8899 vir Eybond WiFi Plug Pro)
DONGLE_PORT = 8899

# Verbindings-timeout in sekondes
TIMEOUT = 10

# Hoe dikwels om data te peil (sekondes)
POLL_INTERVAL = 30

# SQLite databasis lêerpad
DB_PATH = "axpert_data.db"

# Protokol (2428 of 2341 — laat as is, word outomaties gedetekteer)
PROTOCOL = None  # None = outomaties
