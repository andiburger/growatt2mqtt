# growatt2mqtt --- A Python-based Growatt Modbus MQTT Bridge (Read & Write)

A Python-based bridge to communicate with Growatt Inverters via **Modbus RS485 (Serial)** or **Modbus TCP** (including **ShineWiFi-X** sticks on port 502 and RS485-to-Ethernet gateways) and publish data to MQTT.

Unlike simple monitoring scripts, this project supports **writing to holding registers**, allowing you to control battery limits, remote power dispatch (VPP), export limitation, and AC charging via Home Assistant.

## Features

* 📡 **Live Monitoring:** Reads PV power, Grid voltage, Battery status (SOC, SOH, Power), Smart Meter import/export, and calculated local load (`PacToLocalLoad`).
* 🌐 **RS485 Serial & Modbus TCP:** Connect via a local USB-RS485 cable or wirelessly to a ShineWiFi-X stick (port 502) / Modbus TCP gateway, with automatic TCP reconnection and request pacing.
* ⚡ **VPP Protocol Support:** Full support for Growatt's VPP Communication Protocol V2.01 (`30000+` / `31000+` register ranges) alongside MOD-XH, TL-XH, SPH, SPA, MIX, MAX, and TL3X maps.
* 🎛️ **Control:** Allows writing to registers to control Battery Charge/Discharge limits, VPP Remote Power Control, Export Limitation, and AC Charging.
* 🪄 **MQTT Auto-Discovery:** Seamless Plug & Play integration with Home Assistant (no manual YAML configuration required!).
* 📦 **Modern Packaging:** Easy installation via `pip`, systemd service, or `Docker` / `Docker Compose`.
* 🏠 **Home Assistant Ready:** Optimized for easy integration with HA automation and the HA Energy Dashboard.
---

## 🚀 Installation

### Option A: Python Package (Recommended for Raspberry Pi)

You can install the package directly from the source.

```bash
# 1. Clone repository
git clone https://github.com/andiburger/growatt2mqtt.git
cd growatt2mqtt

# Create a virtual environment named 'venv'
python3 -m venv venv

# Activate the environment
source venv/bin/activate

# 2. Install package
pip install .

# 3. Setup configuration
cp growatt2mqtt.cfg.example growatt.cfg
nano growatt.cfg  # <-- Edit MQTT IP and Serial/TCP connection settings here

# 4. Run
growatt-run -c growatt.cfg
```

### Option B: Docker / Docker Compose

A `Dockerfile` and `compose.yaml` are included to run the bridge in an isolated environment.

#### Using Docker Compose (Recommended for Modbus TCP / ShineWiFi-X)

1. Copy `growatt2mqtt.cfg.example` to `growatt.cfg` and configure your `[serial]` (or `type = tcp`) and `[mqtt]` settings.
2. Start the container:

```bash
docker compose up -d
```
*(If using an RS485 USB adapter instead of TCP, uncomment the `devices:` block in `compose.yaml`.)*

#### Using `docker run`

```bash
# 1. Pull Image
docker pull ghcr.io/andiburger/growatt2mqtt:latest

# 2a. Run Container (RS485 USB Serial)
docker run -d \
  --name growatt2mqtt \
  --restart unless-stopped \
  --device /dev/ttyUSB0:/dev/ttyUSB0 \
  -v $(pwd)/growatt.cfg:/config/growatt.cfg:ro \
  ghcr.io/andiburger/growatt2mqtt:latest

# 2b. Run Container (Modbus TCP / ShineWiFi-X — no USB device needed)
docker run -d \
  --name growatt2mqtt \
  --restart unless-stopped \
  -v $(pwd)/growatt.cfg:/config/growatt.cfg:ro \
  ghcr.io/andiburger/growatt2mqtt:latest
```


## ⚙️ Configuration
Configuration is handled via the `growatt.cfg` (see `growatt2mqtt.cfg.example` for all options).

### Example 1: RS485 USB Cable (`type = serial`)

```ini
[time]
# Data polling interval in seconds
interval = 10
# Settings/holding register polling interval (in cycles)
settings_interval = 600
# Time to sleep if inverter is offline (e.g., at night for PV-only systems)
offline_interval = 60
# Time to sleep after a communication error
error_interval = 60

[serial]
type = serial
port = /dev/ttyUSB0
baudrate = 9600

[mqtt]
host = 192.168.1.10
port = 1883
topic = inverter/growatt
user = mqtt_user
password = mqtt_pass
# Enable Home Assistant MQTT Auto-Discovery (true/false)
discovery = true

[inverters.main]
unit = 1
measurement = mod_hybrid
# Important for MOD TL3-XH: Use MOD-XH or TL-XH (or VPP if VPP firmware is active)
protocol_version = MOD-XH
```

