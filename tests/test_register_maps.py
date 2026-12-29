"""Validation tests for all Growatt Modbus register maps and block boundaries."""

import ast
import importlib
import pathlib
import sys
import unittest

SRC_DIR = pathlib.Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tests.helpers import install_dependency_stubs

install_dependency_stubs()

import growatt_2_mqtt.growatt as growatt_mod
from growatt_2_mqtt.register_maps.growatt_MOD_TL3_XH_holding import (
    REG_HOLDING_MOD_TL3_XH_WRITE_LIMITS,
    REG_HOLDING_MOD_TL3_XH_WRITE_MAP,
)
from growatt_2_mqtt.register_maps.growatt_vpp_holding import (
    REG_HOLDING_VPP_WRITE_LIMITS,
    REG_HOLDING_VPP_WRITE_MAP,
)

VALID_DTYPES = {"uint", "int", "uint32", "int32", "float", "ascii"}
MAP_DIR = SRC_DIR / "growatt_2_mqtt" / "register_maps"


class TestRegisterMaps(unittest.TestCase):
    def test_all_register_map_modules_import_cleanly(self):
        map_files = sorted(
            p for p in MAP_DIR.glob("*.py") if p.name != "__init__.py"
        )
        self.assertGreaterEqual(len(map_files), 10)
        for path in map_files:
            mod = importlib.import_module(f"growatt_2_mqtt.register_maps.{path.stem}")
            self.assertIsNotNone(mod)

    def test_all_read_block_calls_match_map_bounds_and_types(self):
        growatt_path = SRC_DIR / "growatt_2_mqtt" / "growatt.py"
        tree = ast.parse(growatt_path.read_text(encoding="utf-8"))

        checked = 0
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_read_block"
                and len(node.args) >= 3
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[2], ast.Name)
            ):
                start_reg = node.args[0].value
                length = node.args[1].value
                map_name = node.args[2].id
                reg_map = getattr(growatt_mod, map_name)

                # TL-XH extended map is intentionally empty placeholder
                if map_name == "REG_HOLDING_TLXH_EXTENDED_MAP":
                    self.assertIsInstance(reg_map, dict)
                    continue

                checked += 1
                self.assertIsInstance(reg_map, dict, msg=f"{map_name} must be a dict")
                self.assertGreater(len(reg_map), 0, msg=f"{map_name} must not be empty")

                for key, entry in reg_map.items():
                    self.assertIsInstance(
                        entry, tuple, msg=f"{map_name}.{key} must be a tuple"
                    )
                    self.assertEqual(
                        len(entry), 4, msg=f"{map_name}.{key} must have 4 elements"
                    )
                    offset, reg_len, scale, dtype = entry
                    effective_offset = offset
                    if (
                        effective_offset + reg_len > length
                        and start_reg > 0
                        and effective_offset >= start_reg
                    ):
                        effective_offset -= start_reg

                    self.assertGreaterEqual(
                        effective_offset,
                        0,
                        msg=f"{map_name}.{key} negative effective offset",
                    )
                    self.assertLessEqual(
                        effective_offset + reg_len,
                        length,
                        msg=(
                            f"{map_name}.{key} out of block bounds "
                            f"(start={start_reg}, len={length}, off={offset}, rlen={reg_len})"
                        ),
                    )
                    self.assertIn(
                        dtype, VALID_DTYPES, msg=f"{map_name}.{key} unknown dtype {dtype}"
                    )
                    self.assertGreater(
                        scale, 0, msg=f"{map_name}.{key} scale must be > 0"
                    )
                    if dtype in ("uint", "int"):
                        self.assertEqual(reg_len, 1, msg=f"{map_name}.{key} len must be 1")
                    elif dtype in ("uint32", "int32", "float"):
                        self.assertEqual(reg_len, 2, msg=f"{map_name}.{key} len must be 2")
                    else:
                        self.assertGreaterEqual(
                            reg_len, 1, msg=f"{map_name}.{key} ascii len must be >= 1"
                        )

        self.assertGreaterEqual(checked, 40)

    def test_write_limits_match_write_maps(self):
        pairs = [
            ("MOD-XH", REG_HOLDING_MOD_TL3_XH_WRITE_MAP, REG_HOLDING_MOD_TL3_XH_WRITE_LIMITS),
            ("VPP", REG_HOLDING_VPP_WRITE_MAP, REG_HOLDING_VPP_WRITE_LIMITS),
        ]
        for label, write_map, limits_map in pairs:
            self.assertEqual(
                set(write_map.keys()),
                set(limits_map.keys()),
                msg=f"{label} write map and limits keys mismatch",
            )
            for cmd, reg_addr in write_map.items():
                self.assertIsInstance(reg_addr, int)
                self.assertGreaterEqual(reg_addr, 0)
                self.assertLessEqual(reg_addr, 65535)

                min_val, max_val, is_signed = limits_map[cmd]
                self.assertIsInstance(is_signed, bool)
                self.assertIsInstance(min_val, int)
                self.assertIsInstance(max_val, int)
                self.assertLessEqual(min_val, max_val)
                if is_signed:
                    self.assertGreaterEqual(min_val, -32768)
                    self.assertLessEqual(max_val, 32767)
                else:
                    self.assertGreaterEqual(min_val, 0)
                    self.assertLessEqual(max_val, 65535)

    def test_all_temperature_registers_are_signed_int(self):
        map_files = sorted(
            p for p in MAP_DIR.glob("*.py") if p.name != "__init__.py"
        )
        checked = 0
        for path in map_files:
            mod = importlib.import_module(f"growatt_2_mqtt.register_maps.{path.stem}")
            for name in dir(mod):
                if not name.startswith("REG_") or "WRITE" in name:
                    continue
                reg_map = getattr(mod, name)
                if not isinstance(reg_map, dict):
                    continue
                for key, entry in reg_map.items():
                    if "temp" in key.lower():
                        checked += 1
                        self.assertEqual(
                            entry[3],
                            "int",
                            msg=f"{path.stem}.{name}.{key} must use signed 'int' for sub-zero temps",
                        )
        self.assertGreaterEqual(checked, 35)

    def test_simulator_profiles_cover_contiguous_blocks(self):
        from tools.growatt_simulator import Mic600Profile, ModHybridProfile

        mic = Mic600Profile().get_initial_registers()
        self.assertTrue(all(i in mic["ir"] for i in range(250)))
        self.assertTrue(all(i in mic["hr"] for i in range(250)))
        self.assertEqual(mic["ir"][38], 2300)  # Vac1 = 230.0 V
        self.assertEqual(mic["ir"][37], 5000)  # Fac = 50.00 Hz

        mod = ModHybridProfile().get_initial_registers()
        self.assertTrue(all(i in mod["ir"] for i in range(3000, 3250)))
        self.assertTrue(all(i in mod["hr"] for i in range(100)))
        self.assertTrue(all(i in mod["hr"] for i in range(3000, 3100)))
        self.assertEqual(mod["ir"][3024], 45000)  # Pac low word
        self.assertEqual(mod["ir"][3171], 55)     # SOC = 55%


if __name__ == "__main__":
    unittest.main()
