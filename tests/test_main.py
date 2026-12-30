"""Unit tests for GrowattService (config, MQTT TLS/reconnect, input security, routing, main loop)."""

import json
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

SRC_DIR = pathlib.Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tests.helpers import (
    FakeMQTTClient,
    FakeMQTTMessage,
    install_dependency_stubs,
)

install_dependency_stubs()

from growatt_2_mqtt.discovery import HADiscoveryManager
from growatt_2_mqtt.main import GrowattService


def _write_cfg(tmpdir: str, content: str, mode: int = 0o600) -> str:
    cfg_path = os.path.join(tmpdir, "growatt2mqtt.cfg")
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(cfg_path, mode)
    return cfg_path


BASE_CFG = """
[time]
interval = 1
settings_interval = 1
offline_interval = 1
error_interval = 5

[serial]
type = serial
port = /dev/ttyUSB0
baudrate = 9600

[general]
log_level = INFO

[mqtt]
host = 127.0.0.1
port = 1883
topic = house/solar
error_topic = house/solar/error
discovery = true

[inverters.mod_xh]
unit = 1
measurement = mod_hybrid
protocol_version = MOD-XH
"""


class TestGrowattService(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_service(self, cfg_text: str = BASE_CFG, mode: int = 0o600) -> GrowattService:
        cfg_path = _write_cfg(self.tmpdir.name, cfg_text, mode=mode)
        return GrowattService(cfg_path)

    def test_load_config_missing_file_exits(self):
        with self.assertRaises(SystemExit) as ctx:
            GrowattService(os.path.join(self.tmpdir.name, "missing.cfg"))
        self.assertEqual(ctx.exception.code, 1)

    def test_load_config_warns_world_readable_password(self):
        cfg = BASE_CFG.replace(
            "discovery = true",
            "discovery = true\nuser = alice\npassword = secret",
        )
        with self.assertLogs("GrowattService", level="WARNING") as cm:
            self._make_service(cfg, mode=0o644)
        self.assertTrue(any("world-readable" in msg for msg in cm.output))

    def test_setup_modbus_serial_and_tcp(self):
        svc = self._make_service()
        with patch("growatt_2_mqtt.main.ModbusSerialClient") as mock_serial:
            mock_serial.return_value.connect.return_value = True
            svc._setup_modbus()
            mock_serial.assert_called_once()
            _, kwargs = mock_serial.call_args
            self.assertEqual(kwargs["parity"], "N")
            self.assertEqual(kwargs["stopbits"], 1)
            self.assertEqual(kwargs["bytesize"], 8)

        tcp_cfg = BASE_CFG.replace("type = serial", "type = tcp\nhost = 10.0.0.5\ntcp_port = 502\nframer = rtu")
        svc_tcp = self._make_service(tcp_cfg)
        with patch("pymodbus.client.ModbusTcpClient") as mock_tcp:
            mock_tcp.return_value.connect.return_value = False
            svc_tcp._setup_modbus()
            mock_tcp.assert_called_once()

        # Fallback to legacy pymodbus.transaction framers
        legacy_tx = types.ModuleType("pymodbus.transaction")
        legacy_tx.ModbusRtuFramer = "LEGACY_RTU"
        legacy_tx.ModbusSocketFramer = "LEGACY_SOCKET"
        orig_pymodbus = sys.modules["pymodbus"]
        orig_framer = getattr(orig_pymodbus, "FramerType", None)
        if hasattr(orig_pymodbus, "FramerType"):
            delattr(orig_pymodbus, "FramerType")
        try:
            with patch.dict(sys.modules, {"pymodbus.transaction": legacy_tx}):
                with patch("pymodbus.client.ModbusTcpClient") as mock_tcp:
                    mock_tcp.return_value.connect.return_value = True
                    svc_tcp._setup_modbus()
                    _, kwargs = mock_tcp.call_args
                    self.assertEqual(kwargs["framer"], "LEGACY_RTU")
        finally:
            if orig_framer is not None:
                orig_pymodbus.FramerType = orig_framer

    def test_setup_modbus_serial_custom_and_invalid_framing(self):
        custom_cfg = BASE_CFG.replace(
            "baudrate = 9600",
            "baudrate = 38400\nparity = e\nstopbits = 2\nbytesize = 7",
        )
        svc_custom = self._make_service(custom_cfg)
        with patch("growatt_2_mqtt.main.ModbusSerialClient") as mock_serial:
            mock_serial.return_value.connect.return_value = True
            svc_custom._setup_modbus()
            _, kwargs = mock_serial.call_args
            self.assertEqual(kwargs["baudrate"], 38400)
            self.assertEqual(kwargs["parity"], "E")
            self.assertEqual(kwargs["stopbits"], 2)
            self.assertEqual(kwargs["bytesize"], 7)

        invalid_cfg = BASE_CFG.replace(
            "baudrate = 9600",
            "baudrate = 9600\nparity = X\nstopbits = 9\nbytesize = 5",
        )
        svc_invalid = self._make_service(invalid_cfg)
        with patch("growatt_2_mqtt.main.ModbusSerialClient") as mock_serial:
            mock_serial.return_value.connect.return_value = True
            with self.assertLogs("GrowattService", level="WARNING") as cm:
                svc_invalid._setup_modbus()
            self.assertEqual(len(cm.output), 3)
            _, kwargs = mock_serial.call_args
            self.assertEqual(kwargs["parity"], "N")
            self.assertEqual(kwargs["stopbits"], 1)
            self.assertEqual(kwargs["bytesize"], 8)

    def test_setup_mqtt_tls_auth_and_failure(self):
        tls_cfg = BASE_CFG.replace(
            "discovery = true",
            "discovery = true\nuser = u\npassword = p\ntls = true\nca_certs =\ntls_insecure = true",
        )
        svc = self._make_service(tls_cfg)
        fake_client = FakeMQTTClient()
        with patch("growatt_2_mqtt.main.mqtt.Client", return_value=fake_client):
            svc._setup_mqtt()
        self.assertEqual(fake_client.auth, ("u", "p"))
        self.assertEqual(fake_client.tls_config, {"ca_certs": None})
        self.assertTrue(fake_client.tls_insecure)
        self.assertEqual(fake_client.will[0], "house/solar/availability")
        self.assertTrue(fake_client.loop_started)
        # Subscriptions happen in _on_mqtt_connect, not _setup_mqtt
        self.assertEqual(fake_client.subscriptions, [])

        # Connect failure exits with code 1
        bad_client = FakeMQTTClient()
        bad_client.connect = MagicMock(side_effect=OSError("refused"))
        with patch("growatt_2_mqtt.main.mqtt.Client", return_value=bad_client):
            with self.assertRaises(SystemExit) as ctx:
                svc._setup_mqtt()
        self.assertEqual(ctx.exception.code, 1)

    def test_on_mqtt_connect_resubscribes_and_allow_writes(self):
        svc = self._make_service()
        svc.mqtt_topic = "house/solar"
        svc.client_mqtt = FakeMQTTClient()
        svc.inverters = [{"connectivity_state": "ON"}]

        svc._on_mqtt_connect(svc.client_mqtt, None, None, 0)
        self.assertIn("homeassistant/status", svc.client_mqtt.subscriptions)
        self.assertIn(
            [("house/solar/control/#", 0), ("house/solar/set", 0)],
            svc.client_mqtt.subscriptions,
        )
        self.assertEqual(svc.inverters[0]["connectivity_state"], None)
        self.assertEqual(svc.inverters[0]["last_connectivity_pub"], 0.0)
        self.assertEqual(
            svc.client_mqtt.published[-1],
            ("house/solar/availability", "online", 1, True),
        )

        # allow_writes = False skips control subscriptions
        svc.client_mqtt.subscriptions.clear()
        svc.allow_writes = False
        svc._on_mqtt_connect(svc.client_mqtt, None, None, 0)
        self.assertEqual(svc.client_mqtt.subscriptions, ["homeassistant/status"])

        # Non-zero rc logs error and does not subscribe
        svc.client_mqtt.subscriptions.clear()
        svc._on_mqtt_connect(svc.client_mqtt, None, None, 5)
        self.assertEqual(svc.client_mqtt.subscriptions, [])

        # paho-mqtt 2.x ReasonCode-like objects (VERSION2 5-arg callbacks)
        rc_ok = types.SimpleNamespace(is_failure=False)
        rc_fail = types.SimpleNamespace(is_failure=True)
        svc.allow_writes = True
        svc._on_mqtt_connect(svc.client_mqtt, None, None, rc_ok, None)
        self.assertIn("homeassistant/status", svc.client_mqtt.subscriptions)
        svc.client_mqtt.subscriptions.clear()
        svc._on_mqtt_connect(svc.client_mqtt, None, None, rc_fail, None)
        self.assertEqual(svc.client_mqtt.subscriptions, [])

        svc._on_mqtt_disconnect(svc.client_mqtt, None, 1)
        svc._on_mqtt_disconnect(svc.client_mqtt, None, None, rc_ok, None)

    def _setup_message_service(self, multi: bool = False):
        svc = self._make_service()
        svc.mqtt_topic = "house/solar"
        svc.client_mqtt = FakeMQTTClient()
        svc.discovery = HADiscoveryManager(svc.client_mqtt, svc.mqtt_topic)
        inv1 = MagicMock()
        inv1.name = "mod_xh"
        inv1.write_command.return_value = True
        svc.inverters = [{"obj": inv1, "cycles_since_settings": 0}]
        if multi:
            inv2 = MagicMock()
            inv2.name = "mic_600"
            inv2.write_command.return_value = True
            svc.inverters.append({"obj": inv2, "cycles_since_settings": 0})
            return svc, inv1, inv2
        return svc, inv1, None

    def test_on_message_valid_and_security_rejections(self):
        svc, inv1, _ = self._setup_message_service()

        # HA status offline -> online forces immediate settings/discovery & connectivity refresh
        svc.inverters[0]["connectivity_state"] = "ON"
        svc.inverters[0]["last_connectivity_pub"] = 12345.0
        svc.on_message(None, None, FakeMQTTMessage("homeassistant/status", b"offline"))
        self.assertEqual(svc.discovery.ha_status, "offline")
        svc.inverters[0]["cycles_since_settings"] = 0
        svc.client_mqtt.published.clear()
        svc.on_message(None, None, FakeMQTTMessage("homeassistant/status", b"online"))
        self.assertEqual(svc.discovery.ha_status, "online")
        self.assertEqual(svc.inverters[0]["cycles_since_settings"], svc.settings_interval)
        self.assertIsNone(svc.inverters[0]["connectivity_state"])
        self.assertEqual(svc.inverters[0]["last_connectivity_pub"], 0.0)
        self.assertEqual(
            svc.client_mqtt.published[-1],
            ("house/solar/availability", "online", 1, True),
        )

        # Valid JSON /set triggers immediate settings readback on next poll cycle
        svc.inverters[0]["cycles_since_settings"] = 0
        svc.on_message(
            None,
            None,
            FakeMQTTMessage("house/solar/set", b'{"command": "BatDischargePowerLimit", "value": 50.0}'),
        )
        inv1.write_command.assert_called_with("BatDischargePowerLimit", 50, svc.modbus_lock)
        self.assertEqual(svc.inverters[0]["cycles_since_settings"], svc.settings_interval)

        # Failed write does NOT bump cycles_since_settings
        svc.inverters[0]["cycles_since_settings"] = 0
        inv1.write_command.return_value = False
        svc.on_message(None, None, FakeMQTTMessage("house/solar/control/OnOff", b"1"))
        self.assertEqual(svc.inverters[0]["cycles_since_settings"], 0)
        inv1.write_command.return_value = True

        # Valid /control/<CMD>
        inv1.write_command.reset_mock()
        svc.on_message(None, None, FakeMQTTMessage("house/solar/control/OnOff", b"1"))
        inv1.write_command.assert_called_with("OnOff", 1, svc.modbus_lock)

        # Invalid / malicious payloads MUST be rejected
        bad_messages = [
            FakeMQTTMessage("house/solar/set", b"x" * 4097),
            FakeMQTTMessage("house/solar/set", b"\xff\xfe"),
            FakeMQTTMessage("house/solar/set", b"not json"),
            FakeMQTTMessage("house/solar/set", b"[1, 2, 3]"),
            FakeMQTTMessage("house/solar/set", b'{"command": 123, "value": 1}'),
            FakeMQTTMessage("house/solar/set", b'{"command": "", "value": 1}'),
            FakeMQTTMessage("house/solar/set", b'{"command": "OnOff", "value": true}'),
            FakeMQTTMessage("house/solar/set", b'{"command": "OnOff", "value": null}'),
            FakeMQTTMessage("house/solar/set", b'{"command": "OnOff", "value": 1.5}'),
            FakeMQTTMessage("house/solar/set", b'{"command": "OnOff", "value": NaN}'),
            FakeMQTTMessage("house/solar/set", b'{"command": "OnOff", "value": Infinity}'),
            FakeMQTTMessage("house/solar/control/a/b/c", b"1"),
            FakeMQTTMessage("house/solar/other", b"1"),
        ]
        inv1.write_command.reset_mock()
        for msg in bad_messages:
            svc.on_message(None, None, msg)
        inv1.write_command.assert_not_called()

        # allow_writes = False blocks writes
        svc.allow_writes = False
        svc.on_message(None, None, FakeMQTTMessage("house/solar/control/OnOff", b"1"))
        inv1.write_command.assert_not_called()

    def test_multi_inverter_routing_and_topics(self):
        svc, inv1, inv2 = self._setup_message_service(multi=True)
        self.assertEqual(
            svc._get_inverter_topics("mod_xh"),
            ("house/solar/mod_xh", "house/solar/mod_xh/settings"),
        )
        # Ambiguous write rejected
        svc.on_message(None, None, FakeMQTTMessage("house/solar/control/OnOff", b"1"))
        inv1.write_command.assert_not_called()
        inv2.write_command.assert_not_called()

        # Explicit JSON inverter routing
        svc.on_message(
            None,
            None,
            FakeMQTTMessage("house/solar/set", b'{"inverter": "mic_600", "command": "OnOff", "value": 0}'),
        )
        inv2.write_command.assert_called_once_with("OnOff", 0, svc.modbus_lock)
        inv1.write_command.assert_not_called()

        # Explicit topic routing
        svc.on_message(None, None, FakeMQTTMessage("house/solar/control/mod_xh/OnOff", b"1"))
        inv1.write_command.assert_called_once_with("OnOff", 1, svc.modbus_lock)

        # Unknown inverter rejected
        inv1.write_command.reset_mock()
        inv2.write_command.reset_mock()
        svc.on_message(
            None,
            None,
            FakeMQTTMessage("house/solar/set", b'{"inverter": "ghost", "command": "OnOff", "value": 1}'),
        )
        inv1.write_command.assert_not_called()
        inv2.write_command.assert_not_called()

        # Invalid inverter type rejected
        svc.on_message(
            None,
            None,
            FakeMQTTMessage("house/solar/set", b'{"inverter": 42, "command": "OnOff", "value": 1}'),
        )
        inv1.write_command.assert_not_called()

        # Single-inverter keeps legacy topics
        svc.inverters = svc.inverters[:1]
        self.assertEqual(
            svc._get_inverter_topics("mod_xh"),
            ("house/solar", "house/solar/settings"),
        )

    def test_init_inverters(self):
        multi_cfg = (
            BASE_CFG.replace("discovery = true", "discovery = true\nwrite_cooldown = 12")
            + """
[inverters.mic_600]
unit = 2
measurement = mic
protocol_version = TL3X
"""
        )
        svc = self._make_service(multi_cfg)
        svc.client_modbus = MagicMock()
        svc._init_inverters()
        self.assertEqual(len(svc.inverters), 2)
        self.assertEqual(svc.inverters[0]["obj"].name, "mod_xh")
        self.assertEqual(svc.inverters[0]["obj"].unit, 1)
        self.assertEqual(svc.inverters[0]["obj"].write_cooldown, 12.0)
        self.assertEqual(svc.inverters[1]["obj"].name, "mic_600")
        self.assertEqual(svc.inverters[1]["obj"].unit, 2)
        self.assertEqual(svc.inverters[1]["obj"].write_cooldown, 12.0)
        self.assertEqual(svc.inverters[0]["error_until"], 0.0)

    def test_publish_connectivity_qos_retry_and_refresh(self):
        from growatt_2_mqtt.main import CONNECTIVITY_REFRESH_INTERVAL

        svc = self._make_service()
        svc.mqtt_topic = "house/solar"
        svc.client_mqtt = FakeMQTTClient()
        inv = MagicMock()
        inv.name = "MIC600TLX"
        item = {
            "obj": inv,
            "connectivity_state": None,
            "last_connectivity_pub": 0.0,
        }

        # Non-zero rc must NOT cache state so next poll retries
        svc.client_mqtt.publish = MagicMock(return_value=types.SimpleNamespace(rc=4))
        svc._publish_connectivity(item, True)
        self.assertIsNone(item["connectivity_state"])
        self.assertEqual(item["last_connectivity_pub"], 0.0)

        # Successful publish uses qos=1, retain=True and caches state
        svc.client_mqtt.publish = MagicMock(return_value=types.SimpleNamespace(rc=0))
        svc._publish_connectivity(item, True)
        self.assertEqual(item["connectivity_state"], "ON")
        self.assertGreater(item["last_connectivity_pub"], 0.0)
        svc.client_mqtt.publish.assert_called_with(
            "house/solar/mic600tlx/connectivity", payload="ON", qos=1, retain=True
        )

        # Immediate duplicate call is skipped
        svc.client_mqtt.publish.reset_mock()
        svc._publish_connectivity(item, True)
        svc.client_mqtt.publish.assert_not_called()

        # Once refresh interval elapses, retained state is re-published
        item["last_connectivity_pub"] -= CONNECTIVITY_REFRESH_INTERVAL + 1.0
        svc._publish_connectivity(item, True)
        svc.client_mqtt.publish.assert_called_once_with(
            "house/solar/mic600tlx/connectivity", payload="ON", qos=1, retain=True
        )

    def test_run_loop_online_sleep_error_and_shutdown(self):
        svc = self._make_service()
        fake_mqtt = FakeMQTTClient()
        fake_inv = MagicMock()
        fake_inv.name = "mod_xh"
        fake_inv.model = "MOD-XH"
        fake_inv.is_sleeping = False
        fake_inv.get_writable_commands.return_value = {"OnOff"}
        fake_inv.update.return_value = {"Pac": 120.0}
        fake_inv.read_settings.return_value = {"OnOff": 1}
        fake_inv.get_sleeping_data.return_value = {"Pac": 0.0, "InverterStatus": 0}

        def setup_mqtt_side_effect():
            svc.mqtt_topic = "house/solar"
            svc.mqtt_error_topic = "house/solar/error"
            svc.client_mqtt = fake_mqtt
            svc.discovery = HADiscoveryManager(fake_mqtt, svc.mqtt_topic)

        def init_inv_side_effect():
            svc.inverters = [
                {
                    "obj": fake_inv,
                    "measurement": "mod_hybrid",
                    "error_until": 0.0,
                    "cycles_since_settings": 999,
                    "was_sleeping": False,
                    "connectivity_state": None,
                }
            ]

        call_count = {"n": 0}

        def fake_wait(timeout):
            call_count["n"] += 1
            if call_count["n"] == 1:
                # Cycle 2: night/sleep
                fake_inv.update.return_value = {}
                fake_inv.is_sleeping = True
            elif call_count["n"] == 2:
                # Cycle 3: exception triggers error backoff
                fake_inv.update.side_effect = RuntimeError("bus error")
            elif call_count["n"] == 3:
                # Cycle 4: skipped by error_until backoff
                pass
            else:
                svc.stop_event.set()
            return svc.stop_event.is_set()

        svc._setup_modbus = MagicMock()
        svc._setup_mqtt = MagicMock(side_effect=setup_mqtt_side_effect)
        svc._init_inverters = MagicMock(side_effect=init_inv_side_effect)
        svc.client_modbus = MagicMock()
        svc.stop_event.wait = fake_wait

        svc.run()

        topics = [t for t, _, _, _ in fake_mqtt.published]
        self.assertIn("house/solar/mod_xh/connectivity", topics)
        self.assertIn("house/solar", topics)
        self.assertIn("house/solar/settings", topics)
        self.assertIn("house/solar/error", topics)

        # Ensure connectivity switched ON then OFF
        conn_states = [p for t, p, _, _ in fake_mqtt.published if t == "house/solar/mod_xh/connectivity"]
        self.assertEqual(conn_states, ["ON", "OFF"])

        # Graceful shutdown publishes offline availability and closes clients
        svc.shutdown()
        self.assertEqual(
            fake_mqtt.published[-1],
            ("house/solar/availability", "offline", 0, True),
        )
        self.assertTrue(fake_mqtt.loop_stopped)
        self.assertTrue(fake_mqtt.disconnected)
        svc.client_modbus.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