### Example 2: ShineWiFi-X Stick / Modbus TCP (`type = tcp`)

If Growatt support or local firmware settings have enabled **Modbus TCP on port 502** (often exposing the **VPP** register map on ShineWiFi-X sticks):

```ini
[time]
# A 15-30s interval is recommended for WiFi sticks to avoid overloading the dongle
interval = 30
settings_interval = 600
offline_interval = 60
error_interval = 60

[serial]
type = tcp
host = 192.168.1.95
tcp_port = 502
# Framer selection:
# - 'socket': Standard Modbus TCP (use for ShineWiFi-X with official local Modbus TCP / VPP enabled)
# - 'rtu':    Modbus RTU over TCP (use for transparent RS485-to-Ethernet gateways)
framer = socket
# Delay between block reads in seconds (default: 0.5s for TCP so the WiFi stick can recover between requests)
request_delay = 0.5

[mqtt]
host = 192.168.1.10
port = 1883
topic = house/solar
error_topic = house/solar/error
discovery = true

[inverters.vpp_inverter]
unit = 1
measurement = vpp_hybrid
protocol_version = VPP
```

## 🏠 Home Assistant Integration
### Method 1: MQTT Auto-Discovery (Recommended & Easiest)

By default, the bridge uses Home Assistant's MQTT Auto-Discovery feature. Ensure discovery = true is set in your growatt.cfg.

Once the bridge connects to your MQTT broker and Home Assistant is online, your inverter will automatically appear as a new Device in Home Assistant under Settings -> Devices & Services -> MQTT.

All sensors are automatically created and grouped under the inverter device.

Device classes (Power, Energy, Voltage) and state classes are automatically assigned.

You can instantly add the energy sensors (like E_Today) to your Home Assistant Energy Dashboard.

Migrating from an older version?
If you update to this version and already have manual YAML sensors configured, you will see duplicated sensors. To prevent this, either delete your old YAML sensors or disable auto-discovery by setting discovery = false in your config.

### Method 2: Manual Configuration (Legacy / Advanced)
If you prefer to define your sensors manually or have auto-discovery disabled, you can add them to your Home Assistant configuration.yaml file manually:

```yaml
mqtt:
  number:
    # Control Battery Discharge Limit (0-100%)
    - name: "Growatt Discharge Limit"
      unique_id: growatt_bat_discharge_limit
      command_topic: "inverter/control/BatDischargePowerLimit"
      state_topic: "inverter/growatt/solar/MOD5000TL3-XH"
      value_template: "{{ value_json.fields.BatDischargePowerLimit }}"
      min: 0
      max: 100
      mode: slider
      unit_of_measurement: "%"

    # Control Battery Charge Limit (0-100%)
    - name: "Growatt Charge Limit"
      unique_id: growatt_bat_charge_limit
      command_topic: "inverter/control/BatChargePowerLimit"
      state_topic: "inverter/growatt/solar/MOD5000TL3-XH"
      value_template: "{{ value_json.fields.BatChargePowerLimit }}"
      min: 0
      max: 100
      mode: slider
      unit_of_measurement: "%"

  switch:
    # Enable/Disable AC Charging (Grid Charging)
    - name: "Growatt AC Charge"
      unique_id: growatt_ac_charge_enable
      command_topic: "inverter/control/ACChargeEnable"
      state_topic: "inverter/growatt/solar/MOD5000TL3-XH"
      value_template: "{{ value_json.fields.ACChargeEnable }}"
      payload_on: "1"
      payload_off: "0"
      state_on: 1
      state_off: 0
```

## ✍️ Controlling the Inverter (Writing Holding Registers)
You can change writable inverter settings via MQTT in two ways:

1. **JSON command on `<topic>/set`** (used automatically by Home Assistant Auto-Discovery switches and number entities):
   - Topic: `inverter/growatt/set`
   - Payload:
     ```json
     {
       "command": "BatDischargePowerLimit",
       "value": 50
     }
     ```
2. **Direct value on `<topic>/control/<COMMAND>`**:
   - Topic: `inverter/growatt/control/BatDischargePowerLimit`
   - Payload: `50`

