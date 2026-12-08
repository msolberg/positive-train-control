# Positive train control

Forward-only web control for a conventional DC model train, running on a Raspberry Pi with Raspberry Pi OS and a low-side MOSFET driver. The Pi uses its normal Wi-Fi or Ethernet connection and serves a small REST API for setting the track's PWM duty cycle as an approximate voltage.

This is not DCC control, and it does not measure the actual rail voltage.

## What it does

At startup the application sets the MOSFET output off, then listens on the Pi's network address. Visit `http://<pi-address>:8080/` for the phone-friendly controller, or use its REST API. The output is also switched off on normal service shutdown (`SIGTERM`) and `Ctrl-C`.

The Pi must be connected to the network that will control the train. If it needs to create its own Wi-Fi network, configure that separately in Raspberry Pi OS (for example with NetworkManager); this application no longer creates a Wi-Fi access point itself.

## Hardware and wiring

The default configuration uses BCM GPIO 18, which is **physical pin 12** on the 40-pin Raspberry Pi header. It connects to the Adafruit single-channel MOSFET Driver's `IN` pin, or the input of an equivalent low-side MOSFET switch.

```text
Raspberry Pi physical pin 12 (BCM GPIO 18) -> MOSFET IN
Raspberry Pi GND                            -> MOSFET GND

Train DC supply +                           -> MOSFET V+
Train DC supply -                           -> MOSFET GND
MOSFET OUT+                                 -> track rail A
MOSFET OUT-                                 -> track rail B
```

Do **not** connect the MOSFET input to Raspberry Pi physical pin 1: it is a 3.3 V supply pin, not GPIO. GPIO signals are 3.3 V only; verify that the MOSFET driver's input accepts a 3.3 V logic level. The Pi and MOSFET driver must share a ground, but the Pi must not power the train directly.

Choose which rail is `OUT+` so the locomotive moves in the desired forward direction. Reversing requires an H-bridge or separate polarity-reversing circuit.

GPIO 18 is selected because it supports hardware PWM, although the exact PWM implementation is determined by the GPIO backend installed on Raspberry Pi OS. Verify the waveform and MOSFET/driver ratings with the real hardware; especially at the default 20 kHz frequency, software PWM can be unsuitable on some Pi models or GPIO backends.

## Install and configure

On a Raspberry Pi running Raspberry Pi OS, clone or copy this project, then install its Python dependency:

```sh
sudo apt update
sudo apt install python3-gpiozero
cd positive-train-control
cp settings.py.example settings.py
```

Edit `settings.py` for the actual wiring and supply voltage:

```python
GATE_GPIO = 18          # BCM number; physical pin 12
PWM_FREQUENCY_HZ = 20_000
BIND_ADDRESS = "0.0.0.0"
HTTP_PORT = 8080
SUPPLY_VOLTAGE = 12.0
```

`SUPPLY_VOLTAGE` should be the measured DC voltage at the MOSFET's `V+` input when the train controller is at its intended full output. It is used only to convert a requested API voltage into a PWM duty cycle.

Run the controller:

```sh
python3 main.py
```

The startup line prints the LAN address selected by the Pi. To find the Pi's addresses independently, run `hostname -I`. Open `http://<pi-address>:8080/` in a browser. The browser slider applies its new value when released; **STOP** immediately sets the output to zero.

To use port 80, set `HTTP_PORT = 80` and run through a service granted the ability to bind privileged ports (or use a reverse proxy). Port 8080 is the default so manual runs do not require root. Do not run the controller as root unless that is specifically required by the GPIO setup on the Pi.

## Run at boot

Create `/etc/systemd/system/train-control.service` (adjust the `User` and `WorkingDirectory` values to match the Pi):

```ini
[Unit]
Description=Positive train control
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/positive-train-control
ExecStart=/usr/bin/python3 /home/pi/positive-train-control/main.py
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
```

Then enable it:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now train-control
sudo systemctl status train-control
```

## REST API

All successful responses are JSON. `track_voltage` is the configured supply voltage multiplied by PWM duty cycle; it is an estimate, not feedback from a sensor.

| Request | Description |
| --- | --- |
| `GET /` or `GET /api/status` | Read controller state. (`/` shows the control page to a web browser.) |
| `PUT` or `POST /api/track?voltage=4.5` | Set estimated track voltage. |
| `PUT` or `POST /api/track` with `{"voltage": 4.5}` JSON | Set estimated track voltage using a JSON body. |
| `POST /api/stop` | Set PWM to zero immediately. |

Examples (replace the address as appropriate):

```sh
curl http://raspberrypi.local:8080/api/status
curl -X PUT 'http://raspberrypi.local:8080/api/track?voltage=4.5'
curl -X PUT http://raspberrypi.local:8080/api/track \
  -H 'Content-Type: application/json' \
  -d '{"voltage": 4.5}'
curl -X POST http://raspberrypi.local:8080/api/stop
```

The requested voltage must be in the inclusive range `0` through `SUPPLY_VOLTAGE`. Invalid requests return `400 Bad Request` and leave the current speed unchanged.

## Safety and operating limits

- Start with a low requested voltage, especially after wiring changes.
- A locomotive can draw substantially more current during startup or a stall; verify the MOSFET driver's continuous and peak current ratings.
- The REST API has no authentication. Restrict it to a trusted local network; do not expose it directly to the public internet.
- The application can turn the output off during startup and orderly shutdown, but software cannot make a switching circuit fail-safe. Switch the train supply off before servicing track or wiring, and consider an independent physical emergency-stop switch.
