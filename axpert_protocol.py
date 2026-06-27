"""
axpert_protocol.py
Dekodeer die Eybond WiFi Plug Pro Modbus TCP pakket vir Axpert VM IV.
Gebaseer op: suletom/EASUN-ISOLAR-SMX-II-CONTROL & Antoxa1081/smart-ess-api-gateway
"""

import socket
import struct
import logging

logger = logging.getLogger(__name__)

# Opdrag wat 'n alles-in-een datapakket versoek
ALL_IN_ONE_CMD = bytes.fromhex("aaaa00010003001100")

# Register-opdrag patroon (lees 'n spesifieke register)
# aaaa(trid) 0001(prot) 000a(len) ff(uid) 04(fc) ff(uid) 03(fc) XXXX(reg) 0001(count) XXXX(crc)
def build_register_cmd(register_addr: int) -> bytes:
    """Bou 'n Modbus TCP lees-opdrag vir 'n spesifieke register."""
    import struct
    crc = _crc16_modbus(bytes([0xff, 0x03]) + struct.pack(">HH", register_addr, 1))
    cmd = bytes([0xaa, 0xaa, 0x00, 0x01, 0x00, 0x0a,
                 0xff, 0x04,
                 0xff, 0x03]) + struct.pack(">H", register_addr) + b'\x00\x01' + struct.pack(">H", crc)
    return cmd


def _crc16_modbus(data: bytes) -> int:
    """CRC16/Modbus berekening."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def query_inverter(ip: str, port: int, timeout: int = 10) -> bytes | None:
    """
    Verbind na WiFi Plug Pro en versoek alles-in-een datapakket.
    Gee rou bytes terug of None as verbinding misluk.
    """
    try:
        with socket.create_connection((ip, port), timeout=timeout) as sock:
            sock.sendall(ALL_IN_ONE_CMD)
            response = b""
            sock.settimeout(timeout)
            while True:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                response += chunk
                if len(response) >= 100:  # genoeg data ontvang
                    break
            logger.debug(f"Rou respons ({len(response)} bytes): {response.hex()}")
            return response if response else None
    except socket.timeout:
        logger.warning(f"Timeout: geen respons van {ip}:{port}")
        return None
    except ConnectionRefusedError:
        logger.error(f"Verbinding geweier: {ip}:{port} — is die dongle aan?")
        return None
    except Exception as e:
        logger.error(f"Verbindingsfout: {e}")
        return None


def decode_response(data: bytes) -> dict | None:
    """
    Parseer die alles-in-een respons pakket van die WiFi Plug Pro.
    
    Gebaseer op Axpert/Easun register kaart:
    Tipieke respons struktuur na die aaaa...ff04 header.
    """
    if not data or len(data) < 20:
        logger.warning("Respons te kort om te parseer")
        return None

    try:
        # Soek die data-gedeelte na die header (aaaa 0001 ... ff 04)
        # Vind offset waar werklike data begin
        offset = _find_data_offset(data)
        if offset is None:
            logger.warning(f"Kan data-offset nie vind nie. Rou: {data.hex()}")
            return None

        d = data[offset:]

        def word(pos):
            """Lees 'n 2-byte unsigned integer op 'n posisie."""
            if pos + 2 > len(d):
                return None
            return struct.unpack(">H", d[pos:pos+2])[0]

        def signed_word(pos):
            """Lees 'n 2-byte signed integer op 'n posisie."""
            if pos + 2 > len(d):
                return None
            return struct.unpack(">h", d[pos:pos+2])[0]

        # Axpert VM IV register kaart (gebaseer op Voltronic/Easun protokol)
        result = {
            # Grid / AC inset
            "grid_voltage_v":         _safe_div(word(0), 10),
            "grid_freq_hz":           _safe_div(word(2), 10),

            # AC uitset
            "ac_output_voltage_v":    _safe_div(word(4), 10),
            "ac_output_freq_hz":      _safe_div(word(6), 10),
            "ac_output_va":           word(8),
            "ac_output_w":            word(10),
            "output_load_pct":        word(12),

            # Batterij
            "battery_voltage_v":      _safe_div(word(14), 10),
            "battery_charge_a":       word(16),
            "battery_discharge_a":    word(18),
            "battery_capacity_pct":   word(20),

            # Sonpanele (PV)
            "pv_input_voltage_v":     _safe_div(word(22), 10),
            "pv_input_current_a":     _safe_div(word(24), 10),
            "pv_charging_power_w":    word(26),

            # Temperatuur
            "inverter_temp_c":        signed_word(28),
            "battery_temp_c":         signed_word(30),

            # Modus
            "device_mode":            _decode_mode(word(32)),
            "device_mode_raw":        word(32),
        }

        # Verwyder None-waardes
        result = {k: v for k, v in result.items() if v is not None}
        return result

    except Exception as e:
        logger.error(f"Parseerfout: {e} | Rou data: {data.hex()}")
        return None


def _find_data_offset(data: bytes) -> int | None:
    """Soek die begin van die werklike inverter-data in die pakket."""
    # Soek die ff 04 patroon (response header marker)
    for i in range(len(data) - 1):
        if data[i] == 0xff and data[i+1] == 0x04:
            # Data begin 2 bytes later (na length byte)
            return i + 3
    # Probeer alternatiewe: soek net na die aaaa header
    if data[:2] == bytes([0xaa, 0xaa]):
        # Skip: 2(magic) + 2(trid) + 2(protid) + 2(length) + 1(uid) + 1(fc) + 1(length)
        return 11
    return None


def _safe_div(value, divisor):
    """Deel veilig — gee None terug as waarde None is."""
    if value is None:
        return None
    return round(value / divisor, 1)


def _decode_mode(raw: int | None) -> str:
    """Dekodeer inverter-modus kode na leesbare string."""
    if raw is None:
        return "Onbekend"
    modes = {
        0: "Power On",
        1: "Standby",
        2: "Lyne",
        3: "Battery",
        4: "Fout",
        5: "Hybrid",
        6: "Solar",
    }
    return modes.get(raw, f"Onbekend ({raw})")
