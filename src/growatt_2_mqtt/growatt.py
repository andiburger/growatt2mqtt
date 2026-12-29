#!/usr/bin/env python3
"""
growatt.py

Refactored module for Modbus RTU communication with Growatt Inverters.
Supports TL-X, TL-XH, and other series via flexible register maps.
"""

import logging
import math
import struct
import time

try:
    from pymodbus import ModbusException
except ImportError:
    from pymodbus.exceptions import ModbusException

try:
    from pymodbus import ExceptionResponse
except ImportError:
    try:
        from pymodbus.pdu import ExceptionResponse
    except ImportError:
        ExceptionResponse = ()


def _is_modbus_error(response) -> bool:
    """Checks whether a PyModbus client response represents an error across PyModbus 3.x and 4.x."""
    if response is None or isinstance(response, (ModbusException, ExceptionResponse)):
        return True
    is_err = getattr(response, "isError", None)
    return bool(callable(is_err) and is_err())

# --- Import Register Maps ---
# Ensure these files are located in the same directory.
# We use try-except to prevent crashes if a map file is missing.

# 1. TL-XH Series (Input Registers 3000-3249)
try:
    from .register_maps.growatt_TLXH_input_reg import REG_INPUT_MAP as MAP_TLXH_3000
    from .register_maps.growatt_TLXH_input_reg import (
        REG_INPUT_BAT_MAP as MAP_TLXH_3000_BAT,
    )
except ImportError:
    MAP_TLXH_3000 = {}
    MAP_TLXH_3000_BAT = {}
    logging.warning(
        "Could not import growatt_input_3000. TL-XH functionality might be limited."
    )

# 2. Standard/Legacy Series (Input Registers 0-124, 125-249)
try:
    from .register_maps.growatt_TL3X_MAX_MID_MAC_MIC_input_reg import (
        REG_INPUT_0_MAP as MAP_TL3X_0,
    )
    from .register_maps.growatt_TL3X_MAX_MID_MAC_MIC_input_reg import (
        REG_INPUT_125_MAP as MAP_TL3X_125,
    )
except ImportError:
    MAP_TL3X_0 = {}
    MAP_TL3X_125 = {}
    logging.warning(
        "Could not import growatt_input_0. Standard/Legacy functionality might be limited."
    )

# 3. MAX 1500V / MAX-X LV Series (Input Registers 0-124, 125-249, 875-999)
try:
    from .register_maps.growatt_MAX_input_reg import REG_INPUT_MAX_MAP as MAP_MAX
    from .register_maps.growatt_MAX_input_reg import (
        REG_INPUT_MAX_STRING_MAP as MAP_MAX_STRING,
    )
    from .register_maps.growatt_MAX_input_reg import (
        REG_INPUT_MAX_DATA_MAP as MAP_MAX_DATA,
    )
except ImportError:
    MAP_MAX = {}
    MAP_MAX_STRING = {}
    MAP_MAX_DATA = {}
    logging.warning(
        "Could not import growatt_MAX_input. MAX series functionality might be limited."
    )

try:
    from .register_maps.growatt_TLXH_min_input import (
        REG_INPUT_TLXH_MIN_MAP as MAP_TLXH_MIN,
    )
    from .register_maps.growatt_TLXH_min_input import (
        REG_INPUT_TLXH_MIN_BAT_MAP as MAP_TLXH_MIN_BAT,
    )
    from .register_maps.growatt_TLXH_min_input import (
        REG_INPUT_TLXH_MIN_BAT_BDC_MAP as MAP_TLXH_MIN_BAT_BDC,
    )
    from .register_maps.growatt_TLXH_min_input import (
        REG_INPUT_APX_BDC_MAP as MAP_TLXH_MIN_APX_BDC,
    )
except ImportError:
    MAP_TLXH_MIN = {}
    MAP_TLXH_MIN_BAT = {}
    MAP_TLXH_MIN_BAT_BDC = {}
    MAP_TLXH_MIN_APX_BDC = {}
    logging.warning(
        "Could not import growatt_TLXH_min_input. TL-XH MIN functionality might be limited."
    )

# 4. Storage / Hybrid Series MIX Type (Input Registers 0-124, 1000-1124)
try:
    from .register_maps.growatt_storage_mix_input import REG_INPUT_MIX_MAP as MAP_MIX
    from .register_maps.growatt_storage_mix_input import (
        REG_INPUT_MIX_H_MAP as MAP_MIX_H,
    )
except ImportError:
    MAP_MIX = {}
    MAP_MIX_H = {}
    logging.warning(
        "Could not import growatt_storage_mix_input. Storage MIX functionality might be limited."
    )

# 5. Storage / Hybrid Series SPA Type (Input Registers 1000-1124, 1125-1249, 2000-2124)
try:
    from .register_maps.growatt_storage_spa_input import REG_INPUT_SPA_MAP as MAP_SPA
    from .register_maps.growatt_storage_spa_input import (
        REG_INPUT_SPA_EXT_BAT_MAP as MAP_SPA_EXT_BAT,
    )
    from .register_maps.growatt_storage_spa_input import (
        REG_INPUT_SPA_AC_GRID_MAP as MAP_SPA_AC_GRID,
    )
except ImportError:
    MAP_SPA = {}
    MAP_SPA_EXT_BAT = {}
    MAP_SPA_AC_GRID = {}
    logging.warning(
        "Could not import growatt_storage_spa_input. Storage SPA functionality might be limited."
    )

# 6. Storage / Hybrid Series SPH Type (Input Registers 0-124, 1000-1124, 1125-1249)
try:
    from .register_maps.growatt_storage_sph_input import REG_INPUT_SPH_MAP as MAP_SPH
    from .register_maps.growatt_storage_sph_input import (
        REG_INPUT_SPH_STORAGE_MAP as MAP_SPH_STORAGE,
    )
    from .register_maps.growatt_storage_sph_input import (
        REG_INPUT_SPH_EXT_SYS_MAP as MAP_SPH_EXT_SYS,
    )
