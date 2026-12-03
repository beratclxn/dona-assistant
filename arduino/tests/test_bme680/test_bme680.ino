/*
 * TEST 2: BME680 Full Telemetry Test (Arduino IDE Serial Monitor)
 * Serial Monitor baud rate: 115200
 * Required Libraries: Adafruit BME680 Library + Adafruit Unified Sensor
 *
 * Wiring:
 *   VCC -> 3.3V (or 5V if board has onboard regulator)
 *   GND -> GND
 *   SDA -> A4
 *   SCL -> A5
 *   CS  -> 3.3V (I2C mode)
 *   SDO -> GND  (0x76) or 3.3V (0x77)
 */

#include <math.h>
#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BME680.h>

#define SEALEVELPRESSURE_HPA (1013.25f)

Adafruit_BME680 bme;
bool bmeReady = false;
uint8_t activeAddr = 0;
unsigned long sampleCount = 0;
float gasBaselineOhm = 0.0f;

float calcDewPointC(float tempC, float humPct) {
  const float a = 17.62f;
  const float b = 243.12f;
  float h = humPct < 1.0f ? 1.0f : humPct;
  float alpha = logf(h / 100.0f) + (a * tempC) / (b + tempC);
  return (b * alpha) / (a - alpha);
}

bool connectBME680() {
  if (bme.begin(0x76)) {
    activeAddr = 0x76;
    Serial.println(F("[OK] BME680 initialized at I2C address 0x76"));
  } else if (bme.begin(0x77)) {
    activeAddr = 0x77;
    Serial.println(F("[OK] BME680 initialized at I2C address 0x77"));
  } else {
    return false;
  }

  bme.setTemperatureOversampling(BME680_OS_8X);
  bme.setHumidityOversampling(BME680_OS_2X);
  bme.setPressureOversampling(BME680_OS_4X);
  bme.setIIRFilterSize(BME680_FILTER_SIZE_3);
  bme.setGasHeater(320, 150);  // 320 C for 150 ms
  return true;
}

void printProbeStatus(uint8_t addr) {
  Wire.beginTransmission(addr);
  uint8_t err = Wire.endTransmission();
  Serial.print(F("0x"));
  Serial.print(addr, HEX);
  Serial.print(F("="));
  Serial.print(err == 0 ? F("ACK") : F("NACK("));
  if (err != 0) {
    Serial.print(err);
    Serial.print(')');
  }
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(100000UL);
  delay(300);
  Serial.println(F("=== BME680 Full Telemetry Test Started (115200 baud) ==="));
}

void loop() {
  if (!bmeReady) {
    bmeReady = connectBME680();
    if (!bmeReady) {
      Serial.print(F("[ERROR] BME680 not found | Probe "));
      printProbeStatus(0x76);
      Serial.print(F(", "));
      printProbeStatus(0x77);
      Serial.println(F(" | Check A4=SDA, A5=SCL, CS=3.3V, SDO=GND, VCC, soldering."));
      delay(2000);
      return;
    }
  }

  if (!bme.performReading()) {
    Serial.println(F("[ERROR] BME680 performReading() failed — retrying connection..."));
    bmeReady = false;
    delay(1000);
    return;
  }

  sampleCount++;
  float tempC = bme.temperature;
  float tempF = tempC * 1.8f + 32.0f;
  float humPct = bme.humidity;
  float presHpa = bme.pressure / 100.0f;
  float altM = bme.readAltitude(SEALEVELPRESSURE_HPA);
  float dewC = calcDewPointC(tempC, humPct);
  float gasOhm = (float)bme.gas_resistance;
  float gasKohm = gasOhm / 1000.0f;

  // Establish and slowly track clean-air gas resistance baseline
  if (sampleCount <= 5) {
    if (gasOhm > gasBaselineOhm) {
      gasBaselineOhm = gasOhm;
    }
  } else {
    gasBaselineOhm = (gasBaselineOhm * 0.98f) + (gasOhm * 0.02f);
  }

  float gasRatio = (gasBaselineOhm > 1.0f) ? (gasOhm / gasBaselineOhm) : 1.0f;
  float gasChangePct = (gasRatio - 1.0f) * 100.0f;
  float humScore = 25.0f - fabsf(humPct - 40.0f) * 0.625f;
  if (humScore < 0.0f) humScore = 0.0f;
  float gasScore = (gasRatio > 1.0f ? 1.0f : gasRatio) * 75.0f;
  float iaqScore = humScore + gasScore;
  if (iaqScore > 100.0f) iaqScore = 100.0f;
  bool vocSpike = (sampleCount > 5) && (gasRatio < 0.62f);

  Serial.println(F("============================================================"));
  Serial.print(F("Sample #"));
  Serial.print(sampleCount);
  Serial.print(F(" | Uptime: "));
  Serial.print(millis() / 1000UL);
  Serial.print(F("s | Addr: 0x"));
  Serial.println(activeAddr, HEX);

  Serial.print(F("  Temp: "));
  Serial.print(tempC, 2);
  Serial.print(F(" C ("));
  Serial.print(tempF, 1);
  Serial.print(F(" F) | Humidity: "));
  Serial.print(humPct, 2);
  Serial.print(F(" % RH | Dew Point: "));
  Serial.print(dewC, 1);
  Serial.println(F(" C"));

  Serial.print(F("  Pressure: "));
  Serial.print(presHpa, 2);
  Serial.print(F(" hPa | Est. Altitude: "));
  Serial.print(altM, 1);
  Serial.println(F(" m"));

  Serial.print(F("  Gas: "));
  Serial.print((unsigned long)gasOhm);
  Serial.print(F(" Ohm ("));
  Serial.print(gasKohm, 2);
  Serial.print(F(" kOhm) | Baseline: "));
  Serial.print(gasBaselineOhm / 1000.0f, 2);
  Serial.print(F(" kOhm ("));
  if (gasChangePct >= 0.0f) Serial.print('+');
  Serial.print(gasChangePct, 1);
  Serial.println(F("%)"));

  Serial.print(F("  Simple IAQ: "));
  Serial.print(iaqScore, 1);
  Serial.print(F("/100 | VOC/Smoke Alert: "));
  Serial.println(vocSpike ? F("YES (GAS DROP!)") : F("NO"));

  delay(1000);
}
