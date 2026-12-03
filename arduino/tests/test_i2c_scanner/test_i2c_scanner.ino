/*
 * TEST 1: Arduino Nano I2C Bus Scanner & Bosch Chip-ID Diagnostics
 * Serial Monitor baud rate: 115200
 *
 * BME680 Wiring:
 *   VCC -> 3.3V (or 5V if your breakout has an onboard voltage regulator)
 *   GND -> GND
 *   SDA -> A4
 *   SCL -> A5
 *   CS  -> 3.3V (forces I2C mode on 6-pin modules)
 *   SDO -> GND  (sets I2C address to 0x76; tie to 3.3V for 0x77)
 */

#include <Wire.h>

uint8_t readChipId(uint8_t addr) {
  Wire.beginTransmission(addr);
  Wire.write(0xD0);
  if (Wire.endTransmission(false) != 0) {
    return 0;
  }
  if (Wire.requestFrom(addr, (uint8_t)1) < 1) {
    return 0;
  }
  return Wire.read();
}

const char* wireErrText(uint8_t err) {
  switch (err) {
    case 0: return "ACK (Device responded!)";
    case 1: return "Data too long";
    case 2: return "NACK on address (No response at this address)";
    case 3: return "NACK on data";
    case 4: return "I2C bus error (shorted/stuck SDA or SCL)";
    case 5: return "Timeout (stuck clock/data line)";
    default: return "Unknown error";
  }
}

void printHexByte(uint8_t val) {
  Serial.print(F("0x"));
  if (val < 16) Serial.print('0');
  Serial.print(val, HEX);
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(100000UL);
  delay(300);
  Serial.println(F("=== Arduino Nano I2C Diagnostics Started (115200 baud) ==="));
}

void loop() {
  // Check idle voltage levels on A4 (SDA) and A5 (SCL)
  int sdaLevel = digitalRead(A4);
  int sclLevel = digitalRead(A5);

  Serial.println(F("------------------------------------------------------------"));
  Serial.print(F("Uptime: "));
  Serial.print(millis() / 1000UL);
  Serial.print(F("s | Line Idle Levels -> SDA(A4)="));
  Serial.print(sdaLevel == HIGH ? F("HIGH (OK)") : F("LOW (STUCK/SHORTED!)"));
  Serial.print(F(" | SCL(A5)="));
  Serial.println(sclLevel == HIGH ? F("HIGH (OK)") : F("LOW (STUCK/SHORTED!)"));

  // Detailed probe on standard BME680 addresses 0x76 and 0x77
  const uint8_t bmeAddrs[2] = {0x76, 0x77};
  for (int i = 0; i < 2; i++) {
    uint8_t a = bmeAddrs[i];
    Wire.beginTransmission(a);
    uint8_t err = Wire.endTransmission();
    Serial.print(F("Probe "));
    printHexByte(a);
    Serial.print(F(": code="));
    Serial.print(err);
    Serial.print(F(" -> "));
    Serial.println(wireErrText(err));
  }

  // Full bus scan 0x01..0x7E
  int found = 0;
  Serial.println(F("Scanning full I2C range (0x01 - 0x7E)..."));
  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      found++;
      Serial.print(F("  [FOUND] Address "));
      printHexByte(addr);

      if (addr == 0x76 || addr == 0x77) {
        uint8_t id = readChipId(addr);
        Serial.print(F(" | Register 0xD0 Chip ID: "));
        printHexByte(id);
        if (id == 0x61) {
          Serial.print(F(" -> Bosch BME680 / BME688 (CORRECT!)"));
        } else if (id == 0x60) {
          Serial.print(F(" -> WARNING: Bosch BME280 (no gas sensor!)"));
        } else if (id == 0x58) {
          Serial.print(F(" -> WARNING: Bosch BMP280 (no humidity/gas!)"));
        } else {
          Serial.print(F(" -> Unknown Bosch/I2C chip"));
        }
      }
      Serial.println();
    }
  }

  if (found == 0) {
    Serial.println(F("Result: [EMPTY] 0 I2C devices responded."));
    Serial.println(F("Check: A4=SDA, A5=SCL, CS=3.3V, SDO=GND, VCC=3.3V or 5V, soldered headers."));
  } else {
    Serial.print(F("Result: "));
    Serial.print(found);
    Serial.println(F(" device(s) active on I2C bus."));
  }

  delay(2000);
}
