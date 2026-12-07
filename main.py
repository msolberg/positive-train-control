"""Pico W WPA2 access-point web API for forward-only PWM train control.

Copy settings.py.example to settings.py, choose access-point credentials, then
copy both files to the Pico as :main.py and :settings.py. The PWM output is
always initialized off before the access point or HTTP server starts.
"""

import gc
import socket

import network
import ujson
from machine import Pin, PWM

from settings import ACCESS_POINT_SSID, ACCESS_POINT_PASSWORD, SUPPLY_VOLTAGE


# Physical Pico pin 1 is GPIO 0. It connects to the MOSFET driver's IN pin.
GATE_PIN = 0
PWM_FREQUENCY_HZ = 20_000
HTTP_PORT = 80
ACCESS_POINT_IP = "192.168.4.1"

# A PWM peripheral retains its output without CPU intervention. Initialize it
# off so a reboot cannot inadvertently power the track.
_pwm = PWM(Pin(GATE_PIN, Pin.OUT), freq=PWM_FREQUENCY_HZ, duty_u16=0)
_speed_percent = 0.0


# Kept in firmware rather than a separate file so deployment still consists of
# only main.py and the local settings.py.  It deliberately uses no framework or
# external assets: a phone connected to the Pico AP has no internet access.
CONTROL_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>Train Control</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101820;color:#f7f9fb;font:18px system-ui,sans-serif;min-height:100vh;display:grid;place-items:center}.card{width:min(100%,34rem);padding:1.5rem}h1{margin:0 0 .25rem;font-size:2rem}.sub,#message{color:#b9c5d0}#voltage{font-size:3.5rem;font-weight:700;margin:1.25rem 0 .25rem}input[type=range]{width:100%;height:3rem;accent-color:#35b779}input[type=number]{width:100%;font:inherit;padding:.8rem;border-radius:.5rem;border:1px solid #718096;margin:1rem 0;background:#fff;color:#101820}button{width:100%;border:0;border-radius:.6rem;padding:1rem;font:700 1.1rem system-ui;background:#e5484d;color:#fff;min-height:3.5rem}button:disabled,input:disabled{opacity:.55}#message{min-height:1.5rem;margin-top:1rem;font-size:.9rem}</style>
</head><body><main class="card"><h1>Train Control</h1><div class="sub">Forward only</div><div id="voltage">-- V</div><label for="slider">Track voltage</label><input id="slider" type="range" min="0" max="1" step="0.1" disabled><label for="number">Set voltage (V)</label><input id="number" type="number" min="0" max="1" step="0.1" inputmode="decimal" disabled><button id="stop" type="button" disabled>STOP</button><div id="message" role="status">Connecting...</div></main>
<script>
const slider=document.getElementById('slider'),number=document.getElementById('number'),display=document.getElementById('voltage'),stop=document.getElementById('stop'),message=document.getElementById('message');
function show(s){const v=Number(s.track_voltage);display.textContent=v.toFixed(1)+' V';slider.value=v;number.value=v;message.textContent='Supply: '+Number(s.supply_voltage).toFixed(1)+' V'}
async function request(url,options){const r=await fetch(url,options);const data=await r.json();if(!r.ok)throw Error(data.error||'Request failed');return data}
async function setVoltage(value){try{const s=await request('/api/track?voltage='+encodeURIComponent(value),{method:'PUT'});show(s)}catch(e){message.textContent='Could not set voltage: '+e.message}}
async function load(){try{const s=await request('/api/status');const max=Number(s.supply_voltage);slider.max=max;number.max=max;show(s);slider.disabled=false;number.disabled=false;stop.disabled=false}catch(e){message.textContent='Could not connect. Reload to try again.'}}
slider.addEventListener('input',()=>{display.textContent=Number(slider.value).toFixed(1)+' V'});slider.addEventListener('change',()=>setVoltage(slider.value));number.addEventListener('change',()=>setVoltage(number.value));stop.addEventListener('click',async()=>{try{show(await request('/api/stop',{method:'POST'}))}catch(e){message.textContent='Could not stop: '+e.message}});load();
</script></body></html>"""


def set_duty(percent):
    """Set the forward-only PWM duty cycle, from 0 to 100 percent."""
    global _speed_percent
    percent = float(percent)
    if not 0 <= percent <= 100:
        raise ValueError("duty must be between 0 and 100")
    _pwm.duty_u16(round(percent * 65535 / 100))
    _speed_percent = percent
    return percent


def set_track_voltage(voltage):
    """Set approximate average track voltage from 0 through SUPPLY_VOLTAGE.

    This is calculated from PWM duty cycle; it is not a voltage measurement.
    """
    voltage = float(voltage)
    if not 0 <= voltage <= SUPPLY_VOLTAGE:
        raise ValueError("voltage must be between 0 and {}".format(SUPPLY_VOLTAGE))
    set_duty(voltage * 100 / SUPPLY_VOLTAGE)
    return voltage


def off():
    """Immediately switch track power off."""
    return set_duty(0)


def start_access_point():
    """Start a WPA2 access point at the fixed address 192.168.4.1."""
    if not 8 <= len(ACCESS_POINT_PASSWORD) <= 63:
        raise ValueError("ACCESS_POINT_PASSWORD must contain 8 to 63 characters")

    # Do not leave a failed/previous station connection consuming the radio.
    network.WLAN(network.WLAN.IF_STA).active(False)
    ap = network.WLAN(network.WLAN.IF_AP)
    ap.active(False)
    # Configure before activating the AP. Do not set max_clients here: the
    # installed Pico 2 W firmware rejects that optional configuration field.
    ap.config(ssid=ACCESS_POINT_SSID, key=ACCESS_POINT_PASSWORD)
    ap.ifconfig((ACCESS_POINT_IP, "255.255.255.0", ACCESS_POINT_IP, ACCESS_POINT_IP))
    ap.active(True)
    print("Access point ready: {} at http://{}".format(
        ACCESS_POINT_SSID, ACCESS_POINT_IP
    ))
    return ACCESS_POINT_IP


def _parse_query(path):
    """Return (path_without_query, {query_key: query_value})."""
    if "?" not in path:
        return path, {}
    path, query_string = path.split("?", 1)
    query = {}
    for item in query_string.split("&"):
        if "=" in item:
            key, value = item.split("=", 1)
            query[key] = value
    return path, query


def _request(client):
    """Read one small HTTP request and return method, target, headers, body."""
    client.settimeout(2)
    data = b""
    while b"\r\n\r\n" not in data and len(data) < 4096:
        chunk = client.recv(512)
        if not chunk:
            break
        data += chunk
    if b"\r\n\r\n" not in data:
        raise ValueError("incomplete HTTP request")

    header_bytes, body = data.split(b"\r\n\r\n", 1)
    lines = header_bytes.decode().split("\r\n")
    method, target, _version = lines[0].split(" ", 2)
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.lower()] = value.strip()

    content_length = int(headers.get("content-length", "0"))
    while len(body) < content_length:
        chunk = client.recv(content_length - len(body))
        if not chunk:
            break
        body += chunk
    return method, target, headers, body


def _json_response(client, status, payload):
    body = ujson.dumps(payload)
    response = (
        "HTTP/1.1 {}\r\n"
        "Content-Type: application/json\r\n"
        "Content-Length: {}\r\n"
        "Connection: close\r\n\r\n{}"
    ).format(status, len(body), body)
    client.sendall(response.encode())


def _html_response(client):
    """Return the self-contained, phone-friendly control page."""
    body = CONTROL_PAGE.encode()
    response = (
        "HTTP/1.1 200 OK\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "Content-Length: {}\r\n"
        "Connection: close\r\n\r\n"
    ).format(len(body)).encode()
    client.sendall(response + body)


def _status(ip_address):
    return {
        "ip": ip_address,
        "supply_voltage": SUPPLY_VOLTAGE,
        "speed_percent": _speed_percent,
        "track_voltage": SUPPLY_VOLTAGE * _speed_percent / 100,
        "direction": "forward_only",
    }


def _voltage_from_request(target, body):
    _path, query = _parse_query(target)
    if "voltage" in query:
        return query["voltage"]
    if body:
        payload = ujson.loads(body.decode())
        return payload["voltage"]
    raise ValueError("provide voltage as ?voltage=... or JSON {\"voltage\": ...}")


def handle_client(client, ip_address):
    """Handle one request. Invalid requests leave the current speed unchanged."""
    try:
        method, target, headers, body = _request(client)
        path, _query = _parse_query(target)

        # Browsers ask for HTML at / while API clients retain the original JSON
        # status response there.  /ui always serves the page explicitly.
        wants_html = "text/html" in headers.get("accept", "")
        if method == "GET" and (path == "/ui" or (path == "/" and wants_html)):
            _html_response(client)
        elif method == "GET" and path in ("/", "/api/status"):
            _json_response(client, "200 OK", _status(ip_address))
        elif method in ("POST", "PUT") and path == "/api/track":
            voltage = set_track_voltage(_voltage_from_request(target, body))
            response = _status(ip_address)
            response["requested_voltage"] = voltage
            _json_response(client, "200 OK", response)
        elif method == "POST" and path == "/api/stop":
            off()
            _json_response(client, "200 OK", _status(ip_address))
        else:
            _json_response(client, "404 Not Found", {"error": "unknown endpoint"})
    except (ValueError, KeyError, TypeError) as error:
        _json_response(client, "400 Bad Request", {"error": str(error)})
    except Exception as error:
        # Keep the current PWM state on a transient request/socket error.
        print("Request error:", error)
        try:
            _json_response(client, "500 Internal Server Error", {"error": "server error"})
        except Exception:
            pass
    finally:
        client.close()
        gc.collect()


def serve():
    """Start the access point then serve requests forever on HTTP port 80."""
    off()
    ip_address = start_access_point()
    address = socket.getaddrinfo("0.0.0.0", HTTP_PORT)[0][-1]
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(address)
    server.listen(1)
    print("REST API listening at http://{}".format(ip_address))
    while True:
        client, _remote_address = server.accept()
        handle_client(client, ip_address)


if __name__ == "__main__":
    serve()
