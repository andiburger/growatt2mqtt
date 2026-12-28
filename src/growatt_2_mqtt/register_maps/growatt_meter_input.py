#!/usr/bin/env python3
"""
growatt_meter_input.py

Modbus Input Register Map for Growatt Smart Meters (Three Phase).
Supports Eastron SDM630 (Standard Growatt TPM) and Chint DTSU666.

Note regarding Parsing:
- Eastron SDM630 uses FLOAT32 (2 registers per value).
- Chint DTSU666 uses FLOAT32 (2 registers per value).
- You must ensure your parser handles 'float' type (IEEE 754).

Tuple structure:
(Offset from base index, Length in registers, Scaling factor, Type)
"""

# =================================================================
# MAP 1: Eastron SDM630 (Most common Growatt TPM)
# Base Address usually 0 (some docs say 30001 -> 0)
# =================================================================
REG_METER_EASTRON_MAP = {
    # --- Voltage ---
    "Voltage_L1": (0, 2, 1, "float"),
    "Voltage_L2": (2, 2, 1, "float"),
    "Voltage_L3": (4, 2, 1, "float"),

    # --- Current ---
    "Current_L1": (6, 2, 1, "float"),
    "Current_L2": (8, 2, 1, "float"),
    "Current_L3": (10, 2, 1, "float"),

    # --- Active Power (Watt) ---
    "Power_L1": (12, 2, 1, "float"),
    "Power_L2": (14, 2, 1, "float"),
    "Power_L3": (16, 2, 1, "float"),

    # --- Apparent Power (VA) ---
    "ApparentPower_L1": (18, 2, 1, "float"),
    "ApparentPower_L2": (20, 2, 1, "float"),
    "ApparentPower_L3": (22, 2, 1, "float"),

    # --- Reactive Power (Var) ---
    "ReactivePower_L1": (24, 2, 1, "float"),
    "ReactivePower_L2": (26, 2, 1, "float"),
    "ReactivePower_L3": (28, 2, 1, "float"),

    # --- Power Factor ---
    "PowerFactor_L1": (30, 2, 1, "float"),
    "PowerFactor_L2": (32, 2, 1, "float"),
    "PowerFactor_L3": (34, 2, 1, "float"),

    # --- Frequency ---
    "Frequency": (70, 2, 1, "float"),

    # --- Totals ---
    "TotalActivePower": (52, 2, 1, "float"),   # Positive = Import, Negative = Export? Check wiring.
    "TotalApparentPower": (56, 2, 1, "float"),
    "TotalReactivePower": (60, 2, 1, "float"),
    "TotalPowerFactor": (62, 2, 1, "float"),

    # --- Energy (kWh) ---
    "ImportActiveEnergy": (72, 2, 1, "float"),
    "ExportActiveEnergy": (74, 2, 1, "float"),
}

# Eastron SDM630 Extended Energy Block (Base Address 342)
REG_METER_EASTRON_EXT_MAP = {
    "TotalActiveEnergy": (0, 2, 1, "float"),  # 342-343: Import + Export
}


# =================================================================
# MAP 2: Chint DTSU666 (Alternative Meter)
# Block 1 Base Address: 0x2000 = 8192 decimal (offsets relative to 8192)
# =================================================================
REG_METER_CHINT_MAP = {
    # --- Voltage (8192-8197) ---
    "Voltage_L1": (0, 2, 1, "float"),  # 0x2000
    "Voltage_L2": (2, 2, 1, "float"),  # 0x2002
    "Voltage_L3": (4, 2, 1, "float"),  # 0x2004

    # --- Current (8202-8207) ---
    "Current_L1": (10, 2, 1, "float"),  # 0x200A
    "Current_L2": (12, 2, 1, "float"),  # 0x200C
    "Current_L3": (14, 2, 1, "float"),  # 0x200E

    # --- Active Power (Watt) (8212-8219) ---
    "TotalActivePower": (20, 2, 1, "float"),  # 0x2014
    "Power_L1": (22, 2, 1, "float"),  # 0x2016
    "Power_L2": (24, 2, 1, "float"),  # 0x2018
    "Power_L3": (26, 2, 1, "float"),  # 0x201A

    # --- Reactive Power (8220-8221) ---
    "TotalReactivePower": (28, 2, 1, "float"),  # 0x201C

    # --- Power Factor (8228-8229) ---
    "TotalPowerFactor": (36, 2, 1, "float"),  # 0x2024

    # --- Frequency (8230-8231) ---
    "Frequency": (38, 2, 1, "float"),  # 0x2026
}

# Block 2 Base Address: 0x4000 = 16384 decimal (offsets relative to 16384)
REG_METER_CHINT_ENERGY_MAP = {
    # Active Energy Import (Imp) (16384-16385)
    "ImportActiveEnergy": (0, 2, 1, "float"),  # 0x4000
    # Active Energy Export (Exp) (16394-16395)
    "ExportActiveEnergy": (10, 2, 1, "float"),  # 0x400A
}