"""Unit tests for Growatt Modbus protocol parsing, polling, sleep mode, and safe writes."""

import math
import pathlib
import struct
import sys
import threading
import time
import unittest
from unittest.mock import patch

SRC_DIR = pathlib.Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tests.helpers import (
    FakeExceptionResponse,
    FakeModbusClient,
    FakeModbusException,
    FakeModbusResponse,
    install_dependency_stubs,
)

install_dependency_stubs()

import growatt_2_mqtt.growatt as g
from growatt_2_mqtt.growatt import (
    Growatt,
    _is_live_zeroable_key,
    _is_modbus_error,
    parse_inverter_status,
)


class TestGrowattHelpers(unittest.TestCase):
    def test_is_modbus_error(self):
        self.assertTrue(_is_modbus_error(None))
        self.assertTrue(_is_modbus_error(g.ModbusException("timeout")))
        self.assertTrue(_is_modbus_error(FakeModbusResponse(error=True)))
        self.assertFalse(_is_modbus_error(FakeModbusResponse([1, 2], error=False)))
        if isinstance(g.ExceptionResponse, type):
            try:
                resp = g.ExceptionResponse(0x03)
            except TypeError:
                resp = FakeExceptionResponse()
            if isinstance(resp, g.ExceptionResponse):
                self.assertTrue(_is_modbus_error(resp))

    def test_parse_inverter_status(self):
        self.assertEqual(parse_inverter_status(0x0501), (1, 5))
        self.assertEqual(parse_inverter_status(0x0000), (0, 0))
        self.assertEqual(parse_inverter_status(0x0603), (3, 6))

    def test_is_live_zeroable_key(self):
        for key in ("Pac", "Vpv1", "Ipv1", "Fac", "Qac", "Sac", "EPS_Pac1", "ActivePower", "LoadPercent"):
            self.assertTrue(_is_live_zeroable_key(key), msg=f"Expected {key} to be zeroable")
        for key in (
            "Eac_Today",
            "Eac_Total",
            "Epv_Total",
            "WorkTimeTotal",
            "SOC",
            "SOH",
            "TempInverter",
            "Vbat",
            "BatteryVoltage",
            "InverterStatus",
            "FaultCode",
            "StatusVal",
            "TotalPowerToUser",
            "TotalPowerToGrid",
            "IPF",
            "ISO",
        ):
            self.assertFalse(_is_live_zeroable_key(key), msg=f"Expected {key} NOT to be zeroable")


