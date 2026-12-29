#!/usr/bin/env python3
import logging
import threading
import time
import math
import argparse

from pymodbus.server import StartSerialServer
from pymodbus.datastore import ModbusServerContext, ModbusSparseDataBlock
try:
    from pymodbus.datastore import ModbusDeviceContext as _DeviceContext
    _CONTEXT_KWARG = "devices"
except ImportError:
    from pymodbus.datastore import ModbusSlaveContext as _DeviceContext
    _CONTEXT_KWARG = "slaves"

# --- Logging Setup ---
logging.basicConfig(format='%(asctime)s - %(levelname)s - Simulator: %(message)s', level=logging.INFO)
log = logging.getLogger()

# ==========================================
# 1. PROFILE
# ==========================================


# BaseProfile defines the structure for different inverter profiles, allowing us to simulate various models with specific register values and behaviors. Each profile can override the get_initial_registers method to set up its own initial state and the simulate_tick method to define how the registers should change over time, simulating real-world conditions.
class BaseProfile:
    """
    BaseProfile
    Base class for defining different inverter profiles. 
    Each profile can specify its own initial register values and simulation behavior.
    """
    name = "Base"
    
    def get_initial_registers(self):
        """
        Docstring for get_initial_registers
        
        :param self: Description
        """
        return {"ir": {}, "hr": {}}

    def simulate_tick(self, context, slave_id, step):
        """
        Docstring for simulate_tick
        
        :param self: Description
        :param context: Description
        :param slave_id: Description
        :param step: Description
        """
        pass


class Mic600Profile(BaseProfile):
    """Profile for Growatt MIC 600 TL-X, based on typical register values and behavior observed in real devices"""
    name = "mic600"

    def get_initial_registers(self):
        """
        Docstring for get_initial_registers
        
        :param self: Description
        """
        # Contiguous zero-initialized blocks matching TL3X reads (0-124, 125-249)
        ir = {i: 0 for i in range(250)}
        ir.update({
            0: 1,       # Status: 1 = Normal
            35: 0,      # Pac high word (uint32, 0.1W)
            36: 6000,   # Pac low word: 600.0 W
            37: 5000,   # Fac: 50.00 Hz
            38: 2300,   # Vac1: 230.0 V
            53: 0,      # Eac_Today high word
            54: 50,     # Eac_Today low word: 5.0 kWh
            55: 0,      # Eac_Total high word
            56: 12000,  # Eac_Total low word: 1200.0 kWh
            93: 350,    # TempInverter: 35.0 °C
        })
        hr = {i: 0 for i in range(250)}
        hr.update({
            0: 1,       # On/Off
            3: 100,     # Active Power Limit 100%
        })
        return {"ir": ir, "hr": hr}

    def simulate_tick(self, context, slave_id, step):
        """
        Docstring for simulate_tick
        
        :param self: Description
        :param context: Description
        :param slave_id: Description
        :param step: Description
        """
        new_power = int(5500 + 500 * math.sin(step))
        new_volt = int(2300 + 10 * math.sin(step * 0.5))

        high = (new_power >> 16) & 0xFFFF
        low = new_power & 0xFFFF
        context[slave_id].setValues(4, 35, [high, low])
        context[slave_id].setValues(4, 38, [new_volt])
        log.debug(f"[{self.name}] Updated: Power={new_power/10}W, Volt={new_volt/10}V")