except ImportError:
    MAP_SPH = {}
    MAP_SPH_STORAGE = {}
    MAP_SPH_EXT_SYS = {}
    logging.warning(
        "Could not import growatt_storage_sph_input. Storage SPH functionality might be limited."
    )

# 7. Smart Meter Input Registers (EASTRON, CHINT)
try:
    from .register_maps.growatt_meter_input import REG_METER_EASTRON_MAP as MAP_EASTRON
    from .register_maps.growatt_meter_input import (
        REG_METER_EASTRON_EXT_MAP as MAP_EASTRON_EXT,
    )
    from .register_maps.growatt_meter_input import REG_METER_CHINT_MAP as MAP_CHINT
    from .register_maps.growatt_meter_input import (
        REG_METER_CHINT_ENERGY_MAP as MAP_CHINT_ENERGY,
    )
except ImportError:
    MAP_EASTRON = {}
    MAP_EASTRON_EXT = {}
    MAP_CHINT = {}
    MAP_CHINT_ENERGY = {}
    logging.warning(
        "Could not import growatt_meter_input. Smart Meter functionality might be limited."
    )

# 8. MOD TL3-XH Input Registers
try:
    from .register_maps.growatt_MOD_TL3_XH_input import (
        REG_INPUT_MOD_TL3_XH_MAP as MAP_MOD_TL3_XH,
    )
    from .register_maps.growatt_MOD_TL3_XH_input import (
        REG_INPUT_MOD_TL3_XH_BAT_MAP as MAP_MOD_TL3_XH_BAT,
    )
except ImportError:
    MAP_MOD_TL3_XH = {}
    MAP_MOD_TL3_XH_BAT = {}
    logging.warning(
        "Could not import growatt_MOD_TL3_XH_input. MOD TL3-XH functionality might be limited."
    )

# 9. VPP Input Registers
try:
    from .register_maps.growatt_vpp_input import (
        REG_INPUT_VPP_31000_MAP,
        REG_INPUT_VPP_31100_MAP,
        REG_INPUT_VPP_31200_MAP,
    )
except ImportError:
    REG_INPUT_VPP_31000_MAP = {}
    REG_INPUT_VPP_31100_MAP = {}
    REG_INPUT_VPP_31200_MAP = {}
    logging.warning("Could not import growatt_vpp_input.")

# Holding Registers
try:
    from .register_maps.growatt_MOD_TL3_XH_holding import (
        REG_HOLDING_MOD_TL3_XH_MAP,
        REG_HOLDING_MOD_TL3_XH_WRITE_MAP,
        REG_HOLDING_MOD_TL3_XH_WRITE_LIMITS,
    )
    from .register_maps.growatt_MOD_TL3_XH_holding import (
        REG_HOLDING_MOD_TL3_XH_ADVANCED_SETTINGS_MAP,
    )
except ImportError:
    REG_HOLDING_MOD_TL3_XH_MAP = {}
    REG_HOLDING_MOD_TL3_XH_ADVANCED_SETTINGS_MAP = {}
    REG_HOLDING_MOD_TL3_XH_WRITE_MAP = {}
    REG_HOLDING_MOD_TL3_XH_WRITE_LIMITS = {}
    logging.warning(
        "Could not import growatt_MOD_TL3_XH_holding. Holding register functionality might be limited."
    )

try:
    from .register_maps.growatt_vpp_holding import (
        REG_HOLDING_VPP_30000_MAP,
        REG_HOLDING_VPP_30100_MAP,
        REG_HOLDING_VPP_30200_MAP,
        REG_HOLDING_VPP_30400_MAP,
        REG_HOLDING_VPP_WRITE_MAP,
        REG_HOLDING_VPP_WRITE_LIMITS,
    )
except ImportError:
    REG_HOLDING_VPP_30000_MAP = {}
    REG_HOLDING_VPP_30100_MAP = {}
    REG_HOLDING_VPP_30200_MAP = {}
    REG_HOLDING_VPP_30400_MAP = {}
    REG_HOLDING_VPP_WRITE_MAP = {}
    REG_HOLDING_VPP_WRITE_LIMITS = {}
    logging.warning("Could not import growatt_vpp_holding.")

try:
    from .register_maps.growatt_TL3X_holding import (
        REG_HOLDING_TL3X_MAP,
        REG_HOLDING_TL3X_ADVANCED_SETTINGS_MAP,
    )
except ImportError:
    REG_HOLDING_TL3X_MAP = {}
    REG_HOLDING_TL3X_ADVANCED_SETTINGS_MAP = {}
    logging.warning("Could not import growatt_TL3X_holding.")

try:
    from .register_maps.growatt_MAX_holding import REG_HOLDING_MAX_MAP
    from .register_maps.growatt_MAX_holding import REG_HOLDING_MAX_MAP_EXTENDED
except ImportError:
    REG_HOLDING_MAX_MAP = {}
    REG_HOLDING_MAX_MAP_EXTENDED = {}
    logging.warning("Could not import growatt_MAX_holding.")

try:
    from .register_maps.growatt_TLXH_min_holding import REG_HOLDING_TLXH_MIN_MAP
    from .register_maps.growatt_TLXH_min_holding import REG_HOLDING_TLXH_MIN_BAT_MAP
    from .register_maps.growatt_TLXH_min_holding import REG_HOLDING_TLXH_US_MAP
    from .register_maps.growatt_TLXH_min_holding import REG_HOLDING_TLXH_EXTENDED_MAP
except ImportError:
    REG_HOLDING_TLXH_MIN_MAP = {}
    REG_HOLDING_TLXH_MIN_BAT_MAP = {}
    REG_HOLDING_TLXH_US_MAP = {}
    REG_HOLDING_TLXH_EXTENDED_MAP = {}
    logging.warning("Could not import growatt_TLXH_min_holding.")

