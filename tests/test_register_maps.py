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


if __name__ == "__main__":
    unittest.main()
