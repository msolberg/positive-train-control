"""Raspberry Pi web API for bidirectional PWM train control.

Run this on Raspberry Pi OS after copying settings.py.example to settings.py.
The PWM output is initialized off before the HTTP server accepts connections.
"""

import json
import signal
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from gpiozero import PWMOutputDevice
from gpiozero.pins.lgpio import LGPIOFactory

from settings import (
    BIND_ADDRESS,
    FORWARD_INPUT_GPIO,
    HTTP_PORT,
    PWM_FREQUENCY_HZ,
    REVERSE_INPUT_GPIO,
    REVERSAL_COAST_SECONDS,
    SUPPLY_VOLTAGE,
)


# GPIO Zero's native fallback has no PWM support. Use lgpio explicitly so an
# incomplete installation cannot silently select that fallback. lgpio works on
# current Raspberry Pi OS releases, including the Pi 5.
_pin_factory = LGPIOFactory()

# PWMOutputDevice uses BCM GPIO numbering. On a DRV8871, IN1 high / IN2 low
# drives OUT1 to OUT2; IN1 low / IN2 high reverses it. Both inputs low coast.
_forward_pwm = PWMOutputDevice(
    FORWARD_INPUT_GPIO,
    active_high=True,
    initial_value=0,
    frequency=PWM_FREQUENCY_HZ,
    pin_factory=_pin_factory,
)
_reverse_pwm = PWMOutputDevice(
    REVERSE_INPUT_GPIO,
    active_high=True,
    initial_value=0,
    frequency=PWM_FREQUENCY_HZ,
    pin_factory=_pin_factory,
)
_speed_percent = 0.0
_state_lock = threading.Lock()


CONTROL_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>Train Control</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101820;color:#f7f9fb;font:18px system-ui,sans-serif;min-height:100vh;display:grid;place-items:center}.card{width:min(100%,34rem);padding:1.5rem}h1{margin:0 0 .25rem;font-size:2rem}.sub,#message{color:#b9c5d0}#voltage{font-size:3.5rem;font-weight:700;margin:1.25rem 0 .25rem}input[type=range]{width:100%;height:3rem;accent-color:#35b779}input[type=number]{width:100%;font:inherit;padding:.8rem;border-radius:.5rem;border:1px solid #718096;margin:1rem 0;background:#fff;color:#101820}button{width:100%;border:0;border-radius:.6rem;padding:1rem;font:700 1.1rem system-ui;background:#e5484d;color:#fff;min-height:3.5rem}button:disabled,input:disabled{opacity:.55}#message{min-height:1.5rem;margin-top:1rem;font-size:.9rem}</style>
</head><body><main class="card"><h1>Train Control</h1><div class="sub">Forward / reverse</div><div id="voltage">-- V</div><label for="slider">Track voltage (+ forward, − reverse)</label><input id="slider" type="range" min="-1" max="1" step="0.1" disabled><label for="number">Set voltage (V)</label><input id="number" type="number" min="-1" max="1" step="0.1" inputmode="decimal" disabled><button id="stop" type="button" disabled>STOP</button><div id="message" role="status">Connecting...</div></main>
<script>
const slider=document.getElementById('slider'),number=document.getElementById('number'),display=document.getElementById('voltage'),stop=document.getElementById('stop'),message=document.getElementById('message');
function show(s){const v=Number(s.track_voltage),direction=s.direction==='stopped'?'stopped':s.direction;display.textContent=v.toFixed(1)+' V';slider.value=v;number.value=v;message.textContent='Supply: '+Number(s.supply_voltage).toFixed(1)+' V · '+direction}
async function request(url,options){const r=await fetch(url,options);const data=await r.json();if(!r.ok)throw Error(data.error||'Request failed');return data}
async function setVoltage(value){try{const s=await request('/api/track?voltage='+encodeURIComponent(value),{method:'PUT'});show(s)}catch(e){message.textContent='Could not set voltage: '+e.message}}
async function load(){try{const s=await request('/api/status');const max=Number(s.supply_voltage);slider.min=-max;slider.max=max;number.min=-max;number.max=max;show(s);slider.disabled=false;number.disabled=false;stop.disabled=false}catch(e){message.textContent='Could not connect. Reload to try again.'}}
slider.addEventListener('input',()=>{display.textContent=Number(slider.value).toFixed(1)+' V'});slider.addEventListener('change',()=>setVoltage(slider.value));number.addEventListener('change',()=>setVoltage(number.value));stop.addEventListener('click',async()=>{try{show(await request('/api/stop',{method:'POST'}))}catch(e){message.textContent='Could not stop: '+e.message}});load();
</script></body></html>"""


def set_duty(percent):
    """Set signed PWM duty cycle: positive forward, negative reverse."""
    global _speed_percent
    percent = float(percent)
    if not -100 <= percent <= 100:
        raise ValueError("duty must be between -100 and 100")
    with _state_lock:
        reversing = percent and _speed_percent and percent * _speed_percent < 0
        if reversing:
            # Coast before changing H-bridge polarity. This prevents the train
            # motor and driver from being commanded directly from forward to
            # reverse while current is still flowing.
            _forward_pwm.value = 0
            _reverse_pwm.value = 0
            time.sleep(REVERSAL_COAST_SECONDS)
        if percent > 0:
            _reverse_pwm.value = 0
            _forward_pwm.value = percent / 100
        elif percent < 0:
            _forward_pwm.value = 0
            _reverse_pwm.value = -percent / 100
        else:
            _forward_pwm.value = 0
            _reverse_pwm.value = 0
        _speed_percent = percent
    return percent


def set_track_voltage(voltage):
    """Set signed estimated track voltage from -SUPPLY_VOLTAGE to +SUPPLY_VOLTAGE."""
    voltage = float(voltage)
    if not -SUPPLY_VOLTAGE <= voltage <= SUPPLY_VOLTAGE:
        raise ValueError(
            "voltage must be between -{} and {}".format(SUPPLY_VOLTAGE, SUPPLY_VOLTAGE)
        )
    set_duty(voltage * 100 / SUPPLY_VOLTAGE)
    return voltage


def off():
    """Immediately switch track power off."""
    return set_duty(0)


def _local_ip():
    """Return the primary LAN address when it can be determined."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 1))
        return probe.getsockname()[0]
    except OSError:
        return "localhost"
    finally:
        probe.close()