try:
    from .register_maps.growatt_storage_mix_holding import REG_HOLDING_MIX_MAP
    from .register_maps.growatt_storage_mix_holding import REG_HOLDING_MIX_STORAGE_MAP
except ImportError:
    REG_HOLDING_MIX_MAP = {}
    REG_HOLDING_MIX_STORAGE_MAP = {}
    logging.warning("Could not import growatt_storage_mix_holding.")

try:
    from .register_maps.growatt_storage_spa_holding import REG_HOLDING_SPA_MAP
    from .register_maps.growatt_storage_spa_holding import (
        REG_HOLDING_SPA_STRAT_CHRG_MAP,
    )
except ImportError:
    REG_HOLDING_SPA_MAP = {}
    REG_HOLDING_SPA_STRAT_CHRG_MAP = {}
    logging.warning("Could not import growatt_storage_spa_holding.")

try:
    from .register_maps.growatt_storage_sph_holding import REG_HOLDING_SPH_MAP
    from .register_maps.growatt_storage_sph_holding import REG_HOLDING_SPH_H_BAT_MAP
except ImportError:
    REG_HOLDING_SPH_MAP = {}
    REG_HOLDING_SPH_H_BAT_MAP = {}
    logging.warning("Could not import growatt_storage_sph_holding.")


# --- Constants & Lookups ---

STATE_CODES = {0: "Waiting", 1: "Normal", 3: "Fault", 4: "Flash"}

VPP_STATE_CODES = {
    0: "Standby",
    1: "Self-test",
    2: "Reserved",
    3: "Fault",
    4: "Upgrade",
    5: "PV Online & Battery Offline",
    6: "Battery Online & PV Online",
    7: "Off-Grid (PV & Battery)",
    8: "Off-Grid (Battery Only)",
    9: "Bypass",
}

VPP_BATTERY_STATUS_CODES = {
    0: "Standby",
    1: "Disconnected",
    2: "Charging",
    3: "Discharging",
    4: "Fault",
    5: "Upgrade",
}

INVERTER_RUN_STATES = {
    0: "Waiting module",
    1: "Self-test mode",
    2: "Reserved",
    3: "SysFault module",
    4: "Flash module",
    5: "PVBATOnline module",
    6: "BatOnline module",
    7: "PVOfflineMode",
    8: "BatOfflineMode",
}

INVERTER_WEB_PAGE_STATUS = {
    0: "StandbyStatus",
    1: "NormalStatus",
    3: "FaultStatus",
    4: "FlashStatus",
}

DERATING_MODE = {
    0: "No Derating",
    1: "PV",
    2: "Temperature",
    3: "Vac",
    4: "Fac",
    5: "Tboost",
    6: "Tinv",
    7: "Control",
    8: "*LoadSpeed",
    9: "*OverBackByTime",
}

ERROR_CODES = {
    0: "None",
    24: "Auto Test Failed",
    25: "No AC Connection",
    26: "PV Isolation Low",
    27: "Residual Current High",
    28: "DC Current High",
    29: "PV Voltage High",
    30: "AC Voltage Outrange",
    31: "AC Freq Outrange",
    32: "Module Hot",
    # Add more specific error codes here if needed
}

# Fallback for generic error codes (e.g., Error 100)
for i in range(1, 24):
    if i not in ERROR_CODES:
        ERROR_CODES[i] = f"Error Code: {99 + i}"


def parse_inverter_status(value):
    """
    Parses the 16-bit value from InverterStatus register (3000)
    into Status (Lower 8 Bits) and Mode (Higher 8 Bits).
    :param value: The raw integer value read from register 3000
    :return: A tuple (status, mode)
    """
    # Lower 8 Bits: Machine Status (e.g., 0=Standby, 1=Normal, 3=Fault)
    # 0xFF is 11111111 in binary. The AND operation masks out the upper bits.
    status = value & 0xFF
    # Higher 8 Bits: Run Mode (e.g., 5=PVBATOnline, 6=BatOnline)
    # Shift right by 8 bits to move the high byte to the low position, then mask.
    mode = (value >> 8) & 0xFF
    return status, mode


def _is_live_zeroable_key(key: str) -> bool:
    """
    Returns True for instantaneous electrical measurement keys (W/VA/var/V/A/Hz/%)
    that should be zeroed when an inverter enters night/sleep mode.
    Cumulative/daily energy counters, work time, SOC/SOH, battery voltage,
    temperatures, and status/metadata fields are preserved.
    """
    key_upper = key.upper()

    if key_upper in ("TOTALPOWERTOUSER", "TOTALPOWERTOGRID"):
        return False

    excluded_substrings = (
        "ENERGY",
        "TODAY",
        "DAILY",
        "CUMULATIVE",
        "TIME",
        "SOC",
        "SOH",
        "TEMP",
        "PRIORITY",
        "PACK",
        "PROTECT",
        "CAPACITY",
        "FCC",
        "CYCLE",
        "COUNT",
        "TYPE",
        "STATUS",
        "MODE",
        "FAULT",
        "WARN",
        "DERATING",
        "CODE",
        "TEXT",
        "ISO",
        "IPF",
        "VBAT",
        "BATTERYVOLTAGE",
    )
    if any(x in key_upper for x in excluded_substrings):
        return False

    if key_upper.startswith("E") and not key_upper.startswith("EPS_"):
        return False

    if key_upper.startswith(("P", "QAC", "SAC", "V", "I", "F", "EPS_")):
        return True

    return any(
        x in key_upper
        for x in ("POWER", "VOLT", "CURRENT", "FREQ", "LOADPERCENT", "REALOPPERCENT")
    )