Supported write commands depend on your `protocol_version`:
* **`MOD-XH`**: `OnOff`, `BatChargePowerLimit`, `BatDischargePowerLimit`, `ACChargeEnable`
* **`VPP`**: `ControlAuthority`, `OnOffCommand`, `RemotePowerControlEnable`, `RemotePowerControlChargingTime`, `RemoteChargeDischargePower`, `ACChargingEnable`, `ExportLimitationEnable`, `ExportLimitationPowerRate`

**Safety Guards:**
* Set `allow_writes = false` under `[mqtt]` to run strictly read-only (recommended while initially validating values against ShinePhone / the inverter display).
* Commands are strictly allowlisted and bounds-checked before Modbus FC06 writes (with automatic two's-complement encoding for negative VPP rates).
* `write_cooldown = 5` (default: 5 seconds per register) throttles rapid repeated writes to protect the inverter's EEPROM from runaway automations. Set to `0` to disable.

## 🛠 Simulated Environment (For Developers)
If you want to develop, test, or build dashboards while the sun is down (and your real inverter is offline), you can use the built-in Modbus simulator. It creates a virtual serial tunnel and feeds realistic, fluctuating data to the bridge.

### How it works:
```plaintext
[ growatt2mqtt ] <---> (/dev/pts/1) [ socat tunnel ] (/dev/pts/2) <---> [ growatt_simulator.py ]
```
1. Start the Virtual Tunnel

Run the included helper script to create a virtual serial connection. It will automatically check your OS and give you the correct paths.
```bash
python3 src/tools/start_socat.py
```
Leave this terminal open. It will output two ports (e.g., Port 1: /dev/pts/1 and Port 2: /dev/pts/2).

2. Start the Simulator

Open a second terminal and start the simulator using Port 2. You can choose the inverter profile that matches your setup.
```bash
# For String Inverters (TL-X, MIC, MIN)
python3 src/tools/growatt_simulator.py /dev/pts/2 --profile mic600

# For Hybrid Inverters (MOD TL3-XH)
python3 src/tools/growatt_simulator.py /dev/pts/2 --profile tlxh

# Add --debug to see the raw Modbus hex traffic
```
3. Connect the Bridge

Open a third terminal. Edit your growatt.cfg and change the serial port to Port 1:
```ini, TOML
[serial]
port = /dev/pts/1
baudrate = 9600
```
Then, start the bridge normally:
```bash
growatt-run -c growatt.cfg
```
You should now see simulated data (sine waves for power/voltage) arriving in your MQTT broker!

## Setup Auto-Start (Systemd)

To run the script automatically at boot, install the systemd service.

Create the service file or use the template file (growatt2mqtt.service) in the repo:
```bash
sudo nano /etc/systemd/system/growatt2mqtt.service
```

Paste the following configuration:

```Ini, TOML
[Unit]
Description=Growatt MQTT Bridge Service
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
Group=pi
WorkingDirectory=/home/pi/growatt2mqtt
# Point to the executable INSIDE the virtual environment
ExecStart=/home/pi/growatt2mqtt/venv/bin/growatt-run -c growatt.cfg
Environment=PYTHONUNBUFFERED=1
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable and Start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable growatt2mqtt.service
sudo systemctl start growatt2mqtt.service
```
Check Status:

```bash
sudo systemctl status growatt2mqtt.service
# View logs:
journalctl -u growatt2mqtt.service -f
```

## Supported Inverters (protocol_version)

Use one of the following shortcodes in your config file to load the correct register map:

| Shortcode | Description / Compatible Series | Covered Registers |
| :---------| :--------------------------- | :---------------- |
| TL3X      | Standard PV Inverters (MIC, MIN, MAC, TL-X, TL3-X) | Basic Data (0-124), Strings/PID (125-249) |
| TL-XH     | "Battery Ready" Hybrid Systems (High Voltage) | Inverter (3000-3124), Battery/BDC (3125-3249) |
|TL-XH-MIN	| MIN TL-XH Series (US/Global Single Phase Hybrid)	| Inverter (3000+), Battery 1 (3125+), Battery 2 (3250+)|
|SPH	| SPH 3000-6000 Hybrid Inverters	|Basic (0-124), Hybrid Data (1000-1124), Extended (1125+)|
|SPA	|AC-Coupled Storage Retrofit (e.g., SPA 3000TL BL)	|Hybrid (1000-1124), Extended (1125+), AC-Grid (2000+)|
|MIX	|MIX / SPH Series (Alternative Layout)	|Basic (0-124), Storage/Energy Flow (1000-1124)|
|MAX	|Commercial Inverters (MAX 1500V / MAX-X LV)	|Basic (0-124), Strings 1-16 (125-249), Strings 17-32 (875-999)|
| MOD-XH | MOD TL3-XH Series (3-Phase Battery Ready Hybrid) | Inverter (3000-3124), Battery/BDC (3125-3249) |
| VPP | Growatt VPP Protocol V2.01 (ShineWiFi-X TCP / Hybrid & Storage) | Input (31000-31299), Holding (30000-30499) |
| EASTRON | Eastron SDM630 Smart Meter (Direct RS485 Connection) | Voltage/Amps (0-50), Power/Energy (52-80, 342) |
| CHINT | Chint DTSU666 Smart Meter (Direct RS485 Connection) | Voltage/Amps (8192+), Power/Energy (8212+, 16384+) |

Note: If you are unsure, start with `TL3X` for pure PV inverters, `MOD-XH` / `TL-XH` for modern battery-ready systems over RS485, or `VPP` when connecting to a ShineWiFi-X stick with Modbus TCP port 502 enabled.

## 🔌 RS485 Wiring & Hardware Notes

> **Safety:** Always disconnect AC, PV, and battery power and wait the discharge time specified in your inverter manual (up to 20 minutes on several MIC/MIN/MOD models) before opening connectors. Always verify pinouts against the exact manual revision for your unit.

* **Never share the Smart Meter or Battery RS485 pair.** Modbus RTU allows only one master per bus — on the meter pair the inverter is the master, so connecting a second adapter causes collisions and lost meter readings.
* **Default Modbus Addresses:** Inverters default to unit ID `1`. Typical smart-meter addresses on `MOD-XH`: Growatt TPM-CT-G = `1`, Eastron = `2`, CHINT = `4`.

| Inverter Series | Monitoring Port Pins (A / B) | Do NOT Use (Reserved) |
| :-------------- | :--------------------------- | :-------------------- |
| MIC 600–3300TL-X / MIN 2500–6000TL-X | `3 (A1) / 4 (B1)` | `7 / 8` (meter) |
| MIN 7–10KTL-X2 | `1 (A1) / 2 (B1)` (4-pin) or `3 (A1) / 4 (B1)` (16-pin) | meter pins |
| MIN 2500–6000TL-XH / XH2 | SYS COM `3 (A2) / 4 (B2)` | `5 / 6` (meter), `7 / 8` (battery) |
| MOD 3–10KTL3-XH / MID TL3-XH | `3 (A1) / 4 (B1)` | `5 / 6` (meter), `7 / 8` (battery) |
| MOD 3–15KTL3-X3 | `1 (A1) / 2 (B1)` | `3 / 4` (meter) |
| SPH BL-UP / BH-UP | `485-1` RJ45 `5 (A) / 1 (B)` | Meter 2 / battery port; note LCD `RS485 Setting` defaults to `unused` (switch to `VPP` or `Shinemaster`) |
| WIT 4–15K-HU | RS485 IN/OUT RJ45 `5 (A) / 4 (B)` | BMS / METER ports |

## Troubleshooting
If you receive no data or errors:

+ **RS485 Serial:** Check your wiring (A to A, B to B on RS485) and verify the `unit` ID (default is usually `1`). If `9600 8N1` gets no reply, try `baudrate = 38400` or `parity = E` (`8E1`) in `[serial]`.
+ **ShineWiFi-X / Modbus TCP:**
  + Make sure TCP port `502` is open on the stick's IP (e.g., `nc -zv <stick-ip> 502`).
  + If requests time out or fail to decode, switch `framer` between `socket` (standard Modbus TCP, used by official Growatt VPP firmware on ShineWiFi-X) and `rtu` (Modbus RTU over TCP, used by transparent RS485-to-TCP gateways).
  + ShineWiFi-X sticks typically accept **only one active TCP connection at a time** — ensure no other integration (e.g., a separate Home Assistant Modbus integration) is polling port 502 simultaneously.
  + Keep `interval` around `15`–`30` seconds and `request_delay = 0.5` so the stick isn't overwhelmed.
+ Set `log_level = DEBUG` in `growatt.cfg` to see raw Modbus responses and parsed payloads.

## Compatibility
Currently the code is tested for the following models: 
| Model | Compatibility | Covered Registers |
| :---------| :--------------------------- | :---------------- |
| Growatt MOD 5000TL3-XH (RS485) |  &#x2611; | Input Reg / Holding Reg |
| Growatt Hybrid + ShineWiFi-X (Modbus TCP / VPP V2.01) | &#x2611; | Input Reg (31000+) / Holding Reg (30000+) |
| Growatt MIC 600TL-X | &#x2611;| Input Reg / part. Holding Reg |
