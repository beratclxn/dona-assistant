"""Sensor acquisition, IAQ processing, premade scenarios, and weather context modules."""

from dona.sensors.iaq import BME680IAQProcessor, IAQAssessment, SensorReading
from dona.sensors.scenarios import SCENARIO_CATALOG, SIMULATION_NOTICE, ScenarioManager
from dona.sensors.serial_bridge import ArduinoSerialBridge, MockSensorBridge, SensorBridge
from dona.sensors.weather import WeatherFetcher, WeatherSnapshot

__all__ = [
    "ArduinoSerialBridge",
    "BME680IAQProcessor",
    "IAQAssessment",
    "MockSensorBridge",
    "SCENARIO_CATALOG",
    "SIMULATION_NOTICE",
    "ScenarioManager",
    "SensorBridge",
    "SensorReading",
    "WeatherFetcher",
    "WeatherSnapshot",
]