class ModHybridProfile(BaseProfile):
    """Profile for hybrid inverters (e.g., TL-XH, TL-H) with battery and export limit features"""
    name = "mod_tlxh"

    def get_initial_registers(self):
        """
        Docstring for get_initial_registers
        
        :param self: Description
        """
        # Contiguous zero-initialized blocks matching MOD-XH reads (IR 3000-3249, HR 0-99 & 3000-3099)
        ir = {i: 0 for i in range(3000, 3250)}
        ir.update({
            3000: 1,      # InverterStatus: 1 = Normal
            3001: 0,      # PpvInput high word (uint32, 0.1W)
            3002: 45000,  # PpvInput low word: 4500.0 W
            3003: 3500,   # Vpv1: 350.0 V
            3023: 0,      # Pac high word (int32, 0.1W)
            3024: 45000,  # Pac low word: 4500.0 W
            3025: 5000,   # Fac: 50.00 Hz
            3026: 2300,   # Vac1: 230.0 V
            3093: 250,    # TempInverter: 25.0 °C
            3171: 55,     # SOC: 55% (1% scale)
        })
        hr = {i: 0 for i in range(100)}
        hr.update({i: 0 for i in range(3000, 3100)})
        hr.update({
            0: 1,         # OnOff
            3047: 100,    # BatChargePowerLimit (%)
            3048: 100,    # BatDischargePowerLimit (%)
            3049: 0,      # ACChargeEnable
        })
        return {"ir": ir, "hr": hr}

    def simulate_tick(self, context, slave_id, step):
        """
        Docstring for simulate_tick
        
        :param self: Description
        :param context: Description
        :param slave_id: Description
        :param step: Description
        """
        # simulates soc and power changes for a hybrid inverter
        new_soc = int(50 + 20 * math.sin(step * 0.1))  # SOC varies between 30% and 70%
        new_power = int(45000 + 2000 * math.cos(step))

        high = (new_power >> 16) & 0xFFFF
        low = new_power & 0xFFFF
        context[slave_id].setValues(4, 3023, [high, low])
        context[slave_id].setValues(4, 3171, [new_soc])
        log.debug(f"[{self.name}] Updated: Power={new_power/10}W, SOC={new_soc}%")


# registry for available profiles
PROFILES = {
    "mic600": Mic600Profile(),
    "tlxh": ModHybridProfile()
}

# ==========================================
# 2. SIMULATOR ENGINE
# ==========================================


class GrowattSimulator:
    """
    Docstring for GrowattSimulator
    """
    def __init__(self, profile: BaseProfile):
        """
        Docstring for __init__
        :param self: Description
        :param profile: Description
        :type profile: BaseProfile
        """
        self.profile = profile
        log.info(f"Initialisiere Simulator mit Profil: {self.profile.name}")
        
        regs = self.profile.get_initial_registers()
        
        # ModbusSparseDataBlock perfect for sparse register maps 
        store = _DeviceContext(
            di=ModbusSparseDataBlock({0: 0}),
            co=ModbusSparseDataBlock({0: 0}),
            hr=ModbusSparseDataBlock(regs["hr"]),
            ir=ModbusSparseDataBlock(regs["ir"])
        )
        
        self.context = ModbusServerContext(**{_CONTEXT_KWARG: {1: store}}, single=True)

    def update_loop(self):
        """
        Docstring for update_loop
        :param self: Description
        """
        step = 0
        while True:
            # the profile's simulate_tick method will update the register values based on the current step
            self.profile.simulate_tick(self.context, slave_id=1, step=step)
            step += 0.1
            time.sleep(2)

    def run(self, port, baudrate=9600):
        # start background thread for updating register values
        sim_thread = threading.Thread(target=self.update_loop, daemon=True)
        sim_thread.start()

        log.info(f"Starte seriellen Modbus Server auf {port}...")
        try:
            from pymodbus import FramerType

            rtu_framer = FramerType.RTU
        except ImportError:
            rtu_framer = "rtu"
        StartSerialServer(
            context=self.context,
            port=port,
            baudrate=baudrate,
            framer=rtu_framer,
            stopbits=1,
            bytesize=8,
            parity='N'
        )

# ==========================================
# 3. START SCRIPT
# ==========================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Growatt Modbus Simulator")
    parser.add_argument("port", help="Serieller Port (z.B. /dev/pts/4)")
    parser.add_argument("--profile", choices=PROFILES.keys(), default="mic600", help="Inverter Profil")
    parser.add_argument("--debug", action="store_true", help="Aktiviere Modbus Debug Logs")
    
    args = parser.parse_args()

    if args.debug:
        logging.getLogger("pymodbus").setLevel(logging.DEBUG)
        log.setLevel(logging.DEBUG)

    # load selected profile and start simulator
    selected_profile = PROFILES[args.profile]
    sim = GrowattSimulator(selected_profile)
    sim.run(args.port)