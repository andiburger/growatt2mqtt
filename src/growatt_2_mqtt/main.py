"""
Growatt2MQTT - Refactored Main Service
Reads Growatt Inverter Data via Modbus RTU and publishes to MQTT.
"""

import time
import os
import json
import logging
import math
import signal
import stat
import sys
import argparse
import threading
from configparser import RawConfigParser
from typing import List, Dict, Any, Optional, Tuple

import paho.mqtt.client as mqtt
from pymodbus.client import ModbusSerialClient

# Import our new Inverter class
from .growatt import Growatt

# Import Discovery Manager for Home Assistant Auto-Discovery
from .discovery import HADiscoveryManager

# --- Constants ---
DEFAULT_CONFIG_PATH = "growatt2mqtt.cfg"
CONNECTIVITY_REFRESH_INTERVAL = 300.0  # Re-publish retained connectivity every 5 min


class GrowattService:
    """
    Main Service class to control Growatt communication.
    """

    def __init__(self, config_path: str):
        self.config_path = config_path
        self.settings = None
        # Internals
        self.client_modbus = None
        self.client_mqtt = None
        self.request_delay = 0.0
        self.write_cooldown = 5.0
        self.allow_writes = True
        self.stop_event = threading.Event()
        self.inverters: List[Dict[str, Any]] = []
        # threading lock for Modbus access
        self.modbus_lock = threading.Lock()
        # Logger Setup
        logging.basicConfig(
            level=logging.INFO,
            format="[%(asctime)s] {%(filename)s:%(lineno)d} %(levelname)s - %(message)s",
            handlers=[logging.StreamHandler(sys.stdout)],
        )
        self.log = logging.getLogger("GrowattService")
        # Load Configuration immediately
        self._load_config()

    def _load_config(self):
        """Reads the configuration file."""
        if not os.path.exists(self.config_path):
            self.log.fatal(f"Config file not found: {self.config_path}")
            sys.exit(1)
        self.settings = RawConfigParser()
        self.settings.read(self.config_path)
        # Set Log Level
        log_level_str = self.settings.get(
            "general", "log_level", fallback="INFO"
        ).upper()
        self.settings_interval = 600  # Default
        if self.settings.has_section("time") and self.settings.has_option(
            "time", "settings_interval"
        ):
            self.settings_interval = self.settings.getint("time", "settings_interval")
        self.allow_writes = self.settings.getboolean(
            "mqtt", "allow_writes", fallback=True
        )
        self.write_cooldown = max(
            0.0, self.settings.getfloat("mqtt", "write_cooldown", fallback=5.0)
        )
        self.log.setLevel(logging.getLevelName(log_level_str))
        self.log.info(f"Configuration loaded from {self.config_path}")
        if self.settings.get("mqtt", "password", fallback=None):
            try:
                mode = os.stat(self.config_path).st_mode
                if bool(mode & stat.S_IROTH):
                    self.log.warning(
                        f"Config file '{self.config_path}' contains an MQTT password and is world-readable. "
                        "Consider running 'chmod 600' on it."
                    )
            except OSError:
                pass

    def _setup_modbus(self):
        """Initializes the Modbus connection (RS485 Serial or Modbus TCP)."""
        modbus_type = self.settings.get("serial", "type", fallback="serial").lower()
        default_delay = 0.5 if modbus_type == "tcp" else 0.0
        self.request_delay = self.settings.getfloat(
            "serial", "request_delay", fallback=default_delay
        )

        if modbus_type == "tcp":
            from pymodbus.client import ModbusTcpClient

            try:
                from pymodbus import FramerType

                rtu_framer = FramerType.RTU
                socket_framer = FramerType.SOCKET
            except ImportError:
                from pymodbus.transaction import ModbusRtuFramer, ModbusSocketFramer

                rtu_framer = ModbusRtuFramer
                socket_framer = ModbusSocketFramer

            host = self.settings.get("serial", "host", fallback="192.168.1.100")
            tcp_port = self.settings.getint("serial", "tcp_port", fallback=502)
            framer = self.settings.get("serial", "framer", fallback="socket").lower()

            self.log.info(
                f"Connecting to Modbus TCP on {host}:{tcp_port} (Framer: {framer}, Request delay: {self.request_delay}s)..."
            )
            selected_framer = rtu_framer if framer == "rtu" else socket_framer
            self.client_modbus = ModbusTcpClient(
                host=host, port=tcp_port, framer=selected_framer, timeout=3
            )
        else:
            port = self.settings.get("serial", "port", fallback="/dev/ttyUSB0")
            baud = self.settings.getint("serial", "baudrate", fallback=9600)
            parity = self.settings.get("serial", "parity", fallback="N").strip().upper()
            if parity not in ("N", "E", "O"):
                self.log.warning(
                    f"Invalid serial parity '{parity}' in config; falling back to 'N' (8N1)."
                )
                parity = "N"
            stopbits = self.settings.getint("serial", "stopbits", fallback=1)
            if stopbits not in (1, 2):
                self.log.warning(
                    f"Invalid serial stopbits '{stopbits}' in config; falling back to 1."
                )
                stopbits = 1
            bytesize = self.settings.getint("serial", "bytesize", fallback=8)
            if bytesize not in (7, 8):
                self.log.warning(
                    f"Invalid serial bytesize '{bytesize}' in config; falling back to 8."
                )
                bytesize = 8
            self.log.info(
                f"Connecting to Modbus RTU on {port} ({baud} baud, {bytesize}{parity}{stopbits})..."
            )
            self.client_modbus = ModbusSerialClient(
                port=port,
                baudrate=baud,
                stopbits=stopbits,
                parity=parity,
                bytesize=bytesize,
                timeout=3,
            )

        if not self.client_modbus.connect():
            self.log.error("Failed to connect to Modbus interface!")
            # We don't exit hard here, allowing the loop to retry later
        else:
            self.log.info("Modbus connection established.")

    def _setup_mqtt(self):
        """Initializes the MQTT connection."""
        host = self.settings.get("mqtt", "host", fallback="localhost")
        port = self.settings.getint("mqtt", "port", fallback=1883)
        self.mqtt_topic = self.settings.get(
            "mqtt", "topic", fallback="inverter/growatt"
        )
        self.mqtt_error_topic = self.settings.get(
            "mqtt", "error_topic", fallback="inverter/growatt/error"
        )
        self.log.info(f"Connecting to MQTT Broker at {host}:{port}...")
        if hasattr(mqtt, "CallbackAPIVersion"):
            self.client_mqtt = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        else:
            self.client_mqtt = mqtt.Client()
        mqtt_user = self.settings.get("mqtt", "user", fallback=None)
        mqtt_pass = self.settings.get("mqtt", "password", fallback=None)
        if mqtt_user:
            self.client_mqtt.username_pw_set(mqtt_user, mqtt_pass)
        mqtt_tls = self.settings.getboolean("mqtt", "tls", fallback=False)
        if mqtt_tls:
            ca_certs = self.settings.get("mqtt", "ca_certs", fallback=None)
            if ca_certs == "":
                ca_certs = None
            self.client_mqtt.tls_set(ca_certs=ca_certs)
            if self.settings.getboolean("mqtt", "tls_insecure", fallback=False):
                self.log.warning(
                    "MQTT TLS certificate verification is DISABLED (tls_insecure=true)."
                )
                self.client_mqtt.tls_insecure_set(True)
        self.client_mqtt.on_connect = self._on_mqtt_connect
        self.client_mqtt.on_disconnect = self._on_mqtt_disconnect
        self.client_mqtt.on_message = self.on_message
        # Set Last Will and Testament (LWT) for availability
        availability_topic = f"{self.mqtt_topic}/availability"
        # If the script crashes, the broker will publish 'offline' here
        self.client_mqtt.will_set(
            availability_topic, payload="offline", qos=0, retain=True
        )
        self.discovery = HADiscoveryManager(self.client_mqtt, self.mqtt_topic)
        try:
            self.client_mqtt.connect(host, port, 60)
            self.client_mqtt.loop_start()
        except Exception as e:
            self.log.fatal(f"Failed to connect to MQTT Broker: {e}")
            sys.exit(1)

    def _on_mqtt_connect(self, client, userdata, flags, reason_code, properties=None):
        is_ok = (
            (not reason_code.is_failure)
            if hasattr(reason_code, "is_failure")
            else (reason_code == 0)
        )
        if is_ok:
            self.log.info("MQTT connected successfully.")
            # --- Subscribe to Home Assistant status ---
            self.client_mqtt.subscribe("homeassistant/status")
            # --- Subscribe/re-subscribe to control topics on every connect ---
            if self.allow_writes:
                topic_control = f"{self.mqtt_topic}/control/#"
                topic_set = f"{self.mqtt_topic}/set"
                self.client_mqtt.subscribe([(topic_control, 0), (topic_set, 0)])
                self.log.info(
                    f"Subscribed to control topics: {topic_control}, {topic_set}"
                )
            else:
                self.log.info("MQTT write commands disabled (allow_writes=false).")
            # --- Publish 'online' status to availability topic ---
            availability_topic = f"{self.mqtt_topic}/availability"
            self.client_mqtt.publish(
                availability_topic, payload="online", qos=1, retain=True
            )
            # Re-publish per-inverter connectivity state after reconnect
            for item in self.inverters:
                item["connectivity_state"] = None
                item["last_connectivity_pub"] = 0.0
        else:
            self.log.error(f"MQTT connection failed with code {reason_code}")

    def _on_mqtt_disconnect(self, client, userdata, *args):
        # paho-mqtt 1.x: (rc,) | paho-mqtt 2.x VERSION2: (disconnect_flags, reason_code, properties)
        reason = args[1] if len(args) >= 2 else (args[0] if args else 0)
        self.log.warning(f"MQTT disconnected (rc={reason})")

    def _resolve_inverter(self, target_inverter: Optional[str]):
        """Resolves a target inverter object for an incoming MQTT command."""
        if not self.inverters:
            return None
        if target_inverter is not None:
            if not isinstance(target_inverter, str):
                self.log.error(f"Invalid inverter name in command: {target_inverter!r}")
                return None
            target_norm = target_inverter.strip().lower()
            for item in self.inverters:
                name = item["obj"].name
                if (
                    name.lower() == target_norm
                    or name.replace(" ", "_").lower() == target_norm
                ):
                    return item["obj"]
            self.log.error(f"Unknown target inverter in command: {target_inverter}")
            return None
        if len(self.inverters) == 1:
            return self.inverters[0]["obj"]
        self.log.error(
            "Refusing ambiguous write command in multi-inverter setup without specifying inverter."
        )
        return None

    def _get_inverter_topics(self, inv_name: str) -> Tuple[str, str]:
        """Returns (data_topic, settings_topic), preserving single-inverter topics."""
        if len(self.inverters) > 1:
            safe_name = inv_name.replace(" ", "_").lower()
            return (
                f"{self.mqtt_topic}/{safe_name}",
                f"{self.mqtt_topic}/{safe_name}/settings",
            )
        return self.mqtt_topic, f"{self.mqtt_topic}/settings"

    def on_message(self, client, userdata, msg):
        """
        Callback for incoming MQTT messages to control the inverter.
        Expected topic format:
          - <base_topic>/set  (JSON: {"command": "...", "value": 50, "inverter": "..."})
          - <base_topic>/control/<COMMAND>
          - <base_topic>/control/<INVERTER>/<COMMAND>
        :param client: MQTT client
        :param userdata: User data
        :param msg: MQTT message
        """
        try:
            if len(msg.payload) > 4096:
                self.log.error(
                    f"Ignoring oversized MQTT payload on {msg.topic} ({len(msg.payload)} bytes)"
                )
                return

            try:
                payload_str = msg.payload.decode("utf-8").strip()
            except UnicodeDecodeError:
                self.log.error(f"Ignoring non-UTF-8 MQTT payload on {msg.topic}")
                return

            if msg.topic == "homeassistant/status":
                status = payload_str.lower()
                self.discovery.set_ha_status(status)
                if status == "online":
                    for item in self.inverters:
                        item["cycles_since_settings"] = self.settings_interval
                        item["connectivity_state"] = None
                        item["last_connectivity_pub"] = 0.0
                    try:
                        self.client_mqtt.publish(
                            f"{self.mqtt_topic}/availability",
                            payload="online",
                            qos=1,
                            retain=True,
                        )
                    except Exception as e:
                        self.log.error(
                            f"Failed to republish availability on HA online: {e}"
                        )
                return

            if not self.allow_writes:
                self.log.warning(
                    f"Ignoring write command on {msg.topic} (allow_writes=false)"
                )
                return

            control_prefix = f"{self.mqtt_topic}/control/"
            if msg.topic == f"{self.mqtt_topic}/set":
                data = json.loads(payload_str)
                if not isinstance(data, dict):
                    self.log.error(f"Invalid JSON command payload (expected object): {payload_str}")
                    return
                command = data.get("command")
                raw_val = data.get("value")
                target_inverter = data.get("inverter")
            elif msg.topic.startswith(control_prefix):
                subpath = msg.topic[len(control_prefix) :]
                parts = [p for p in subpath.split("/") if p]
                if len(parts) == 1:
                    target_inverter = None
                    command = parts[0]
                elif len(parts) == 2:
                    target_inverter, command = parts[0], parts[1]
                else:
                    self.log.error(f"Invalid control topic format: {msg.topic}")
                    return
                raw_val = payload_str
            else:
                self.log.debug(f"Ignoring unexpected MQTT topic: {msg.topic}")
                return

            if not isinstance(command, str) or not command.strip():
                self.log.error(f"Invalid command name in payload: {command!r}")
                return
            command = command.strip()

            if raw_val is None or isinstance(raw_val, bool):
                self.log.error(f"Illegal payload for {command}: {payload_str}")
                return

            try:
                float_val = float(raw_val)
                if not math.isfinite(float_val) or not float_val.is_integer():
                    raise ValueError("Value must be a finite integer")
                value = int(float_val)
            except (TypeError, ValueError):
                self.log.error(f"Illegal payload for {command}: {payload_str}")
                return

            self.log.info(f"MQTT received: {command} -> {value}")

            # 2. Send command to target inverter
            inv_obj = self._resolve_inverter(target_inverter)
            if inv_obj is not None:
                success = inv_obj.write_command(command, value, self.modbus_lock)
                if success:
                    # Force immediate holding-register readback on next poll cycle
                    for item in self.inverters:
                        if item["obj"] is inv_obj:
                            item["cycles_since_settings"] = self.settings_interval
                            break
                else:
                    self.log.warning(f"CMD {command} could not be executed.")

        except Exception as e:
            self.log.error(f"Critical error in on_message: {e}")

    def _init_inverters(self):
        """Creates instances of the Growatt class based on config."""
        self.inverters = []
        for section in self.settings.sections():
            if not section.startswith("inverters."):
                continue

            name = section.split(".", 1)[1]  # e.g. "main" from "inverters.main"
            unit = self.settings.getint(section, "unit")
            model = self.settings.get(section, "protocol_version")  # e.g. "TL-XH"
            measurement = self.settings.get(section, "measurement")

            self.log.info(
                f"Initializing Inverter '{name}' (Unit: {unit}, Model: {model})"
            )

            # Using the new signature from growatt.py
            inverter_obj = Growatt(
                self.client_modbus,
                name,
                unit,
                model,
                request_delay=self.request_delay,
                write_cooldown=self.write_cooldown,
            )

            self.inverters.append(
                {
                    "obj": inverter_obj,
                    "measurement": measurement,
                    "error_until": 0.0,
                    "cycles_since_settings": 999,  # Force immediate read on start
                    "was_sleeping": False,
                    "connectivity_state": None,
                    "last_connectivity_pub": 0.0,
                }
            )

    def _publish_connectivity(self, item: Dict[str, Any], is_online: bool):
        """Publishes retained per-inverter Modbus connectivity state (ON/OFF) on change or periodic refresh."""
        inv: Growatt = item["obj"]
        safe_name = inv.name.replace(" ", "_").lower()
        state = "ON" if is_online else "OFF"
        now = time.monotonic()
        state_changed = item["connectivity_state"] != state
        refresh_due = (
            now - item.get("last_connectivity_pub", 0.0)
        ) >= CONNECTIVITY_REFRESH_INTERVAL
        if state_changed or refresh_due:
            topic = f"{self.mqtt_topic}/{safe_name}/connectivity"
            try:
                info = self.client_mqtt.publish(
                    topic, payload=state, qos=1, retain=True
                )
                rc = getattr(info, "rc", 0)
                if rc != 0:
                    self.log.warning(
                        f"Failed to publish connectivity for {inv.name} (rc={rc}); will retry."
                    )
                    return
                item["connectivity_state"] = state
                item["last_connectivity_pub"] = now
                if state_changed:
                    self.log.info(f"Published connectivity for {inv.name}: {state}")
                else:
                    self.log.debug(f"Refreshed connectivity for {inv.name}: {state}")
            except Exception as e:
                self.log.error(
                    f"Failed to publish connectivity for {inv.name}: {e}"
                )

    def run(self):
        """Main loop of the service."""
        self._setup_modbus()
        self._setup_mqtt()
        self._init_inverters()

        interval = self.settings.getint("time", "interval", fallback=10)
        offline_interval = self.settings.getint("time", "offline_interval", fallback=60)
        error_interval = self.settings.getint("time", "error_interval", fallback=60)
        discovery = self.settings.getboolean("mqtt", "discovery", fallback=True)

        self.log.info("Starting main loop...")
        while not self.stop_event.is_set():
            any_inverter_online = False
            start_time = time.time()
            with self.modbus_lock:
                for item in self.inverters:
                    inv: Growatt = item["obj"]
                    data_topic, settings_topic = self._get_inverter_topics(inv.name)

                    # Check monotonic error backoff
                    if time.monotonic() < item["error_until"]:
                        continue

                    try:
                        # 1. Read Live Data
                        data = inv.update()
                        item["cycles_since_settings"] += 1

                        if not data:
                            # Inverter offline/sleeping or temporary communication error
                            if inv.is_sleeping:
                                if discovery:
                                    self.discovery.publish_connectivity_discovery(
                                        inv.name, inv.model
                                    )
                                self._publish_connectivity(item, False)
                                if not item["was_sleeping"]:
                                    item["was_sleeping"] = True
                                    sleep_data = inv.get_sleeping_data()
                                    if sleep_data:
                                        sleep_payload = {
                                            "time": int(time.time()),
                                            "measurement": item["measurement"],
                                            "fields": sleep_data,
                                        }
                                        self._publish(data_topic, sleep_payload)
                                        self.log.info(
                                            f"{inv.name}: Entered night/sleep mode; zeroed live values."
                                        )
                            continue

                        any_inverter_online = True
                        item["was_sleeping"] = False
                        # Trigger Discovery for Connectivity & Live Data
                        if discovery:
                            self.discovery.publish_connectivity_discovery(
                                inv.name, inv.model
                            )
                            self.discovery.publish_discovery(
                                inv.name,
                                inv.model,
                                data.keys(),
                                is_settings=False,
                                state_topic=data_topic,
                            )
                        self._publish_connectivity(item, True)

                        # 2. Read Settings / Holding Registers (Interval based)
                        if (
                            item["cycles_since_settings"] >= self.settings_interval
                        ):  # every 2h
                            settings = (
                                inv.read_settings()
                            )  # The new method from growatt.py
                            if settings:
                                # Publish discovery before /settings so stale entities are cleared first
                                if discovery:
                                    self.discovery.publish_discovery(
                                        inv.name,
                                        inv.model,
                                        settings.keys(),
                                        is_settings=True,
                                        writable_keys=(
                                            inv.get_writable_commands()
                                            if self.allow_writes
                                            else set()
                                        ),
                                        state_topic=settings_topic,
                                    )
                                    self.log.debug(
                                        f"Published discovery for {inv.name}"
                                    )
                                self._publish(settings_topic, settings, retain=True)
                                self.log.debug(f"Published settings for {inv.name}")
                            item["cycles_since_settings"] = 0

                        # 3. Prepare and Send Data
                        payload = {
                            "time": int(time.time()),
                            "measurement": item["measurement"],
                            "fields": data,
                        }

                        self.log.info(
                            f"Data received from {inv.name}: {len(data)} registers"
                        )
                        self.log.debug(f"Payload: {data}")

                        self._publish(data_topic, payload)

                    except Exception as e:
                        self.log.error(f"Error processing inverter {inv.name}: {e}")
                        # Send Error Payload
                        error_payload = {"name": inv.name, "error": str(e)}
                        self._publish(self.mqtt_error_topic, error_payload)
                        item["error_until"] = time.monotonic() + error_interval

            # Sleep Logic
            sleep_time = interval if any_inverter_online else offline_interval

            # Calculate actual sleep time (subtracting processing time)
            elapsed = time.time() - start_time
            actual_sleep = max(0.1, sleep_time - elapsed)

            self.stop_event.wait(actual_sleep)

    def shutdown(self):
        """Gracefully stops MQTT and Modbus connections and marks availability offline."""
        self.stop_event.set()
        if self.client_mqtt:
            try:
                availability_topic = f"{self.mqtt_topic}/availability"
                self.client_mqtt.publish(
                    availability_topic, payload="offline", qos=0, retain=True
                )
            except Exception as e:
                self.log.error(f"Failed to publish offline availability: {e}")
            try:
                self.client_mqtt.loop_stop()
            except Exception:
                pass
            try:
                self.client_mqtt.disconnect()
            except Exception:
                pass
        if self.client_modbus:
            try:
                self.client_modbus.close()
            except Exception:
                pass

    def _publish(self, topic: str, payload: dict, retain: bool = False):
        """Helper method to safely publish JSON."""
        try:
            json_str = json.dumps(payload, default=str)
            self.client_mqtt.publish(topic, json_str, qos=0, retain=retain)
        except Exception as e:
            self.log.error(f"Failed to publish MQTT message: {e}")


def main():
    parser = argparse.ArgumentParser(description="Growatt2MQTT Service")
    parser.add_argument(
        "-c", "--config", default=DEFAULT_CONFIG_PATH, help="Path to config file"
    )
    args = parser.parse_args()

    print(r"""
   ____                        _   _   ____  __  __  ___ _____ _____ 
  / ___|_ __ _____      ____ _| |_| |_|___ \|  \/  |/ _ \_   _|_   _|
 | |  _| '__/ _ \ \ /\ / / _` | __| __| __) | |\/| | | | || |   | |  
 | |_| | | | (_) \ V  V / (_| | |_| |_ / __/| |  | | |_| || |   | |  
  \____|_|  \___/ \_/\_/ \__,_|\__|\__|_____|_|  |_|\__\_\|_|   |_|  
    """)

    service = GrowattService(config_path=args.config)

    def _handle_signal(signum, frame):
        service.log.info(f"Received signal {signum}, shutting down...")
        service.stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        service.run()
    except KeyboardInterrupt:
        print("\nStopping service (KeyboardInterrupt)...")
    finally:
        service.shutdown()


if __name__ == "__main__":
    main()
