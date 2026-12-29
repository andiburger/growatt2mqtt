"""Shared test helpers and lightweight dependency stubs for unit tests."""

import importlib.util
import sys
import types
from typing import Any, List, Optional, Tuple


class FakeModbusException(Exception):
    """Fallback ModbusException when pymodbus is not installed."""


class FakeExceptionResponse:
    """Fallback ExceptionResponse when pymodbus is not installed."""

    def __init__(self, msg: str = "Modbus exception response"):
        self.msg = msg

    def isError(self) -> bool:
        return True

    def __str__(self) -> str:
        return self.msg


class FakeFramerType:
    """Fallback FramerType enum for PyModbus 3.7+/4.x."""

    RTU = "rtu"
    SOCKET = "socket"


class FakeModbusSerialClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.connected = True
        self.connect_result = True
        self.closed = False

    def connect(self) -> bool:
        self.connected = self.connect_result
        return self.connect_result

    def close(self) -> None:
        self.closed = True
        self.connected = False


class FakeModbusTcpClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.connected = True
        self.connect_result = True
        self.closed = False

    def connect(self) -> bool:
        self.connected = self.connect_result
        return self.connect_result

    def close(self) -> None:
        self.closed = True
        self.connected = False


class FakeMQTTClient:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.published: List[Tuple[str, Any, int, bool]] = []
        self.subscriptions: List[Any] = []
        self.auth: Optional[Tuple[str, Optional[str]]] = None
        self.tls_config: Optional[dict] = None
        self.tls_insecure: Optional[bool] = None
        self.will: Optional[Tuple[str, Any, int, bool]] = None
        self.connected_to: Optional[Tuple[str, int, int]] = None
        self.loop_started = False
        self.loop_stopped = False
        self.disconnected = False
        self.on_connect = None
        self.on_disconnect = None
        self.on_message = None

    def username_pw_set(self, username: str, password: Optional[str] = None) -> None:
        self.auth = (username, password)

    def tls_set(self, ca_certs: Optional[str] = None, **kwargs) -> None:
        self.tls_config = {"ca_certs": ca_certs, **kwargs}

    def tls_insecure_set(self, value: bool) -> None:
        self.tls_insecure = value

    def will_set(self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False) -> None:
        self.will = (topic, payload, qos, retain)

    def connect(self, host: str, port: int = 1883, keepalive: int = 60) -> int:
        self.connected_to = (host, port, keepalive)
        return 0

    def loop_start(self) -> None:
        self.loop_started = True

    def loop_stop(self) -> None:
        self.loop_stopped = True

    def disconnect(self) -> None:
        self.disconnected = True

    def subscribe(self, topic: Any, qos: int = 0) -> None:
        self.subscriptions.append(topic)

    def publish(self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False) -> None:
        self.published.append((topic, payload, qos, retain))


class FakeMQTTMessage:
    def __init__(self, topic: str, payload: bytes):
        self.topic = topic
        self.payload = payload


class FakeModbusResponse:
    def __init__(self, registers: Optional[List[int]] = None, error: bool = False):
        self.registers = registers if registers is not None else []
        self._error = error

    def isError(self) -> bool:
        return self._error

    def __repr__(self) -> str:
        return f"FakeModbusResponse(error={self._error}, len={len(self.registers)})"


class FakeModbusClient:
    def __init__(
        self,
        input_handler=None,
        holding_handler=None,
        write_handler=None,
        use_slave_only: bool = False,
    ):
        self.connected = True
        self.connect_calls = 0
        self.close_calls = 0
        self.input_calls: List[Tuple[int, int, int]] = []
        self.holding_calls: List[Tuple[int, int, int]] = []
        self.write_calls: List[Tuple[int, int, int]] = []
        self._input_handler = input_handler
        self._holding_handler = holding_handler
        self._write_handler = write_handler
        self._use_slave_only = use_slave_only

    def connect(self) -> bool:
        self.connect_calls += 1
        self.connected = True
        return True

    def close(self) -> None:
        self.close_calls += 1
        self.connected = False

    def _extract_unit(self, kwargs: dict) -> int:
        if self._use_slave_only and "device_id" in kwargs:
            raise TypeError("unexpected keyword argument 'device_id'")
        return kwargs.get("device_id", kwargs.get("slave"))

    def read_input_registers(self, address: int, count: int, **kwargs):
        unit = self._extract_unit(kwargs)
        self.input_calls.append((address, count, unit))
        if self._input_handler:
            return self._input_handler(address, count, unit)
        return FakeModbusResponse([0] * count)

    def read_holding_registers(self, address: int, count: int, **kwargs):
        unit = self._extract_unit(kwargs)
        self.holding_calls.append((address, count, unit))
        if self._holding_handler:
            return self._holding_handler(address, count, unit)
        return FakeModbusResponse([0] * count)

    def write_register(self, address: int, value: int, **kwargs):
        unit = self._extract_unit(kwargs)
        self.write_calls.append((address, value, unit))
        if self._write_handler:
            return self._write_handler(address, value, unit)
        return FakeModbusResponse([value])


def install_dependency_stubs() -> None:
    """
    Installs lightweight stubs for pymodbus and paho.mqtt ONLY when those packages
    are not installed in the current environment. In CI (where real packages are
    installed), this function leaves them untouched.
    """
    if "pymodbus" not in sys.modules and importlib.util.find_spec("pymodbus") is None:
        pymodbus = types.ModuleType("pymodbus")
        pymodbus.ModbusException = FakeModbusException
        pymodbus.ExceptionResponse = FakeExceptionResponse
        pymodbus.FramerType = FakeFramerType

        pymodbus_exceptions = types.ModuleType("pymodbus.exceptions")
        pymodbus_exceptions.ModbusException = FakeModbusException

        pymodbus_pdu = types.ModuleType("pymodbus.pdu")
        pymodbus_pdu.ExceptionResponse = FakeExceptionResponse

        pymodbus_client = types.ModuleType("pymodbus.client")
        pymodbus_client.ModbusSerialClient = FakeModbusSerialClient
        pymodbus_client.ModbusTcpClient = FakeModbusTcpClient

        pymodbus_server = types.ModuleType("pymodbus.server")
        pymodbus_server.StartSerialServer = lambda **kwargs: None

        pymodbus_datastore = types.ModuleType("pymodbus.datastore")
        pymodbus_datastore.ModbusServerContext = object
        pymodbus_datastore.ModbusSparseDataBlock = object
        pymodbus_datastore.ModbusSlaveContext = object

        sys.modules["pymodbus"] = pymodbus
        sys.modules["pymodbus.exceptions"] = pymodbus_exceptions
        sys.modules["pymodbus.pdu"] = pymodbus_pdu
        sys.modules["pymodbus.client"] = pymodbus_client
        sys.modules["pymodbus.server"] = pymodbus_server
        sys.modules["pymodbus.datastore"] = pymodbus_datastore

    if "paho" not in sys.modules and importlib.util.find_spec("paho") is None:
        paho = types.ModuleType("paho")
        paho_mqtt = types.ModuleType("paho.mqtt")
        paho_mqtt_client = types.ModuleType("paho.mqtt.client")
        paho_mqtt_client.Client = FakeMQTTClient

        class CallbackAPIVersion:
            VERSION1 = 1
            VERSION2 = 2

        paho_mqtt_client.CallbackAPIVersion = CallbackAPIVersion

        sys.modules["paho"] = paho
        sys.modules["paho.mqtt"] = paho_mqtt
        sys.modules["paho.mqtt.client"] = paho_mqtt_client