class TestGrowattParserAndLogic(unittest.TestCase):
    def setUp(self):
        self.client = FakeModbusClient()
        self.inv = Growatt(self.client, "test_inv", 1, "MOD-XH")

    def test_parse_registers_all_dtypes(self):
        float_hi, float_lo = struct.unpack(">HH", struct.pack(">f", 123.4567))
        nan_hi, nan_lo = struct.unpack(">HH", struct.pack(">f", float("nan")))
        inf_hi, inf_lo = struct.unpack(">HH", struct.pack(">f", float("inf")))
        # ASCII "AB12\x00\x00"
        ascii_regs = list(struct.unpack(">HHH", b"AB12\x00\x00"))
        regs = [
            1234,         # 0: uint scale 1
            2301,         # 1: uint scale 10 -> 230.1
            0xFFCE,       # 2: int negative (-50)
            0x0001, 0x0002,  # 3..4: uint32 -> 65538
            0x0000, 0x0064,  # 5..6: uint32 scale 10 -> 10.0
            0xFFFF, 0xFFCE,  # 7..8: int32 negative (-50)
            0xFFFF, 0xFC18,  # 9..10: int32 scale 10 (-100.0)
            float_hi, float_lo,  # 11..12: float
            nan_hi, nan_lo,      # 13..14: NaN -> 0.0
            inf_hi, inf_lo,      # 15..16: Inf -> 0.0
            *ascii_regs,         # 17..19: ascii
            42,                  # 20: default fallback dtype
            65531,               # 21: int scale 10 (-0.5)
        ]
        reg_map = {
            "u_raw": (0, 1, 1, "uint"),
            "u_scaled": (1, 1, 10, "uint"),
            "i_neg": (2, 1, 1, "int"),
            "u32_raw": (3, 2, 1, "uint32"),
            "u32_scaled": (5, 2, 10, "uint32"),
            "i32_neg": (7, 2, 1, "int32"),
            "i32_scaled": (9, 2, 10, "int32"),
            "f_val": (11, 2, 1, "float"),
            "f_nan": (13, 2, 1, "float"),
            "f_inf": (15, 2, 1, "float"),
            "txt": (17, 3, 1, "ascii"),
            "fallback": (20, 1, 1, "unknown"),
            "i_neg_scaled": (21, 1, 10, "int"),
            "abs_fallback": (3020, 1, 1, "uint"),  # 3020 - 3000 = 20
            "oob": (99, 2, 1, "uint32"),
        }
        res = self.inv._parse_registers(FakeModbusResponse(regs), 3000, reg_map)
        self.assertEqual(res["u_raw"], 1234)
        self.assertEqual(res["u_scaled"], 230.1)
        self.assertEqual(res["i_neg"], -50)
        self.assertEqual(res["u32_raw"], 65538)
        self.assertEqual(res["u32_scaled"], 10.0)
        self.assertEqual(res["i32_neg"], -50)
        self.assertEqual(res["i32_scaled"], -100.0)
        self.assertAlmostEqual(res["f_val"], 123.4567, places=4)
        self.assertEqual(res["f_nan"], 0.0)
        self.assertEqual(res["f_inf"], 0.0)
        self.assertTrue(math.isfinite(res["f_nan"]))
        self.assertEqual(res["txt"], "AB12")
        self.assertEqual(res["fallback"], 42)
        self.assertEqual(res["i_neg_scaled"], -0.5)
        self.assertEqual(res["abs_fallback"], 42)
        self.assertNotIn("oob", res)

    def test_parse_registers_empty_response(self):
        self.assertEqual(self.inv._parse_registers(FakeModbusResponse([]), 0, {"a": (0, 1, 1, "uint")}), {})
        self.assertEqual(self.inv._parse_registers(object(), 0, {"a": (0, 1, 1, "uint")}), {})

    def test_process_logic_mod_xh(self):
        data = self.inv._process_logic({"InverterStatus": 0x0001, "FaultCode": 0, "DeratingMode": 0})
        self.assertEqual(data["StatusVal"], "NormalStatus")
        self.assertEqual(data["StatusMode"], "Normal (Battery Idle)")
        self.assertEqual(data["FaultText"], "None")
        self.assertEqual(data["DeratingText"], "No Derating")

        data2 = self.inv._process_logic({"InverterStatus": 0x0501, "FaultCode": 999, "DeratingMode": 99})
        self.assertEqual(data2["StatusMode"], "PVBATOnline module")
        self.assertEqual(data2["FaultText"], "Error 999")
        self.assertEqual(data2["DeratingText"], "Unknown")

    def test_process_logic_vpp_and_local_load(self):
        vpp = Growatt(self.client, "vpp", 1, "VPP")
        data = vpp._process_logic(
            {
                "InverterStatus": 6,
                "BatteryWorkingStatus": 2,
                "ActivePower": 1000.0,
                "MeterPower": 500.0,
            }
        )
        self.assertEqual(data["StatusText"], "Battery Online & PV Online")
        self.assertEqual(data["BatteryStatusText"], "Charging")
        self.assertEqual(data["PacToLocalLoad"], 1500.0)

        data_clamped = vpp._process_logic({"ActivePower": 100.0, "MeterPower": -500.0})
        self.assertEqual(data_clamped["PacToLocalLoad"], 0.0)

    def test_process_logic_generic_model(self):
        tl3x = Growatt(self.client, "mic", 1, "TL3X")
        data = tl3x._process_logic({"InverterStatus": 1})
        self.assertEqual(data["StatusText"], "Normal")