class Growatt:
    """
    Main class to control and read data from Growatt Inverters via Modbus RTU.
    """

    def __init__(
        self, client, name, unit, model, log=None, request_delay=0.0, write_cooldown=5.0
    ):
        """
        Initialize the inverter object.

        :param client: Pymodbus Client object (Serial or TCP)
        :param name: Name of the inverter (for logging)
        :param unit: Modbus Unit ID (Slave / Device Address)
        :param model: Model variant, e.g., "TL-XH", "MOD-XH", or "VPP"
        :param log: Optional logger (if None, a default logger will be created)
        :param request_delay: Optional delay in seconds after each register block read (e.g. 0.5s for ShineWiFi-X TCP)
        :param write_cooldown: Minimum seconds between repeated writes to the same register (0 to disable)
        """
        self.client = client
        self.name = name
        self.unit = unit
        self.model = model
        self.request_delay = request_delay
        self.write_cooldown = max(0.0, float(write_cooldown))
        self._last_writes = {}
        self.offline_counter = 0
        self.is_sleeping = False
        self.last_data = {}
        self.log = log or logging.getLogger(f"Growatt_{name}")

    def _record_offline(self, start_reg, err):
        """Tracks consecutive failed register reads and enters night/sleep mode after 5 failures."""
        self.offline_counter += 1
        if self.offline_counter < 5:
            self.log.warning(
                f"{self.name}: Modbus Error reading block {start_reg} (Attempt {self.offline_counter}/5): {err}"
            )
        elif self.offline_counter == 5:
            self.is_sleeping = True
            self.log.info(
                f"{self.name}: Inverter seems to be offline (Night Mode). Suppressing further errors."
            )
        else:
            self.log.debug(f"{self.name}: Inverter still sleeping... ({err})")

    def get_sleeping_data(self):
        """
        Builds a sleep-state snapshot from the last valid live poll by zeroing
        instantaneous electrical readings while keeping energy totals, work time,
        battery state, and temperatures intact.
        Returns {} if no valid poll has been recorded yet (e.g. restart at night).
        """
        if not self.last_data:
            return {}

        sleep_data = self.last_data.copy()
        for key, value in sleep_data.items():
            if _is_live_zeroable_key(key):
                if isinstance(value, int) and not isinstance(value, bool):
                    sleep_data[key] = 0
                else:
                    sleep_data[key] = 0.0

        sleep_data["InverterStatus"] = 0
        if "StatusText" in sleep_data:
            sleep_data["StatusText"] = "Offline/Sleeping"
        if "StatusVal" in sleep_data:
            sleep_data["StatusVal"] = "Offline/Sleeping"
        if "StatusMode" in sleep_data:
            sleep_data["StatusMode"] = "Offline/Sleeping"
        if "FaultCode" in sleep_data:
            sleep_data["FaultCode"] = 0
        if "FaultText" in sleep_data:
            sleep_data["FaultText"] = "None"
        if "DeratingMode" in sleep_data:
            sleep_data["DeratingMode"] = 0
        if "DeratingText" in sleep_data:
            sleep_data["DeratingText"] = "No Derating"

        return sleep_data

    def _call_modbus(self, method, **kwargs):
        """
        Calls a pymodbus client method using 'device_id' (pymodbus >= 3.10)
        with automatic fallback to 'slave' (pymodbus 3.5 - 3.9).
        """
        try:
            return method(**kwargs, device_id=self.unit)
        except TypeError:
            return method(**kwargs, slave=self.unit)

    def read_settings(self):
        """
        reads the Holding Registers (settings/info, serial number, etc.).
        This method should be called less frequently than update().
        """
        data = {}
        # --- Logic for MOD TL3-XH Series ---
        if self.model == "MOD-XH" and REG_HOLDING_MOD_TL3_XH_MAP:
            self.log.info("Reading Holding Registers for MOD-XH...")
            # Block 1: Basic Settings (0-124)
            # is_input_reg=False to read holding registers (Function Code 03)
            block1 = self._read_block(
                0, 100, REG_HOLDING_MOD_TL3_XH_MAP, is_input_reg=False
            )
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: Advanced Settings (3000-3124)
            block2 = self._read_block(
                3000,
                100,
                REG_HOLDING_MOD_TL3_XH_ADVANCED_SETTINGS_MAP,
                is_input_reg=False,
            )
            if block2:
                data.update(block2)
        # --- Logic for MAX Series ---
        elif self.model == "MAX" and REG_HOLDING_MAX_MAP:
            self.log.info(f"Reading Holding Registers for {self.name} (MAX)...")

            # Block 1: 0-99 (Basic settings)
            block1 = self._read_block(0, 100, REG_HOLDING_MAX_MAP, is_input_reg=False)
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: 125-249 (Advanced settings)
            block2 = self._read_block(
                125, 125, REG_HOLDING_MAX_MAP_EXTENDED, is_input_reg=False
            )
            if block2:
                data.update(block2)
        # --- Logic for TL3X / Legacy Series ---
        elif self.model == "TL3X" and REG_HOLDING_TL3X_MAP:
            self.log.info(f"Reading Holding Registers for {self.name} (TL3X)...")

            # Block 1: Basic Settings (0-99)
            block1 = self._read_block(0, 100, REG_HOLDING_TL3X_MAP, is_input_reg=False)
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: Advanced Parameters (125-249)
            block2 = self._read_block(
                125, 125, REG_HOLDING_TL3X_ADVANCED_SETTINGS_MAP, is_input_reg=False
            )
            if block2:
                data.update(block2)
        # --- Logic for TL-XH / MIN Series ---
        elif (
            self.model in ("TL-XH", "TL-XH-MIN", "TL-XH_MIN")
            and REG_HOLDING_TLXH_MIN_MAP
        ):
            self.log.info(f"Reading Holding Registers for {self.name} (TL-XH/MIN)...")

            # Block 1: Basic (0-100)
            block1 = self._read_block(
                0, 100, REG_HOLDING_TLXH_MIN_MAP, is_input_reg=False
            )
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: Advanced & Time (3000-3100)
            block2 = self._read_block(
                3000, 100, REG_HOLDING_TLXH_MIN_BAT_MAP, is_input_reg=False
            )
            if block2:
                data.update(block2)

            # Block 3: Extended/US (3125-3225)
            block3 = self._read_block(
                3125, 100, REG_HOLDING_TLXH_US_MAP, is_input_reg=False
            )
            if block3:
                data.update(block3)

            # Block 4: Dry Contact & Backup Box (3250-3374)
            if REG_HOLDING_TLXH_EXTENDED_MAP:
                # Only read if the extended map is defined
                # read 125 registers starting from 3250
                block4 = self._read_block(
                    3250, 125, REG_HOLDING_TLXH_EXTENDED_MAP, is_input_reg=False
                )
                if block4:
                    data.update(block4)
        # --- Logic for MIX (SPH/Hybrid) Series ---
        elif self.model == "MIX" and REG_HOLDING_MIX_MAP:
            self.log.info(f"Reading Holding Registers for {self.name} (MIX)...")

            # Block 1: Basic Inverter Settings (0-100)
            block1 = self._read_block(0, 100, REG_HOLDING_MIX_MAP, is_input_reg=False)
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: Storage & Strategy Settings (1000-1100)
            block2 = self._read_block(
                1000, 100, REG_HOLDING_MIX_STORAGE_MAP, is_input_reg=False
            )
            if block2:
                data.update(block2)

        # --- Logic for SPA (AC-Coupled Storage) ---
        elif self.model == "SPA" and REG_HOLDING_SPA_MAP:
            self.log.info(f"Reading Holding Registers for {self.name} (SPA)...")

            # Block 1: Basic Settings (0-100)
            block1 = self._read_block(0, 100, REG_HOLDING_SPA_MAP, is_input_reg=False)
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: Storage Strategy (1000-1100)
            block2 = self._read_block(
                1000, 100, REG_HOLDING_SPA_STRAT_CHRG_MAP, is_input_reg=False
            )
            if block2:
                data.update(block2)

        # --- Logic for SPH (Hybrid Storage) ---
        elif self.model == "SPH" and REG_HOLDING_SPH_MAP:
            self.log.info(f"Reading Holding Registers for {self.name} (SPH)...")

            # Block 1: Basic Settings (0-100)
            block1 = self._read_block(0, 100, REG_HOLDING_SPH_MAP, is_input_reg=False)
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            # Block 2: Hybrid Strategy (1000-1100)
            block2 = self._read_block(
                1000, 100, REG_HOLDING_SPH_H_BAT_MAP, is_input_reg=False
            )
            if block2:
                data.update(block2)

        # --- Logic for VPP Protocol ---
        elif self.model == "VPP" and REG_HOLDING_VPP_30000_MAP:
            self.log.info(f"Reading Holding Registers for {self.name} (VPP)...")

            block1 = self._read_block(
                30000, 100, REG_HOLDING_VPP_30000_MAP, is_input_reg=False
            )
            if block1 is None or self.is_sleeping:
                return {}
            data.update(block1)

            block2 = self._read_block(
                30100, 100, REG_HOLDING_VPP_30100_MAP, is_input_reg=False
            )
            if block2:
                data.update(block2)

            block3 = self._read_block(
                30200, 100, REG_HOLDING_VPP_30200_MAP, is_input_reg=False
            )
            if block3:
                data.update(block3)

            block4 = self._read_block(
                30400, 100, REG_HOLDING_VPP_30400_MAP, is_input_reg=False
            )
            if block4:
                data.update(block4)

        return data

    def _read_block(self, start_reg, length, map_ref, is_input_reg=True):
        """
        Reads a contiguous block of registers and parses them using the provided map.
        :param start_reg: Start address of the block
        :param length: Number of registers to read
        :param map_ref: The dictionary containing the register definitions
        :param is_input_reg: True for Input Registers (04), False for Holding Registers (03)
        :return: Dictionary of parsed data or None on error
        """
        try:
            # Reconnect automatically if the connection (e.g., Modbus TCP socket) dropped
            if hasattr(self.client, "connected") and not self.client.connected:
                self.client.connect()
                if self.request_delay > 0:
                    time.sleep(self.request_delay)

            if is_input_reg:
                rr = self._call_modbus(
                    self.client.read_input_registers,
                    address=start_reg,
                    count=length,
                )
            else:
                rr = self._call_modbus(
                    self.client.read_holding_registers,
                    address=start_reg,
                    count=length,
                )

            # Give gateways / ShineWiFi-X sticks breathing room between block requests
            if self.request_delay > 0:
                time.sleep(self.request_delay)

            if _is_modbus_error(rr):
                self._record_offline(start_reg, rr)
                return None
            if self.offline_counter > 0:
                self.log.info(
                    f"{self.name}: Inverter is back ONLINE after {self.offline_counter} failed cycles."
                )
            self.offline_counter = 0
            self.is_sleeping = False
            # Parse raw data using the register map
            return self._parse_registers(rr, start_reg, map_ref)
        except ModbusException as e:
            self._record_offline(start_reg, e)
            return None
        except Exception as e:
            was_sleeping = self.is_sleeping
            self._record_offline(start_reg, e)
            if not was_sleeping:
                self.log.warning(
                    f"Connection hiccup reading block {start_reg}: {e} -> Resetting connection..."
                )
                try:
                    self.client.close()
                    time.sleep(1.0)
                    self.client.connect()
                except Exception:
                    pass
            return None

    def _parse_registers(self, row, base_index, reg_map):
        """
        Generic Parser: Converts raw register data into readable values based on the map.
        Handles data types (uint, int, uint32, ascii) and scaling.
        """
        results = {}
        # Ensure we have valid register data
        if not hasattr(row, "registers") or not row.registers:
            return results

        for name, (offset, length, scale, dtype) in reg_map.items():
            # Support both 0-based block-relative offsets and absolute addresses >= base_index
            effective_offset = offset
            if (
                effective_offset + length > len(row.registers)
                and base_index > 0
                and effective_offset >= base_index
            ):
                effective_offset = effective_offset - base_index

            # Safety check: Is the defined register inside the read block?
            if effective_offset + length > len(row.registers):
                self.log.error(
                    f"Register {name} (offset {offset}, length {length}) out of range in read block."
                )
                continue
            # Extract specific registers for this value
            regs = row.registers[effective_offset : effective_offset + length]
            val = 0
            # --- Type Conversion ---
            if dtype == "ascii":
                try:
                    # Pack as Big-Endian uint16 and decode to ASCII
                    byte_data = b"".join(struct.pack(">H", r) for r in regs)
                    # Remove null bytes and whitespace
                    val = (
                        byte_data.decode("ascii", errors="ignore").strip("\x00").strip()
                    )
                except Exception:
                    val = str(regs)  # Fallback

            elif dtype == "uint32":
                # 32-Bit Unsigned (Big-Endian: High Word First)
                val = (regs[0] << 16) + regs[1]
                if scale == 1:
                    val = int(val)
                else:
                    val = round(float(val) / scale, 2)
            elif dtype == "uint":
                val = regs[0]
                if scale == 1:
                    val = int(val)
                else:
                    val = round(float(val) / scale, 4)

            elif dtype == "int32":
                # 32-Bit Signed (High Word First)
                val = (regs[0] << 16) + regs[1]
                # Handle Two's Complement for negative values
                if val > 0x7FFFFFFF:
                    val -= 0x100000000
                if scale == 1:
                    val = int(val)
                else:
                    val = round(float(val) / scale, 2)

            elif dtype == "int":
                # 16-Bit Signed
                val = regs[0]
                # Handle Two's Complement
                if val > 0x7FFF:
                    val -= 0x10000
                if scale == 1:
                    val = int(val)
                else:
                    val = round(float(val) / scale, 2)
            elif dtype == "float":
                # 32-Bit Float (2 Registers, Big Endian)
                try:
                    # pymodbus returns registers as list of int [HighWord, LowWord]
                    # We pack them into binary data and unpack as float
                    raw = struct.pack(">HH", regs[0], regs[1])
                    val = struct.unpack(">f", raw)[0]
                    if not math.isfinite(val):
                        val = 0.0
                    else:
                        val = round(val, 4)  # Optional: rounding
                except Exception:
                    val = 0.0
            else:
                # Default "uint" (16-Bit Unsigned)
                val = regs[0]
            results[name] = val

        return results

    def _process_logic(self, data):
        """
        Post-processing logic:
        - Split status bits
        - Map error codes to text
        - Calculate derived values if needed
        """
        # 1. Split / Map Inverter Status
        if "InverterStatus" in data and self.model in ("TL-XH", "MOD-XH"):
            # Low Byte = Status, High Byte = Run Mode
            self.log.debug("inverter status processing")
            raw = int(data["InverterStatus"])
            status = raw & 0xFF
            mode = (raw >> 8) & 0xFF
            data["StatusVal"] = INVERTER_WEB_PAGE_STATUS.get(
                status, f"Unknown ({status})"
            )

            if mode == 0 and status == 1:
                data["StatusMode"] = "Normal (Battery Idle)"
            else:
                data["StatusMode"] = INVERTER_RUN_STATES.get(mode, f"Unknown ({mode})")
        elif "InverterStatus" in data and self.model == "VPP":
            status = int(data["InverterStatus"])
            data["StatusText"] = VPP_STATE_CODES.get(status, f"Unknown({status})")
            if "BatteryWorkingStatus" in data:
                bat_status = int(data["BatteryWorkingStatus"])
                data["BatteryStatusText"] = VPP_BATTERY_STATUS_CODES.get(
                    bat_status, f"Unknown({bat_status})"
                )
        elif "InverterStatus" in data:
            status = int(data["InverterStatus"])
            data["StatusText"] = STATE_CODES.get(status, f"Unknown({status})")

        # 2. Map Fault Codes to Text
        if "FaultCode" in data:
            code = int(data["FaultCode"])
            data["FaultText"] = ERROR_CODES.get(code, f"Error {code}")

        # 3. Map Derating Mode to Text
        if "DeratingMode" in data:
            code = int(data["DeratingMode"])
            data["DeratingText"] = DERATING_MODE.get(code, "Unknown")

        # 4. Calculate household consumption when ActivePower and MeterPower are available
        if "ActivePower" in data and "MeterPower" in data:
            data["PacToLocalLoad"] = round(
                max(0.0, float(data["ActivePower"]) + float(data["MeterPower"])), 2
            )

        return data

    def update(self):
        """
        Main method to read data.
        Selects the appropriate register blocks based on the initialized 'model'.
        """
        data = {}
        # --- Logic for TL-XH Series (Battery Ready) ---
        if self.model in ("TL-XH", "TL_X", "TL-X") and MAP_TLXH_3000:
            # Block 1: Inverter Data (3000-3124) -> 125 Registers
            block1 = self._read_block(3000, 125, MAP_TLXH_3000, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            if self.model == "TL-XH":
                # Block 2: Battery Data (3125-3249) -> 125 Registers
                # Reads Battery/BMS data specifically for XH series
                block2 = self._read_block(
                    3125, 125, MAP_TLXH_3000_BAT, is_input_reg=True
                )
                if block2:
                    data.update(block2)
        # --- Logic for TL3X / Legacy Series ---
        elif self.model == "TL3X" and MAP_TL3X_0:
            # Block 1: Basic Data (0-124)
            block1 = self._read_block(0, 125, MAP_TL3X_0, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            # Block 2: String & PID Data (125-249)
            block2 = self._read_block(125, 125, MAP_TL3X_125, is_input_reg=True)
            if block2:
                data.update(block2)
        # --- Logic for MAX 1500V、MAX-X LV Series ---
        elif self.model == "MAX" and MAP_MAX:
            # Block 1: Basic Data (0-124)
            block1 = self._read_block(0, 125, MAP_MAX, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            # Block 2: String & PID Data (125-249)
            block2 = self._read_block(125, 125, MAP_MAX_STRING, is_input_reg=True)
            if block2:
                data.update(block2)
            # Block 3: Extended Data (875-999)
            block3 = self._read_block(875, 125, MAP_MAX_DATA, is_input_reg=True)
            if block3:
                data.update(block3)
        # --- Logic for TL-XH MIN Series ---
        elif (
            self.model in ("TL-XH-MIN", "TL-XH_MIN", "TL_X_MIN", "TL-X-MIN")
            and MAP_TLXH_MIN
        ):
            # Block 1: Inverter Data (3000-3124) -> 125 Registers
            block1 = self._read_block(3000, 125, MAP_TLXH_MIN, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            if self.model in ("TL-XH-MIN", "TL-XH_MIN"):
                # Block 2: Battery Data (3125-3249) -> 125 Registers
                block2 = self._read_block(
                    3125, 125, MAP_TLXH_MIN_BAT, is_input_reg=True
                )
                if block2:
                    data.update(block2)
                # Block 3: Extended Battery Data (3250-3374) -> 125 Registers
                block3 = self._read_block(
                    3250, 125, MAP_TLXH_MIN_BAT_BDC, is_input_reg=True
                )
                if block3:
                    data.update(block3)
                # Block 4: APX BDC Diagnostics (4000-4125)
                if MAP_TLXH_MIN_APX_BDC:
                    block4 = self._read_block(
                        4000, 125, MAP_TLXH_MIN_APX_BDC, is_input_reg=True
                    )
                    if block4:
                        data.update(block4)
        # --- Logic for Storage / Hybrid MIX Series ---
        elif self.model == "MIX" and MAP_MIX:
            # Block 1: Basic Inverter Data (0-124)
            block1 = self._read_block(0, 125, MAP_MIX, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            # Block 2: Storage / Hybrid Data (1000-1124)
            block2 = self._read_block(1000, 125, MAP_MIX_H, is_input_reg=True)
            if block2:
                data.update(block2)
        # --- Logic for Storage / Hybrid SPA Series ---
        elif self.model == "SPA" and MAP_SPA:
            # Block 1: Storage / Hybrid Data (1000-1124)
            block1 = self._read_block(1000, 125, MAP_SPA, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            # Block 2: Extended Battery Info (1125-1249)
            block2 = self._read_block(1125, 125, MAP_SPA_EXT_BAT, is_input_reg=True)
            if block2:
                data.update(block2)
            # Block 3: SPA Specific AC/Grid Data (2000-2124)
            block3 = self._read_block(2000, 125, MAP_SPA_AC_GRID, is_input_reg=True)
            if block3:
                data.update(block3)
        # --- Logic for Storage / Hybrid SPH Series ---
        elif self.model == "SPH" and MAP_SPH:
            # Block 1: Basic Inverter Data (0-124)
            block1 = self._read_block(0, 125, MAP_SPH, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            # Block 2: Storage / Hybrid Data (1000-1124)
            block2 = self._read_block(1000, 125, MAP_SPH_STORAGE, is_input_reg=True)
            if block2:
                data.update(block2)
            # Block 3: Extended Battery Info (1125-1249)
            block3 = self._read_block(1125, 125, MAP_SPH_EXT_SYS, is_input_reg=True)
            if block3:
                data.update(block3)
        # --- Logic for Smart Meters EASTRON / CHINT ---
        elif self.model == "EASTRON" and MAP_EASTRON:
            # Block 1: Meter Data (0-75)
            block1 = self._read_block(0, 76, MAP_EASTRON, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            if MAP_EASTRON_EXT:
                block2 = self._read_block(342, 2, MAP_EASTRON_EXT, is_input_reg=True)
                if block2:
                    data.update(block2)
        elif self.model == "CHINT" and MAP_CHINT:
            # Block 1: Meter Live Data (8192-8231)
            block1 = self._read_block(8192, 40, MAP_CHINT, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            if MAP_CHINT_ENERGY:
                block2 = self._read_block(
                    16384, 12, MAP_CHINT_ENERGY, is_input_reg=True
                )
                if block2:
                    data.update(block2)
        # --- Logic for MOD TL3-XH Series ---
        elif self.model == "MOD-XH" and MAP_MOD_TL3_XH:
            # Block 1: MOD TL3-XH Data (3000-3124)
            block1 = self._read_block(3000, 125, MAP_MOD_TL3_XH, is_input_reg=True)
            if block1 is None:
                return {}
            data.update(block1)
            # Block 2: Battery/BDC Data (3125-3249)
            block2 = self._read_block(3125, 125, MAP_MOD_TL3_XH_BAT, is_input_reg=True)
            if block2:
                data.update(block2)
        # --- Logic for VPP Protocol ---
        elif self.model == "VPP" and REG_INPUT_VPP_31000_MAP:
            block1 = self._read_block(
                31000, 100, REG_INPUT_VPP_31000_MAP, is_input_reg=True
            )
            if block1 is None:
                return {}
            data.update(block1)

            block2 = self._read_block(
                31100, 100, REG_INPUT_VPP_31100_MAP, is_input_reg=True
            )
            if block2:
                data.update(block2)

            block3 = self._read_block(
                31200, 100, REG_INPUT_VPP_31200_MAP, is_input_reg=True
            )
            if block3:
                data.update(block3)
        else:
            self.log.warning(f"No valid register map found for model: {self.model}")
            self.log.warning(self.get_supported_models_help())

        # Apply post-processing (Text mapping, bit splitting)
        if data:
            data = self._process_logic(data)
            self.last_data = data.copy()
        return data

    def get_supported_models_help(self):
        return """
        Supported Inverter Models (Protocol Shortcodes):
        ------------------------------------------------
        Use these codes to select the correct register map for your device:

        1. TL-XH
            - Description: Growatt TL-XH "Battery Ready" Series (High Voltage Battery).
            - Registers: 3000-3124 (Inverter), 3125-3249 (Battery/BDC).

        2. TL3X
            - Description: Standard TL-X / TL3-X / MIC / MIN / MAC PV-only inverters.
            - Registers: 0-124 (Basic), 125-249 (String/PID).

        3. MAX
            - Description: Commercial MAX 1500V / MAX-X LV Series.
            - Registers: 0-124, 125-249, 875-999 (High Power/Extra Strings).

        4. TL-XH-MIN
            - Description: MIN TL-XH (US/Global) Single Phase Hybrid.
            - Registers: 3000-3124, 3125-3249, 3250-3374 (Extended Battery).

        5. MIX
            - Description: SPH Series / MIX (Hybrid Storage).
            - Registers: 0-124 (Inverter), 1000-1124 (Storage/Energy Flow).

        6. SPA
            - Description: SPA Series (AC-Coupled Storage Retrofit).
            - Registers: 1000-1124, 1125-1249, 2000-2124 (AC Grid Data).

        7. SPH
            - Description: SPH 3000-6000 Hybrid Inverters.
            - Registers: 0-124, 1000-1124, 1125-1249 (Extended Info).
        8. EASTRON
            - Description: Smart Meter - EASTRON Series.
            - Registers: 0-49 (Meter Data).
        9. CHINT
            - Description: Smart Meter - CHINT Series.
            - Registers: 0-49 (Meter Data).
        10. MOD-XH
            - Description: Growatt MOD TL3-XH 3-Phase Battery Ready Hybrid Inverters.
            - Registers: 3000-3124 (Inverter), 3125-3249 (Battery/BDC).
        11. VPP
            - Description: Growatt VPP Communication Protocol V2.01.
            - Registers: 31000-31299 (Input), 30000-30499 (Holding).
        Usage Example:
        growatt-run -c growatt.cfg
        """

    def get_writable_commands(self):
        """
        Returns the set of holding register command names writable via MQTT for this model.
        """
        if self.model == "MOD-XH":
            return set(REG_HOLDING_MOD_TL3_XH_WRITE_MAP.keys())
        if self.model == "VPP":
            return set(REG_HOLDING_VPP_WRITE_MAP.keys())
        return set()

    def write_command(self, command: str, value: int, lock) -> bool:
        """
        Write a command to the inverter using Modbus.
        Validates command allowlist, integer type, and safe value bounds before writing.
        Encodes signed negative 16-bit values using two's complement.
        :param command: The command name to write (must be in write_map)
        :param value: The value to write to the command's register
        :param lock: A threading.Lock object to ensure thread-safe access
        :return: True if successful, False otherwise
        """
        if not isinstance(value, int) or isinstance(value, bool):
            self.log.error(
                f"{self.name}: Invalid value type for CMD '{command}': {value!r}"
            )
            return False

        if self.model == "MOD-XH":
            write_map = REG_HOLDING_MOD_TL3_XH_WRITE_MAP
            limits_map = REG_HOLDING_MOD_TL3_XH_WRITE_LIMITS
        elif self.model == "VPP":
            write_map = REG_HOLDING_VPP_WRITE_MAP
            limits_map = REG_HOLDING_VPP_WRITE_LIMITS
        else:
            self.log.error(
                f"Writing commands is not yet supported for model {self.model}"
            )
            return False

        if command not in write_map:
            self.log.error(f"Unknown command for inverter {self.name}: {command}")
            return False

        register = write_map[command]
        min_val, max_val, is_signed = limits_map.get(command, (0, 65535, False))
        if not (min_val <= value <= max_val):
            self.log.error(
                f"{self.name}: Value {value} for CMD '{command}' out of safe range [{min_val}, {max_val}]"
            )
            return False

        raw_value = (value & 0xFFFF) if (is_signed and value < 0) else value

        try:
            with lock:
                if self.write_cooldown > 0 and register in self._last_writes:
                    last_ts, _ = self._last_writes[register]
                    elapsed = time.monotonic() - last_ts
                    if elapsed < self.write_cooldown:
                        self.log.warning(
                            f"{self.name}: Throttling rapid write for CMD '{command}' "
                            f"(Reg {register}) — last write was {elapsed:.1f}s ago "
                            f"(cooldown {self.write_cooldown}s) to protect EEPROM."
                        )
                        return False
                if hasattr(self.client, "connected") and not self.client.connected:
                    self.client.connect()
                # Modbus Function Code 06 (Write Single Register)
                response = self._call_modbus(
                    self.client.write_register, address=register, value=raw_value
                )
                if not _is_modbus_error(response):
                    self._last_writes[register] = (time.monotonic(), value)
            if _is_modbus_error(response):
                self.log.error(
                    f"Modbus Write Error of CMD {command} (Reg {register}): {response}"
                )
                return False
            self.log.info(
                f"{self.name}: CMD '{command}' executed. Register {register} = {value}"
            )
            return True
        except Exception as e:
            self.log.error(f"Write exception {command}: {e}")
            return False

    def write_register(self, register, value):
        """
        Write a single holding register.
        :param register: Register address to write to (0-65535)
        :param value: Value to write (0-65535)
        :return: True if successful, False otherwise
        """
        if not isinstance(register, int) or isinstance(register, bool) or not (0 <= register <= 65535):
            self.log.error(f"{self.name}: Invalid register address: {register!r}")
            return False
        if not isinstance(value, int) or isinstance(value, bool) or not (0 <= value <= 65535):
            self.log.error(f"{self.name}: Invalid register value for {register}: {value!r}")
            return False

        try:
            # Function Code 06 (Write Single Register)
            response = self._call_modbus(
                self.client.write_register, address=register, value=value
            )
            if _is_modbus_error(response):
                self.log.error(f"Error writing {register}: {response}")
                return False
            self.log.info(f"Write success: Register {register} = {value}")
            return True
        except Exception as e:
            self.log.error(f"exception writing {register}: {e}")
            return False
