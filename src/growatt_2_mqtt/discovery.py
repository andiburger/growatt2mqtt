#!/usr/bin/env python3
import json
import logging
import threading

log = logging.getLogger(__name__)


class HADiscoveryManager:
    """
    Handles Home Assistant MQTT Auto-Discovery.
    Guesses sensor types based on their register names to make it plug & play.
    """
    def __init__(self, mqtt_client, base_topic):
        """
        Docstring for __init__
        
        :param self: Description
        :param mqtt_client: Description
        :param base_topic: Description
        """
        self.mqtt = mqtt_client
        self.base_topic = base_topic
        self.ha_status = "online"  # Assume HA is online at start (it will correct us if not)
        # Keeps track of published components to avoid spamming the broker
        self.published_components = set()
        self._lock = threading.Lock()

    def set_ha_status(self, status):
        """Called when Home Assistant sends its online/offline status.
        :param status: 'online' or 'offline'"""
        status = status.lower()
        with self._lock:
            if status != self.ha_status:
                log.info(f"Home Assistant status changed to: {status}")
                self.ha_status = status
                if status == "online":
                    # HA restarted, we need to republish all discovery messages
                    self.published_components.clear()

    def _guess_sensor_properties(self, key):
        """
        Infers the unit, device class, and state class from the sensor's name.
        :param key: The name of the sensor (e.g. 'Pac', 'Vpv1', 'FaultCode')
        :return: tuple (unit_of_measurement, device_class, state_class)
        """
        key_upper = key.upper()
        
        # 1. Text/Status/Metadata Sensors (No unit, no measurement class)
        if any(
            x in key_upper
            for x in [
                "STATUS",
                "MODE",
                "FAULT",
                "CODE",
                "TEXT",
                "DERATING",
                "WARNING",
                "PRIORITY",
                "UNMATCH",
                "PROTECT",
            ]
        ):
            return None, None, None

        # Non-electrical counters / ratios / flags that would match V/I/P prefixes
        if key_upper in ("IPF", "ISO") or any(
            x in key_upper for x in ["CYCLE", "COUNT", "PACK", "TYPE"]
        ):
            return None, None, "measurement"

        # EPS (off-grid/backup) sensors start with 'E' but are not energy counters
        if key_upper.startswith("EPS_"):
            if "FAC" in key_upper or "FREQ" in key_upper:
                return "Hz", "frequency", "measurement"
            if "VAC" in key_upper or "VOLT" in key_upper:
                return "V", "voltage", "measurement"
            if "IAC" in key_upper or "CURR" in key_upper:
                return "A", "current", "measurement"
            if "PAC" in key_upper or "POWER" in key_upper:
                return "W", "power", "measurement"
            if "PERCENT" in key_upper:
                return "%", None, "measurement"
            return None, None, "measurement"

        # PID voltage/current diagnostics start with 'P' but are not power
        if key_upper.startswith("PID_V"):
            return "V", "voltage", "measurement"
        if key_upper.startswith("PID_I"):
            return "A", "current", "measurement"
            
        # 2. Numeric Sensors
        if "TEMP" in key_upper or "TINV" in key_upper:
            return "°C", "temperature", "measurement"
        if "TIME" in key_upper:
            return "s", "duration", "total_increasing"
        # Check explicit energy keywords before V/I/F prefix rules so ImportActiveEnergy -> kWh
        if (
            "ENERGY" in key_upper
            or "TODAY" in key_upper
            or "DAILY" in key_upper
            or "CUMULATIVE" in key_upper
            or key_upper in ("TOTALPOWERTOUSER", "TOTALPOWERTOGRID")
        ):
            return "kWh", "energy", "total_increasing"
        if (key_upper.startswith("V") or "VOLT" in key_upper) and "VERSION" not in key_upper:
            return "V", "voltage", "measurement"
        if key_upper.startswith("I") or "CURRENT" in key_upper:
            return "A", "current", "measurement"
        if key_upper.startswith("F") or "FREQ" in key_upper:
            return "Hz", "frequency", "measurement"
        if "SOC" in key_upper or "SOH" in key_upper:
            return "%", "battery", "measurement"
        if key_upper.startswith("E"):
            return "kWh", "energy", "total_increasing"
        if "REACTIVEPOWER" in key_upper:
            return "var", "reactive_power", "measurement"
        if "APPARENTPOWER" in key_upper:
            return "VA", "apparent_power", "measurement"
        if key_upper.startswith("P") or "POWER" in key_upper:
            return "W", "power", "measurement"
        if "TOTAL" in key_upper:
            return "kWh", "energy", "total_increasing"
            
        # Generic fallback for unknown numbers
        return None, None, "measurement"

    def publish_connectivity_discovery(self, inverter_name, model):
        """
        Publishes a Home Assistant binary_sensor discovery config tracking whether
        the inverter itself is responding on Modbus (Online/Offline).
        """
        cache_key = f"{inverter_name}_connectivity"
        with self._lock:
            if self.ha_status != "online" or cache_key in self.published_components:
                return

        safe_name = inverter_name.replace(" ", "_").lower()
        device_info = {
            "identifiers": [f"growatt_{safe_name}"],
            "name": f"Growatt {inverter_name}",
            "manufacturer": "Growatt",
            "model": model,
        }
        payload = {
            "name": f"{inverter_name} Connectivity",
            "unique_id": f"growatt_{safe_name}_connectivity",
            "state_topic": f"{self.base_topic}/{safe_name}/connectivity",
            "payload_on": "ON",
            "payload_off": "OFF",
            "device_class": "connectivity",
            "entity_category": "diagnostic",
            "availability_topic": f"{self.base_topic}/availability",
            "device": device_info,
        }
        config_topic = f"homeassistant/binary_sensor/{safe_name}/connectivity/config"
        self.mqtt.publish(config_topic, json.dumps(payload), retain=True)
        with self._lock:
            self.published_components.add(cache_key)
        log.info(f"Published HA connectivity discovery for '{inverter_name}'.")

    def _guess_setting_properties(self, key):
        """
        Infers unit and device class for read-only holding register (diagnostic) sensors.
        Omits state_class so ASCII/string and enum registers never trigger HA numeric errors.
        :param key: Holding register name (e.g. 'SerialNumber', 'ExportLimitFailSafe')
        :return: tuple (unit_of_measurement, device_class)
        """
        key_upper = key.upper()

        if any(
            x in key_upper
            for x in [
                "SERIAL",
                "MODEL",
                "VERSION",
                "STANDARD",
                "ADDRESS",
                "TYPE",
                "PRIORITY",
                "MODE",
                "YEAR",
                "MONTH",
                "DAY",
                "HOUR",
                "MINUTE",
                "SECOND",
                "ENABLE",
                "ONOFF",
                "AUTHORITY",
                "CONTROL",
                "PROTECTION",
                "FACTOR",
                "SLOPE",
            ]
        ) or key_upper.endswith(("STARTH", "STARTM", "ENDH", "ENDM")):
            return None, None

        if ("RATE" in key_upper and "RATED" not in key_upper) or any(
            x in key_upper
            for x in ["LIMIT", "SOC", "FAILSAFE", "DERATING", "FIXQ"]
        ):
            return "%", None
        if "VOLT" in key_upper or key_upper.startswith("VPV"):
            return "V", "voltage"
        if "FREQ" in key_upper:
            return "Hz", "frequency"
        if "CURRENT" in key_upper:
            return "A", "current"
        if "REACTIVEPOWER" in key_upper:
            return "var", None
        if "APPARENTPOWER" in key_upper:
            return "VA", None
        if "POWER" in key_upper:
            return "W", "power"

        return None, None

    def publish_discovery(
        self,
        inverter_name,
        model,
        sensor_keys,
        is_settings=False,
        writable_keys=None,
        state_topic=None,
    ):
        """
        Publishes HA Auto-Discovery config.
        Differentiates between live sensors (read-only), writable holding registers
        (switches or number inputs), and read-only holding registers (diagnostic sensors).
        :param inverter_name: Name of the inverter
        :param model: Model of the inverter
        :param sensor_keys: List of sensor keys to publish
        :param is_settings: True for holding registers (/settings), False for live input registers
        :param writable_keys: Optional collection of holding register names that support MQTT writes
        :param state_topic: Optional override for state_topic (used in multi-inverter setups)
        """
        # Prevent spamming the MQTT broker if already published or HA is offline
        cache_key = f"{inverter_name}_{'settings' if is_settings else 'live'}"
        with self._lock:
            if self.ha_status != "online" or cache_key in self.published_components:
                return

        log.info(
            f"Publishing HA Auto-Discovery for '{inverter_name}' ({'Settings' if is_settings else 'Live Data'})..."
        )
        safe_name = inverter_name.replace(" ", "_").lower()

        # Device information to group all sensors under one device in HA
        device_info = {
            "identifiers": [f"growatt_{safe_name}"],
            "name": f"Growatt {inverter_name}",
            "manufacturer": "Growatt",
            "model": model,
        }

        writable_set = set(writable_keys) if writable_keys is not None else set()
        count = 0
        for key in sensor_keys:
            payload = {}
            component = "sensor"
            object_id = key.lower()

            # ==========================================
            # CASE 1: HOLDING REGISTERS (SETTINGS)
            # ==========================================
            if is_settings:
                effective_state_topic = state_topic or f"{self.base_topic}/settings"
                is_writable = key in writable_set

                # A: Writable switch (e.g., "ACChargeEnable", "OnOff", "ControlAuthority")
                if is_writable and any(
                    x in key.upper() for x in ["ENABLE", "ONOFF", "AUTHORITY"]
                ):
                    component = "switch"
                    # Remove any stale 'number' entity from older versions
                    self.mqtt.publish(
                        f"homeassistant/number/{safe_name}/{object_id}/config",
                        "",
                        retain=True,
                    )

                    # HA expects ON/OFF states for switches, but Modbus uses 1/0
                    val_template = f"{{% if value_json.{key} == 1 %}}ON{{% else %}}OFF{{% endif %}}"

                    payload = {
                        "name": f"{inverter_name} {key}",
                        "unique_id": f"growatt_{safe_name}_{object_id}",
                        "state_topic": effective_state_topic,
                        "value_template": val_template,
                        "command_topic": f"{self.base_topic}/set",
                        "command_template": f'{{"inverter": "{inverter_name}", "command": "{key}", "value": {{% if value == "ON" %}}1{{% else %}}0{{% endif %}} }}',
                        "device": device_info,
                    }

                # B: Writable number control (e.g., battery power limits, export rates)
                elif is_writable:
                    component = "number"
                    val_template = f"{{{{ value_json.{key} }}}}"

                    payload = {
                        "name": f"{inverter_name} {key}",
                        "unique_id": f"growatt_{safe_name}_{object_id}",
                        "state_topic": effective_state_topic,
                        "value_template": val_template,
                        "command_topic": f"{self.base_topic}/set",
                        "command_template": f'{{"inverter": "{inverter_name}", "command": "{key}", "value": {{{{ value }}}} }}',
                        "device": device_info,
                    }

                    # Explicit ranges for writable registers so HA never defaults to an invalid 0-100 range
                    if key in (
                        "RemoteChargeDischargePower",
                        "ExportLimitationPowerRate",
                    ):
                        payload["min"] = -100
                        payload["max"] = 100
                        payload["unit_of_measurement"] = "%"
                    elif key == "RemotePowerControlChargingTime":
                        payload["min"] = 0
                        payload["max"] = 1440
                        payload["unit_of_measurement"] = "min"
                        payload["mode"] = "box"
                    elif any(x in key for x in ("Rate", "Limit", "SOC")):
                        payload["min"] = 0
                        payload["max"] = 100
                        payload["unit_of_measurement"] = "%"
                    elif "Hour" in key or key.endswith(("StartH", "EndH")):
                        payload["min"] = 0
                        payload["max"] = 23
                    elif "Minute" in key or key.endswith(("Min", "StartM", "EndM")):
                        payload["min"] = 0
                        payload["max"] = 59
                    else:
                        payload["min"] = 0
                        payload["max"] = 65535
                        payload["mode"] = "box"

                # C: Read-only holding register (e.g., SerialNumber, GridStandard, ExportLimitFailSafe)
                else:
                    component = "sensor"
                    object_id = f"setting_{key.lower()}"

                    # Clean up stale interactive 'number' / 'switch' discovery configs from older versions
                    self.mqtt.publish(
                        f"homeassistant/number/{safe_name}/{key.lower()}/config",
                        "",
                        retain=True,
                    )
                    if any(x in key.upper() for x in ["ENABLE", "ONOFF"]):
                        self.mqtt.publish(
                            f"homeassistant/switch/{safe_name}/{key.lower()}/config",
                            "",
                            retain=True,
                        )

                    unit, dev_class = self._guess_setting_properties(key)
                    payload = {
                        "name": f"{inverter_name} {key}",
                        "unique_id": f"growatt_{safe_name}_{object_id}",
                        "state_topic": effective_state_topic,
                        "value_template": f"{{{{ value_json.{key} }}}}",
                        "entity_category": "diagnostic",
                        "device": device_info,
                    }
                    if unit:
                        payload["unit_of_measurement"] = unit
                    if dev_class:
                        payload["device_class"] = dev_class

            # ==========================================
            # CASE 2: INPUT REGISTERS (READ-ONLY LIVE DATA)
            # ==========================================
            else:
                component = "sensor"
                effective_state_topic = state_topic or self.base_topic
                val_template = f"{{{{ value_json.fields.{key} }}}}"

                # Guess units and HA classes based on the sensor name
                unit, dev_class, state_class = self._guess_sensor_properties(key)

                payload = {
                    "name": f"{inverter_name} {key}",
                    "unique_id": f"growatt_{safe_name}_{object_id}",
                    "state_topic": effective_state_topic,
                    "value_template": val_template,
                    "device": device_info,
                }

                # Only append attributes if they were successfully guessed
                if unit:
                    payload["unit_of_measurement"] = unit
                if dev_class:
                    payload["device_class"] = dev_class
                if state_class:
                    payload["state_class"] = state_class

            # ==========================================
            # PUBLISH TO HOME ASSISTANT
            # ==========================================
            # --- Tell Home Assistant to monitor our LWT topic ---
            payload["availability_topic"] = f"{self.base_topic}/availability"
            config_topic = f"homeassistant/{component}/{safe_name}/{object_id}/config"
            self.mqtt.publish(config_topic, json.dumps(payload), retain=True)
            count += 1

        with self._lock:
            self.published_components.add(cache_key)
        log.info(
            f"Successfully published {count} discovery entities for '{inverter_name}'."
        )