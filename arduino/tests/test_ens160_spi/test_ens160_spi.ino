/*
 * Standalone ENS160 4-Wire SPI Bench Test (Arduino Nano)
 *
 * Uses ONLY Arduino's built-in <SPI.h> — open Serial Monitor at 115200 baud.
 * Note: AHT21 is I2C-only on the same SCL/SDA pins, so only ENS160 is tested here.
 *
 * Wiring (Arduino Nano):
 *   VN       -> 5V
 *   GND      -> GND
 *   SCL(SCK) -> D13
 *   SDA(MOSI)-> D11
 *   ADD(MISO)-> D12
 *   CS       -> D10
 *   3.3 / INT -> Leave unconnected
 */

#include <SPI.h>

#define CS_PIN 10

#define ENS160_REG_PART_ID 0x00
#define ENS160_REG_OPMODE 0x10
#define ENS160_REG_DEVICE_STATUS 0x20

SPISettings ensSpi(500000UL, MSBFIRST, SPI_MODE0);
bool ensReady = false;

void spiWriteReg8(uint8_t reg, uint8_t val) {
  SPI.beginTransaction(ensSpi);
  digitalWrite(CS_PIN, LOW);
  SPI.transfer((uint8_t)(reg << 1));
  SPI.transfer(val);
  digitalWrite(CS_PIN, HIGH);
  SPI.endTransaction();
}

void spiReadRegs(uint8_t reg, uint8_t *buf, uint8_t len) {
  SPI.beginTransaction(ensSpi);
  digitalWrite(CS_PIN, LOW);
  SPI.transfer((uint8_t)((reg << 1) | 0x01));
  for (uint8_t i = 0; i < len; i++) {
    buf[i] = SPI.transfer(0x00);
  }
  digitalWrite(CS_PIN, HIGH);
  SPI.endTransaction();
}

void printHex16(uint16_t val) {
  Serial.print(F("0x"));
  if (val < 0x1000) Serial.print('0');
  if (val < 0x0100) Serial.print('0');
  if (val < 0x0010) Serial.print('0');
  Serial.print(val, HEX);
}

bool tryInitENS160SPI() {
  uint8_t idBuf[2] = {0, 0};
  spiReadRegs(ENS160_REG_PART_ID, idBuf, 2);
  uint16_t partId = (uint16_t)idBuf[0] | ((uint16_t)idBuf[1] << 8);

  Serial.print(F("ENS160 SPI PART_ID="));
  printHex16(partId);
  Serial.println(F(" (expected 0x0160)"));

  if (partId == 0x0160) {
    spiWriteReg8(ENS160_REG_OPMODE, 0x02);  // Standard Gas Sensing Mode
    delay(20);
    Serial.println(F("ENS160 SPI OK -> Standard Mode enabled"));
    ensReady = true;
    return true;
  }
  ensReady = false;
  return false;
}

void setup() {
  Serial.begin(115200);
  pinMode(CS_PIN, OUTPUT);
  digitalWrite(CS_PIN, HIGH);
  SPI.begin();
  delay(100);

  Serial.println(F("\n=== ENS160 SPI Bench Test ==="));
  tryInitENS160SPI();
}

void loop() {
  if (!ensReady) {
    tryInitENS160SPI();
    delay(1000);
    return;
  }

  uint8_t buf[6] = {0};
  spiReadRegs(ENS160_REG_DEVICE_STATUS, buf, 6);

  uint8_t validity = (buf[0] >> 2) & 0x03;
  uint8_t aqi = buf[1] & 0x07;
  uint16_t tvoc = (uint16_t)buf[2] | ((uint16_t)buf[3] << 8);
  uint16_t eco2 = (uint16_t)buf[4] | ((uint16_t)buf[5] << 8);
  const char *vNames[] = {"normal", "warm-up", "initial-startup", "invalid"};

  Serial.print(F("ENS160 SPI ["));
  Serial.print(vNames[validity]);
  Serial.print(F("] -> AQI="));
  Serial.print(aqi);
  Serial.print(F(", TVOC="));
  Serial.print(tvoc);
  Serial.print(F(" ppb, eCO2="));
  Serial.print(eco2);
  Serial.println(F(" ppm"));

  delay(1000);
}
