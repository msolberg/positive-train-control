# Positive train control

Bidirectional web control for a conventional DC model train, running on a Raspberry Pi with Raspberry Pi OS and a DRV8871 brushed-DC H-bridge motor driver. The Pi uses its normal Wi-Fi or Ethernet connection and serves a small REST API and browser controller.

This is not DCC control, and it does not measure actual rail voltage or current.

## What it does

At startup the application holds both DRV8871 inputs low, leaving the track unpowered (coast). It then listens on the Pi's network address. Positive requested voltage drives forward; negative requested voltage drives reverse. A direction reversal first coasts with both inputs low for 0.25 seconds by default, then applies the requested direction.

The output is also switched off on normal service shutdown (`SIGTERM`) and `Ctrl-C`. The Pi must be connected to the network that will control the train. Configure a Raspberry Pi OS access point separately if the Pi needs to create its own Wi-Fi network.

## Hardware and wiring

These instructions are for a DRV8871 module that exposes `VM`, `GND`, `OUT1`, `OUT2`, `IN1`, and `IN2`. Check the labels and documentation of the specific breakout before applying power; similarly named modules can use different labels or add a sleep/enable pin.

```text
Raspberry Pi physical pin 12 (BCM GPIO 18) -> DRV8871 IN1
Raspberry Pi physical pin 35 (BCM GPIO 19) -> DRV8871 IN2
Raspberry Pi GND                            -> DRV8871 GND

Train DC supply +                           -> DRV8871 VM
Train DC supply -                           -> DRV8871 GND
Track rail A                                -> DRV8871 OUT1
Track rail B                                -> DRV8871 OUT2
```

`OUT1` and `OUT2` are the only connections to the track: do not connect either rail directly to the train supply. The Pi and the driver must share ground, but the Pi must not power the train. GPIO signals are 3.3 V only. Do not use Raspberry Pi physical pin 1; it is a 3.3 V supply pin, not GPIO.

For a DRV8871, `IN1=1, IN2=0` drives `OUT1 → OUT2` and `IN1=0, IN2=1` reverses it. Both low is coast; both high is brake. The driver accepts PWM on its inputs. [TI's DRV8871 datasheet](https://www.ti.com/lit/ds/symlink/drv8871.pdf) specifies these states and driver limits.

If the configured **forward** direction moves the locomotive backward, either swap the two track wires at `OUT1`/`OUT2`, or swap `FORWARD_INPUT_GPIO` and `REVERSE_INPUT_GPIO` in `settings.py`.

## Install and configure

On a Raspberry Pi running Raspberry Pi OS, clone or copy this project, then install its Python dependencies:

```sh
sudo apt update
sudo apt install python3-gpiozero python3-lgpio
cd positive-train-control
cp settings.py.example settings.py
```

Edit `settings.py` for the actual wiring and supply voltage:

```python
FORWARD_INPUT_GPIO = 18  # DRV8871 IN1; physical pin 12
REVERSE_INPUT_GPIO = 19  # DRV8871 IN2; physical pin 35
PWM_FREQUENCY_HZ = 20_000
REVERSAL_COAST_SECONDS = 0.25
BIND_ADDRESS = "0.0.0.0"
HTTP_PORT = 8080
SUPPLY_VOLTAGE = 12.0
```

`SUPPLY_VOLTAGE` should be the measured DC voltage at the DRV8871 `VM` input when the train controller is at its intended full output. It is used only to convert a requested voltage into PWM duty cycle. `REVERSAL_COAST_SECONDS` is a safety delay before polarity reversal; increase it if the locomotive needs more time to stop.

Run the controller:

```sh
python3 main.py
```

The startup line prints the LAN address selected by the Pi. To find the Pi's addresses independently, run `hostname -I`. Open `http://<pi-address>:8080/` in a browser. The slider accepts negative values for reverse and positive values for forward; **STOP** immediately sets both inputs low.

`lgpio` is required for PWM. It is explicitly selected because GPIO Zero's fallback `native` backend does not implement PWM and produces `PWM is not supported on Pin`. If that occurs, install the packages above, confirm the program uses the same `python3`, and do not set `GPIOZERO_PIN_FACTORY=native`.

Port 8080 avoids requiring root privileges. To use port 80, set `HTTP_PORT = 80` and run through a service granted permission to bind privileged ports (or use a reverse proxy). Do not run the controller as root unless specifically required by the GPIO setup.

## Run at boot

Create `/etc/systemd/system/train-control.service` (adjust `User` and `WorkingDirectory`):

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

Enable it:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now train-control
sudo systemctl status train-control
```

## REST API

All successful responses are JSON. `track_voltage` is a signed estimate based on configured supply voltage and PWM duty cycle, not a measurement.

| Request | Description |
| --- | --- |
| `GET /` or `GET /api/status` | Read controller state. (`/` shows the control page to a web browser.) |
| `PUT` or `POST /api/track?voltage=4.5` | Drive forward at estimated 4.5 V. |
| `PUT` or `POST /api/track?voltage=-4.5` | Drive reverse at estimated 4.5 V. |
| `PUT` or `POST /api/track` with `{"voltage": -4.5}` JSON | Set signed estimated track voltage using JSON. |
| `POST /api/stop` | Coast: set both DRV8871 inputs low. |

Examples (replace the address as appropriate):

```sh
curl http://raspberrypi.local:8080/api/status
curl -X PUT 'http://raspberrypi.local:8080/api/track?voltage=4.5'
curl -X PUT 'http://raspberrypi.local:8080/api/track?voltage=-4.5'
curl -X POST http://raspberrypi.local:8080/api/stop
```

The requested voltage must be in the inclusive range `-SUPPLY_VOLTAGE` through `SUPPLY_VOLTAGE`. Invalid requests return `400 Bad Request` and leave the current speed unchanged. Status reports `direction` as `forward`, `reverse`, or `stopped`.

## Safety and operating limits

- Start at low voltage after wiring changes. Confirm forward and reverse with the locomotive lifted clear of the track or with a suitable test load first.
- The DRV8871's current limit and heat dissipation depend on the breakout's `ILIM` resistor, PCB, supply voltage, and cooling. A locomotive can draw substantially more current at startup or stall; verify the module's continuous and peak ratings before use.
- Never reverse a moving train abruptly. The software inserts a short coast interval, but it cannot sense train speed or motor current. Use a longer `REVERSAL_COAST_SECONDS` or stop first when needed.
- The REST API has no authentication. Restrict it to a trusted local network; do not expose it directly to the public internet.
- Software cannot make a switching circuit fail-safe. Switch the train supply off before servicing track or wiring, and consider an independent physical emergency-stop switch.