class TestGrowattPollingAndSleep(unittest.TestCase):
    def test_read_block_reconnect_and_delay_and_slave_fallback(self):
        client = FakeModbusClient(use_slave_only=True)
        client.connected = False
        inv = Growatt(client, "inv", 2, "MOD-XH", request_delay=0.05)
        with patch("growatt_2_mqtt.growatt.time.sleep") as mock_sleep:
            res = inv._read_block(0, 2, {"OnOff": (0, 1, 1, "uint")}, is_input_reg=False)
        self.assertEqual(res, {"OnOff": 0})
        self.assertEqual(client.connect_calls, 1)
        self.assertEqual(client.holding_calls, [(0, 2, 2)])
        self.assertGreaterEqual(mock_sleep.call_count, 2)

    def test_sleep_mode_transition_and_recovery(self):
        state = {"fail": True}

        def handler(addr, count, unit):
            if state["fail"]:
                return FakeModbusResponse(error=True)
            return FakeModbusResponse([0] * count)

        client = FakeModbusClient(input_handler=handler)
        inv = Growatt(client, "mic", 1, "TL3X")

        for i in range(4):
            self.assertIsNone(inv._read_block(0, 10, {"InverterStatus": (0, 1, 1, "uint")}))
            self.assertFalse(inv.is_sleeping)
        self.assertIsNone(inv._read_block(0, 10, {"InverterStatus": (0, 1, 1, "uint")}))
        self.assertTrue(inv.is_sleeping)
        self.assertEqual(inv.offline_counter, 5)

        # 6th failure stays sleeping
        self.assertIsNone(inv._read_block(0, 10, {"InverterStatus": (0, 1, 1, "uint")}))
        self.assertTrue(inv.is_sleeping)

        # Recover
        state["fail"] = False
        res = inv._read_block(0, 10, {"InverterStatus": (0, 1, 1, "uint")})
        self.assertIsNotNone(res)
        self.assertFalse(inv.is_sleeping)
        self.assertEqual(inv.offline_counter, 0)

    def test_read_block_modbus_exception_and_generic_exception(self):
        def exc_handler(addr, count, unit):
            raise g.ModbusException("timeout")

        client = FakeModbusClient(input_handler=exc_handler)
        inv = Growatt(client, "mic", 1, "TL3X")
        self.assertIsNone(inv._read_block(0, 10, {"InverterStatus": (0, 1, 1, "uint")}))
        self.assertEqual(inv.offline_counter, 1)

        def io_handler(addr, count, unit):
            raise RuntimeError("socket reset")

        client2 = FakeModbusClient(input_handler=io_handler)
        inv2 = Growatt(client2, "mic", 1, "TL3X")
        with patch("growatt_2_mqtt.growatt.time.sleep"):
            self.assertIsNone(inv2._read_block(0, 10, {"InverterStatus": (0, 1, 1, "uint")}))
        self.assertEqual(client2.close_calls, 1)
        self.assertEqual(client2.connect_calls, 1)

    def test_get_sleeping_data(self):
        inv = Growatt(FakeModbusClient(), "mic", 1, "TL3X")
        self.assertEqual(inv.get_sleeping_data(), {})

        inv.last_data = {
            "InverterStatus": 1,
            "Pac": 500.5,
            "RealOPPercent": 80,
            "Vpv1": 240.0,
            "Ipv1": 2.1,
            "Fac": 50.0,
            "Eac_Today": 4.2,
            "Eac_Total": 1200.5,
            "WorkTimeTotal": 9999,
            "TempInverter": 25.0,
            "SOC": 50,
            "Vbat": 380.0,
            "StatusText": "Normal",
            "StatusVal": "NormalStatus",
            "StatusMode": "Normal (Battery Idle)",
            "FaultCode": 25,
            "FaultText": "No AC Connection",
            "DeratingMode": 2,
            "DeratingText": "Temperature",
        }
        sleep_data = inv.get_sleeping_data()
        self.assertEqual(sleep_data["Pac"], 0.0)
        self.assertEqual(sleep_data["RealOPPercent"], 0)
        self.assertEqual(sleep_data["Vpv1"], 0.0)
        self.assertEqual(sleep_data["Ipv1"], 0.0)
        self.assertEqual(sleep_data["Fac"], 0.0)
        self.assertEqual(sleep_data["InverterStatus"], 0)
        self.assertEqual(sleep_data["Eac_Today"], 4.2)
        self.assertEqual(sleep_data["Eac_Total"], 1200.5)
        self.assertEqual(sleep_data["WorkTimeTotal"], 9999)
        self.assertEqual(sleep_data["TempInverter"], 25.0)
        self.assertEqual(sleep_data["SOC"], 50)
        self.assertEqual(sleep_data["Vbat"], 380.0)
        self.assertEqual(sleep_data["StatusText"], "Offline/Sleeping")
        self.assertEqual(sleep_data["StatusVal"], "Offline/Sleeping")
        self.assertEqual(sleep_data["StatusMode"], "Offline/Sleeping")
        self.assertEqual(sleep_data["FaultCode"], 0)
        self.assertEqual(sleep_data["FaultText"], "None")
        self.assertEqual(sleep_data["DeratingMode"], 0)
        self.assertEqual(sleep_data["DeratingText"], "No Derating")

    def test_update_all_supported_models(self):
        models = [
            "TL-XH",
            "TL_X",
            "TL-X",
            "TL3X",
            "MAX",
            "TL-XH-MIN",
            "TL-XH_MIN",
            "TL_X_MIN",
            "MIX",
            "SPA",
            "SPH",
            "EASTRON",
            "CHINT",
            "MOD-XH",
            "VPP",
        ]
        for model in models:
            client = FakeModbusClient()
            inv = Growatt(client, f"inv_{model}", 1, model)
            data = inv.update()
            self.assertGreater(len(data), 0, msg=f"Model {model} returned no data")
            self.assertGreater(len(client.input_calls), 0, msg=f"Model {model} made no input reads")

        unknown = Growatt(FakeModbusClient(), "bad", 1, "UNKNOWN_MODEL")
        self.assertEqual(unknown.update(), {})
        self.assertIn("MOD-XH", unknown.get_supported_models_help())
        self.assertIn("VPP", unknown.get_supported_models_help())

    def test_update_returns_empty_when_first_block_fails(self):
        client = FakeModbusClient(input_handler=lambda a, c, u: FakeModbusResponse(error=True))
        for model in ("TL-XH", "TL3X", "MAX", "TL-XH-MIN", "MIX", "SPA", "SPH", "EASTRON", "CHINT", "MOD-XH", "VPP"):
            inv = Growatt(client, f"fail_{model}", 1, model)
            self.assertEqual(inv.update(), {})

    def test_read_settings_all_supported_models(self):
        models = ["MOD-XH", "MAX", "TL-XH", "TL-XH-MIN", "TL-XH_MIN", "MIX", "SPA", "SPH", "VPP", "TL3X"]
        for model in models:
            client = FakeModbusClient()
            inv = Growatt(client, f"set_{model}", 1, model)
            settings = inv.read_settings()
            self.assertGreater(len(settings), 0, msg=f"Model {model} returned no settings")
            self.assertGreater(len(client.holding_calls), 0)

        # Ensure TL3X does NOT read 3000+ holding block
        tl3x_client = FakeModbusClient()
        Growatt(tl3x_client, "mic", 1, "TL3X").read_settings()
        self.assertTrue(all(addr < 3000 for addr, _, _ in tl3x_client.holding_calls))

        # Failure on first block returns {}
        fail_client = FakeModbusClient(holding_handler=lambda a, c, u: FakeModbusResponse(error=True))
        for model in models:
            self.assertEqual(Growatt(fail_client, f"sf_{model}", 1, model).read_settings(), {})


