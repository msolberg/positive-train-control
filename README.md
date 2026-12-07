# Positive train control

Forward-only web control for a conventional DC model train, using a Raspberry
Pi Pico 2 W and a low-side MOSFET driver. The Pico creates its own Wi-Fi
network and provides a small REST API for setting the track's PWM duty cycle
as an approximate voltage.

This is not DCC control, and it does not measure the actual rail voltage.

## What it does

At boot the Pico:

1. Sets the MOSFET output off, so the track starts unpowered.
2. Creates a WPA2 Wi-Fi access point with the configured name and password.
3. Listens for HTTP requests at the fixed address `http://192.168.4.1/`.

The network does not provide internet access. When a phone or computer says
that the network has “no internet”, remain connected anyway.

## Hardware and wiring

The project is designed for the Adafruit single-channel MOSFET Driver or an
equivalent low-side MOSFET switch. The MOSFET controls forward motion only;
it cannot reverse the DC rail polarity.

```text
Pico physical pin 1 (GP0)  -> MOSFET IN
Pico GND                   -> MOSFET GND

Train DC supply +          -> MOSFET V+
Train DC supply -          -> MOSFET GND
MOSFET OUT+                -> track rail A
MOSFET OUT-                -> track rail B
```

Choose which rail is `OUT+` so the locomotive moves in the desired forward
direction. Reversing requires an H-bridge or separate polarity-reversing
circuit.

Use only a DC supply within the MOSFET board's voltage and current ratings.
The Pico controls the MOSFET signal; it must not power the train directly.

## Prerequisites

- Raspberry Pi Pico 2 W running MicroPython, tested with v1.29.0.
- `mpremote` installed on the computer used for deployment.
- A DC train supply and properly rated MOSFET driver.

## Configure and deploy

Create a local settings file. It is intentionally excluded from Git:

```sh
cp settings.py.example settings.py
```

Edit `settings.py`. The access-point password must contain 8 to 63 characters:

```python
ACCESS_POINT_SSID = "Pico-Train-Control"
ACCESS_POINT_PASSWORD = "choose-a-new-password"
SUPPLY_VOLTAGE = 12.0
```

`SUPPLY_VOLTAGE` must be the measured DC voltage at the MOSFET's `V+` input
when the train controller is at its intended full output. It is used only to
convert an API voltage request to PWM duty cycle.

Copy the application and settings to the Pico, then reboot it. Adjust the USB
device path if necessary.

```sh
mpremote connect /dev/ttyACM0 fs cp settings.py :settings.py
mpremote connect /dev/ttyACM0 fs cp main.py :main.py
mpremote connect /dev/ttyACM0 reset
```

To view startup logs and confirm the access point name, open the serial REPL:

```sh
mpremote connect /dev/ttyACM0 repl
```

Press `Ctrl-D` to soft-reboot. Expected output includes:

```text
Access point ready: Pico-Train-Control at http://192.168.4.1
REST API listening at http://192.168.4.1
```

Connect a phone or computer to the configured SSID. Open
`http://192.168.4.1/` in a browser for the mobile-friendly controller: drag
the slider and release it to apply a voltage, or use **STOP** to immediately
set the output to zero. The display is an estimated voltage, not a measured
rail voltage. If a phone does not show the page at the root address, open
`http://192.168.4.1/ui` explicitly.

Use `http://192.168.4.1` for API requests. Existing API clients that request
JSON (including `curl`) retain the original JSON response at `/`; the status
endpoint at `/api/status` is unambiguous.

## REST API

All successful responses are JSON. `track_voltage` is the configured supply
voltage multiplied by PWM duty cycle; it is an estimate, not feedback from a
sensor.

| Request | Description |
| --- | --- |
| `GET /` or `GET /api/status` | Read controller state. (`/` shows the control page to a web browser.) |
| `PUT` or `POST /api/track?voltage=4.5` | Set estimated track voltage. |
| `PUT` or `POST /api/track` with `{"voltage": 4.5}` JSON | Set estimated track voltage using a JSON body. |
| `POST /api/stop` | Set PWM to zero immediately. |

The requested voltage must be in the inclusive range `0` through
`SUPPLY_VOLTAGE`. Invalid requests return `400 Bad Request` and leave the
current speed unchanged.

Examples:

```sh
curl http://192.168.4.1/api/status
curl -X PUT 'http://192.168.4.1/api/track?voltage=4.5'
curl -X PUT http://192.168.4.1/api/track \
  -H 'Content-Type: application/json' \
  -d '{"voltage": 4.5}'
curl -X POST http://192.168.4.1/api/stop
```

An example status response:

```json
{
  "ip": "192.168.4.1",
  "supply_voltage": 12.0,
  "speed_percent": 37.5,
  "track_voltage": 4.5,
  "direction": "forward_only"
}
```

## Safety and operating limits

- Start with a low requested voltage, especially after wiring changes.
- A locomotive can draw substantially more current during startup or a stall;
  verify the MOSFET driver's continuous and peak current ratings.
- The Wi-Fi access point uses WPA2, but the REST API intentionally has no
  additional authentication. Give the Wi-Fi password only to trusted people,
  and switch the train supply off before servicing track or wiring.
- The server processes one request at a time and is for local control, not
  exposure to the public internet.
