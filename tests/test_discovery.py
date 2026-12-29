"""Unit tests for Home Assistant MQTT Auto-Discovery manager."""

import json
import pathlib
import sys
import unittest

SRC_DIR = pathlib.Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tests.helpers import FakeMQTTClient, install_dependency_stubs

install_dependency_stubs()

from growatt_2_mqtt.discovery import HADiscoveryManager


class TestHADiscoveryManager(unittest.TestCase):
    def setUp(self):
        self.mqtt = FakeMQTTClient()
        self.dm = HADiscoveryManager(self.mqtt, "house/solar")

    def _published_map(self):
        return {topic: payload for topic, payload, _, _ in self.mqtt.published}

    def test_set_ha_status_clears_cache_on_online(self):
        self.dm.published_components.add("inv_live")
        self.dm.set_ha_status("offline")
        self.assertEqual(self.dm.ha_status, "offline")
        self.assertIn("inv_live", self.dm.published_components)

        self.dm.set_ha_status("online")
        self.assertEqual(self.dm.ha_status, "online")
        self.assertEqual(len(self.dm.published_components), 0)

    def test_guess_sensor_properties(self):
        cases = {
            "StatusText": (None, None, None),
            "FaultCode": (None, None, None),
            "DeratingMode": (None, None, None),
            "PriorityOfWork": (None, None, None),
            "StringUnmatch": (None, None, None),
            "ProtectState": (None, None, None),
            "IPF": (None, None, "measurement"),
            "ISO": (None, None, "measurement"),
            "APX1_CycleCount": (None, None, "measurement"),
            "BatteryPack1": (None, None, "measurement"),
            "EPS_Fac": ("Hz", "frequency", "measurement"),
            "EPS_Vac1": ("V", "voltage", "measurement"),
            "EPS_Iac1": ("A", "current", "measurement"),
            "EPS_Pac_Total": ("W", "power", "measurement"),
            "EPS_LoadPercent": ("%", None, "measurement"),
            "EPS_Other": (None, None, "measurement"),
            "PID_Vpv1": ("V", "voltage", "measurement"),
            "PID_Ipv1": ("A", "current", "measurement"),
            "TempInverter": ("°C", "temperature", "measurement"),
            "WorkTimeTotal": ("s", "duration", "total_increasing"),
            "Vpv1": ("V", "voltage", "measurement"),
            "Ipv1": ("A", "current", "measurement"),
            "Fac": ("Hz", "frequency", "measurement"),
            "SOC": ("%", "battery", "measurement"),
            "Eac_Today": ("kWh", "energy", "total_increasing"),
            "TotalPowerToUser": ("kWh", "energy", "total_increasing"),
            "ImportActiveEnergy": ("kWh", "energy", "total_increasing"),
            "ReactivePower": ("var", "reactive_power", "measurement"),
            "ReactivePower_L1": ("var", "reactive_power", "measurement"),
            "TotalReactivePower": ("var", "reactive_power", "measurement"),
            "ApparentPower_L1": ("VA", "apparent_power", "measurement"),
            "TotalApparentPower": ("VA", "apparent_power", "measurement"),
            "Pac": ("W", "power", "measurement"),
            "EnergyOtherTotal": ("kWh", "energy", "total_increasing"),
            "RandomTotal": ("kWh", "energy", "total_increasing"),
            "MysteryMetric": (None, None, "measurement"),
        }
        for key, expected in cases.items():
            self.assertEqual(
                self.dm._guess_sensor_properties(key),
                expected,
                msg=f"Mismatch for {key}",
            )

    def test_guess_setting_properties(self):
        cases = {
            "SerialNumber": (None, None),
            "FirmwareVersion": (None, None),
            "GridStandard": (None, None),
            "ComAddress": (None, None),
            "ACChargeTime1_StartH": (None, None),
            "ExportLimitFailSafe": ("%", None),
            "GridVoltHigh": ("V", "voltage"),
            "GridFreqHigh": ("Hz", "frequency"),
            "BatteryMaxChargeCurrent": ("A", "current"),
            "MaxReactivePowerToGrid": ("var", None),
            "MaxApparentPower": ("VA", None),
            "RatedPower": ("W", "power"),
            "UnknownSetting": (None, None),
        }
        for key, expected in cases.items():
            self.assertEqual(
                self.dm._guess_setting_properties(key),
                expected,
                msg=f"Mismatch for {key}",
            )

    def test_publish_connectivity_discovery(self):
        self.dm.set_ha_status("offline")
        self.dm.publish_connectivity_discovery("MIC 600", "TL3X")
        self.assertEqual(len(self.mqtt.published), 0)

        self.dm.set_ha_status("online")
        self.dm.publish_connectivity_discovery("MIC 600", "TL3X")
        topic = "homeassistant/binary_sensor/mic_600/connectivity/config"
        data = json.loads(self._published_map()[topic])
        self.assertEqual(data["state_topic"], "house/solar/mic_600/connectivity")
        self.assertEqual(data["device_class"], "connectivity")
        self.assertEqual(data["entity_category"], "diagnostic")

        # Cached on second call
        count_before = len(self.mqtt.published)
        self.dm.publish_connectivity_discovery("MIC 600", "TL3X")
        self.assertEqual(len(self.mqtt.published), count_before)

    def test_publish_discovery_live_and_settings_and_multitopic(self):
        self.dm.publish_discovery(
            "MOD_XH",
            "MOD-XH",
            ["Pac", "WorkTimeTotal"],
            is_settings=False,
            state_topic="house/solar/mod_xh",
        )
        pmap = self._published_map()
        pac_cfg = json.loads(pmap["homeassistant/sensor/mod_xh/pac/config"])
        self.assertEqual(pac_cfg["state_topic"], "house/solar/mod_xh")
        self.assertEqual(pac_cfg["unit_of_measurement"], "W")

        # Settings: writable switch, writable numbers across all range rules, and read-only diagnostic
        self.mqtt.published.clear()
        keys = [
            "OnOff",
            "RemoteChargeDischargePower",
            "RemotePowerControlChargingTime",
            "BatDischargePowerLimit",
            "StartHour",
            "EndMin",
            "CustomReg",
            "SerialNumber",
            "ACChargeEnable",
            "ExportLimitFailSafe",
        ]
        writable = {
            "OnOff",
            "RemoteChargeDischargePower",
            "RemotePowerControlChargingTime",
            "BatDischargePowerLimit",
            "StartHour",
            "EndMin",
            "CustomReg",
        }
        self.dm.publish_discovery(
            "MOD_XH",
            "MOD-XH",
            keys,
            is_settings=True,
            writable_keys=writable,
            state_topic="house/solar/mod_xh/settings",
        )
        pmap = self._published_map()

        # Writable switch removes stale number and includes inverter name in command_template
        self.assertEqual(pmap["homeassistant/number/mod_xh/onoff/config"], "")
        sw_cfg = json.loads(pmap["homeassistant/switch/mod_xh/onoff/config"])
        self.assertIn('"inverter": "MOD_XH"', sw_cfg["command_template"])
        self.assertEqual(sw_cfg["state_topic"], "house/solar/mod_xh/settings")

        # Writable number ranges
        rcdp = json.loads(pmap["homeassistant/number/mod_xh/remotechargedischargepower/config"])
        self.assertEqual((rcdp["min"], rcdp["max"]), (-100, 100))
        self.assertIn('"inverter": "MOD_XH"', rcdp["command_template"])

        rpct = json.loads(pmap["homeassistant/number/mod_xh/remotepowercontrolchargingtime/config"])
        self.assertEqual((rpct["min"], rpct["max"]), (0, 1440))

        bdpl = json.loads(pmap["homeassistant/number/mod_xh/batdischargepowerlimit/config"])
        self.assertEqual((bdpl["min"], bdpl["max"]), (0, 100))

        sh = json.loads(pmap["homeassistant/number/mod_xh/starthour/config"])
        self.assertEqual((sh["min"], sh["max"]), (0, 23))

        em = json.loads(pmap["homeassistant/number/mod_xh/endmin/config"])
        self.assertEqual((em["min"], em["max"]), (0, 59))

        cr = json.loads(pmap["homeassistant/number/mod_xh/customreg/config"])
        self.assertEqual((cr["min"], cr["max"]), (0, 65535))

        # Read-only holding registers use setting_ prefix, diagnostic category, no state_class, clear stale entities
        self.assertEqual(pmap["homeassistant/number/mod_xh/acchargeenable/config"], "")
        self.assertEqual(pmap["homeassistant/switch/mod_xh/acchargeenable/config"], "")
        sn = json.loads(pmap["homeassistant/sensor/mod_xh/setting_serialnumber/config"])
        self.assertEqual(sn["entity_category"], "diagnostic")
        self.assertNotIn("state_class", sn)

        elfs = json.loads(pmap["homeassistant/sensor/mod_xh/setting_exportlimitfailsafe/config"])
        self.assertEqual(elfs["unit_of_measurement"], "%")
        self.assertNotIn("state_class", elfs)

        # Cached on second call
        count_before = len(self.mqtt.published)
        self.dm.publish_discovery("MOD_XH", "MOD-XH", keys, is_settings=True)
        self.assertEqual(len(self.mqtt.published), count_before)

        # Offline skips publish
        self.dm.set_ha_status("offline")
        count_before = len(self.mqtt.published)
        self.dm.publish_discovery("OTHER", "MOD-XH", ["Pac"], is_settings=False)
        self.assertEqual(len(self.mqtt.published), count_before)


if __name__ == "__main__":
    unittest.main()