class TestGrowattSafeWrites(unittest.TestCase):
    def setUp(self):
        self.lock = threading.Lock()

    def test_get_writable_commands(self):
        self.assertIn("BatDischargePowerLimit", Growatt(FakeModbusClient(), "m", 1, "MOD-XH").get_writable_commands())
        self.assertIn("RemoteChargeDischargePower", Growatt(FakeModbusClient(), "v", 1, "VPP").get_writable_commands())
        self.assertEqual(Growatt(FakeModbusClient(), "t", 1, "TL3X").get_writable_commands(), set())

    def test_write_command_mod_xh_bounds_and_reconnect(self):
        client = FakeModbusClient()
        client.connected = False
        inv = Growatt(client, "mod", 1, "MOD-XH")

        self.assertTrue(inv.write_command("BatDischargePowerLimit", 50, self.lock))
        self.assertEqual(client.connect_calls, 1)
        self.assertEqual(client.write_calls[-1], (3048, 50, 1))

        # Out-of-bounds rejected
        self.assertFalse(inv.write_command("BatDischargePowerLimit", 101, self.lock))
        self.assertFalse(inv.write_command("BatDischargePowerLimit", -1, self.lock))
        self.assertFalse(inv.write_command("OnOff", 2, self.lock))
        self.assertFalse(inv.write_command("ACChargeEnable", 99, self.lock))
        # Bool and float rejected
        self.assertFalse(inv.write_command("OnOff", True, self.lock))
        self.assertFalse(inv.write_command("BatDischargePowerLimit", 50.5, self.lock))
        # Unknown command rejected
        self.assertFalse(inv.write_command("FakeRegister", 1, self.lock))
        self.assertEqual(len(client.write_calls), 1)

    def test_write_command_vpp_signed_twos_complement(self):
        client = FakeModbusClient()
        inv = Growatt(client, "vpp", 1, "VPP", write_cooldown=0)

        self.assertTrue(inv.write_command("RemoteChargeDischargePower", -50, self.lock))
        self.assertEqual(client.write_calls[-1], (30409, 65486, 1))

        self.assertTrue(inv.write_command("RemoteChargeDischargePower", -100, self.lock))
        self.assertEqual(client.write_calls[-1], (30409, 65436, 1))

        self.assertTrue(inv.write_command("ExportLimitationPowerRate", -25, self.lock))
        self.assertEqual(client.write_calls[-1], (30201, 65511, 1))

        self.assertTrue(inv.write_command("RemotePowerControlChargingTime", 1440, self.lock))
        self.assertEqual(client.write_calls[-1], (30408, 1440, 1))

        # Out of bounds
        self.assertFalse(inv.write_command("RemoteChargeDischargePower", -101, self.lock))
        self.assertFalse(inv.write_command("RemoteChargeDischargePower", 101, self.lock))
        self.assertFalse(inv.write_command("RemotePowerControlChargingTime", 1441, self.lock))
        self.assertEqual(len(client.write_calls), 4)

    def test_write_command_errors_and_unsupported_model(self):
        inv_tl3x = Growatt(FakeModbusClient(), "mic", 1, "TL3X")
        self.assertFalse(inv_tl3x.write_command("OnOff", 1, self.lock))

        err_client = FakeModbusClient(write_handler=lambda a, v, u: FakeModbusResponse(error=True))
        inv_err = Growatt(err_client, "mod", 1, "MOD-XH")
        self.assertFalse(inv_err.write_command("OnOff", 1, self.lock))

        exc_client = FakeModbusClient(write_handler=lambda a, v, u: (_ for _ in ()).throw(RuntimeError("boom")))
        inv_exc = Growatt(exc_client, "mod", 1, "MOD-XH")
        self.assertFalse(inv_exc.write_command("OnOff", 1, self.lock))

    def test_write_command_cooldown(self):
        client = FakeModbusClient()
        inv = Growatt(client, "mod", 1, "MOD-XH", write_cooldown=5.0)

        # First write succeeds and records cooldown
        self.assertTrue(inv.write_command("BatDischargePowerLimit", 50, self.lock))
        # Immediate repeat to same register is throttled
        self.assertFalse(inv.write_command("BatDischargePowerLimit", 60, self.lock))
        self.assertEqual(len(client.write_calls), 1)
        # Immediate write to a different register still succeeds
        self.assertTrue(inv.write_command("BatChargePowerLimit", 80, self.lock))
        self.assertEqual(len(client.write_calls), 2)
        # After cooldown elapses, writing same register succeeds again
        inv._last_writes[3048] = (time.monotonic() - 6.0, 50)
        self.assertTrue(inv.write_command("BatDischargePowerLimit", 60, self.lock))
        self.assertEqual(len(client.write_calls), 3)

        # Failed Modbus write must NOT start a cooldown window
        err_client = FakeModbusClient(write_handler=lambda a, v, u: FakeModbusResponse(error=True))
        inv_err = Growatt(err_client, "mod", 1, "MOD-XH", write_cooldown=5.0)
        self.assertFalse(inv_err.write_command("OnOff", 1, self.lock))
        self.assertNotIn(0, inv_err._last_writes)

    def test_write_register_validation(self):
        client = FakeModbusClient()
        inv = Growatt(client, "mod", 1, "MOD-XH")
        self.assertTrue(inv.write_register(10, 100))
        self.assertEqual(client.write_calls, [(10, 100, 1)])

        self.assertFalse(inv.write_register(-1, 10))
        self.assertFalse(inv.write_register(70000, 10))
        self.assertFalse(inv.write_register(True, 10))
        self.assertFalse(inv.write_register(10, -5))
        self.assertFalse(inv.write_register(10, 70000))
        self.assertFalse(inv.write_register(10, False))

        err_client = FakeModbusClient(write_handler=lambda a, v, u: FakeModbusResponse(error=True))
        self.assertFalse(Growatt(err_client, "mod", 1, "MOD-XH").write_register(10, 1))

        exc_client = FakeModbusClient(write_handler=lambda a, v, u: (_ for _ in ()).throw(RuntimeError("err")))
        self.assertFalse(Growatt(exc_client, "mod", 1, "MOD-XH").write_register(10, 1))


if __name__ == "__main__":
    unittest.main()
