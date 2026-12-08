/*
 * Standalone ENS160 + AHT21 Bench Test (Arduino Nano)
 *
 * Uses ONLY built-in <Wire.h> — open Serial Monitor at 115200 baud.
 * Disables Nano's internal 5V I2C pull-ups so the 3.3V ENS160 bus isn't pulled to 5V.
 *
 * Wiring:
 *   VIN -> 5V (or 3.3V if 3.3V-only board; do NOT power through 3V3 pin!)
 *   GND -> GND
 *   SDA -> A4
 *   SCL -> A5
 *   CS  -> 3.3 (on the sensor board, to force I2C mode)
 *   ADD -> GND (0x52) or 3.3 / open (0x53)
 */

#include <Wire.h>

#define AHT21_ADDR 0x38
#define ENS160_ADDR_PRIMARY 0x53
#define ENS160_ADDR_ALT 0x52

uint8_t ensAddr = 0;

bool readRegs(uint8_t addr, uint8_t reg, uint8_t *buf, uint8_t len) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  if (Wire.endTransmission(true) != 0) return false;
  if (Wire.requestFrom(addr, len) < len) return false;
  for (uint8_t i = 0; i < len; i++) buf[i] = Wire.read();
  return true;
}

bool writeReg8(uint8_t addr, uint8_t reg, uint8_t val) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  Wire.write(val);
  return Wire.endTransmission() == 0;
}

void scanI2C() {
  Serial.print(F("I2C scan: "));
  int count = 0;
  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      Serial.print(F("0x"));
      if (addr < 16) Serial.print('0');
      Serial.print(addr, HEX);
      Serial.print(' ');
      count++;
    }
  }
  if (count == 0) Serial.print(F("(none found)"));
  Serial.println();
}

bool tryInitENS160() {
  const uint8_t cands[2] = {ENS160_ADDR_PRIMARY, ENS160_ADDR_ALT};
  for (uint8_t i = 0; i < 2; i++) {
    uint8_t cand = cands[i];
    Wire.beginTransmission(cand);
    if (Wire.endTransmission() == 0) {
      Serial.print(F("ENS160 ACK at 0x"));
      Serial.print(cand, HEX);
      uint8_t idBuf[2] = {0, 0};
      if (readRegs(cand, 0x00, idBuf, 2)) {
        uint16_t partId = (uint16_t)idBuf[0] | ((uint16_t)idBuf[1] << 8);
        Serial.print(F(", PART_ID=0x"));
        if (partId < 0x1000) Serial.print('0');
        if (partId < 0x0100) Serial.print('0');
        if (partId < 0x0010) Serial.print('0');
        Serial.println(partId, HEX);
        if (partId == 0x0160) {
          ensAddr = cand;
          writeReg8(ensAddr, 0x10, 0x02);
          delay(20);
          Serial.print(F("ENS160 OK at 0x"));
          Serial.println(ensAddr, HEX);
          return true;
        }
      } else {
        Serial.println(F(", PART_ID read failed"));
      }
    }
  }
  Serial.println(F("ENS160 NOT FOUND at 0x53 or 0x52"));
  return false;
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  digitalWrite(SDA, LOW);
  digitalWrite(SCL, LOW);
  Wire.setClock(50000UL);
  delay(100);
  Serial.println(F("\n=== ENS160 + AHT21 Bench Test ==="));
  scanI2C();

  Wire.beginTransmission(AHT21_ADDR);
  if (Wire.endTransmission() == 0 && Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)1) >= 1) {
    uint8_t st = Wire.read();
    if ((st & 0x08) == 0) {
      Wire.beginTransmission(AHT21_ADDR);
      Wire.write(0xBE);
      Wire.write(0x08);
      Wire.write(0x00);
      Wire.endTransmission();
      delay(10);
    }
    Serial.println(F("AHT21 OK at 0x38"));
  } else {
    Serial.println(F("AHT21 NOT FOUND at 0x38"));
  }

  tryInitENS160();
}

void loop() {
  if (ensAddr == 0) {
    scanI2C();
    tryInitENS160();
  }

  Wire.beginTransmission(AHT21_ADDR);
  Wire.write(0xAC);
  Wire.write(0x33);
  Wire.write(0x00);
  Wire.endTransmission();
  delay(85);

  uint8_t aht[6];
  if (Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)6) >= 6) {
    for (uint8_t i = 0; i < 6; i++) aht[i] = Wire.read();
    uint32_t rawHum = ((uint32_t)aht[1] << 12) | ((uint32_t)aht[2] << 4) | ((uint32_t)aht[3] >> 4);
    uint32_t rawTemp = (((uint32_t)(aht[3] & 0x0F)) << 16) | ((uint32_t)aht[4] << 8) | (uint32_t)aht[5];
    float hum = (rawHum * 100.0f) / 1048576.0f;
    float temp = ((rawTemp * 200.0f) / 1048576.0f) - 50.0f;

    Serial.print(F("AHT21 -> T="));
    Serial.print(temp, 2);
    Serial.print(F(" C, RH="));
    Serial.print(hum, 2);
    Serial.print(F("% | "));
  } else {
    Serial.print(F("AHT21 read error | "));
  }

  uint8_t ens[6];
  if (ensAddr != 0 && readRegs(ensAddr, 0x20, ens, 6)) {
    uint8_t validity = (ens[0] >> 2) & 0x03;
    uint8_t aqi = ens[1] & 0x07;
    uint16_t tvoc = (uint16_t)ens[2] | ((uint16_t)ens[3] << 8);
    uint16_t eco2 = (uint16_t)ens[4] | ((uint16_t)ens[5] << 8);
    const char *vNames[] = {"normal", "warm-up", "initial-startup", "invalid"};
    Serial.print(F("ENS160 ["));
    Serial.print(vNames[validity]);
    Serial.print(F("] -> AQI="));
    Serial.print(aqi);
    Serial.print(F(", TVOC="));
    Serial.print(tvoc);
    Serial.print(F(" ppb, eCO2="));
    Serial.print(eco2);
    Serial.println(F(" ppm"));
  } else {
    if (ensAddr != 0) {
      ensAddr = 0;
    }
    Serial.println(F("ENS160 read error"));
  }

  delay(1000);
}