def _status():
    with _state_lock:
        speed_percent = _speed_percent
    direction = "stopped"
    if speed_percent > 0:
        direction = "forward"
    elif speed_percent < 0:
        direction = "reverse"
    return {
        "ip": _local_ip(),
        "supply_voltage": SUPPLY_VOLTAGE,
        "speed_percent": speed_percent,
        "track_voltage": SUPPLY_VOLTAGE * speed_percent / 100,
        "direction": direction,
    }


def _voltage_from_request(handler):
    query = parse_qs(urlparse(handler.path).query)
    if "voltage" in query:
        return query["voltage"][-1]
    content_length = int(handler.headers.get("Content-Length", "0"))
    if content_length:
        payload = json.loads(handler.rfile.read(content_length).decode("utf-8"))
        return payload["voltage"]
    raise ValueError('provide voltage as ?voltage=... or JSON {"voltage": ...}')


class ControlRequestHandler(BaseHTTPRequestHandler):
    """HTTP endpoints for status, speed control, and the built-in control UI."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format_string, *args):
        print("{} - {}".format(self.address_string(), format_string % args))

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self):
        body = CONTROL_PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        wants_html = "text/html" in self.headers.get("Accept", "")
        if path == "/ui" or (path == "/" and wants_html):
            self._send_html()
        elif path in ("/", "/api/status"):
            self._send_json(200, _status())
        else:
            self._send_json(404, {"error": "unknown endpoint"})

    def do_POST(self):
        self._control_request()

    def do_PUT(self):
        self._control_request()

    def _control_request(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/track":
                voltage = set_track_voltage(_voltage_from_request(self))
                response = _status()
                response["requested_voltage"] = voltage
                self._send_json(200, response)
            elif path == "/api/stop" and self.command == "POST":
                off()
                self._send_json(200, _status())
            else:
                self._send_json(404, {"error": "unknown endpoint"})
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self._send_json(400, {"error": str(error)})


def serve():
    """Serve the control application using the Pi's existing network."""
    off()
    server = ThreadingHTTPServer((BIND_ADDRESS, HTTP_PORT), ControlRequestHandler)
    ip_address = _local_ip()
    print("REST API listening at http://{}:{}".format(ip_address, HTTP_PORT))
    try:
        server.serve_forever()
    finally:
        off()
        server.server_close()
        _forward_pwm.close()
        _reverse_pwm.close()
        _pin_factory.close()


def _shutdown(_signal_number, _frame):
    raise KeyboardInterrupt


signal.signal(signal.SIGINT, _shutdown)
signal.signal(signal.SIGTERM, _shutdown)


if __name__ == "__main__":
    serve()
