/*
 * Dona Care Station — Arduino Nano Sensor Bridge (ENS160 + AHT21)
 *
 * Uses ONLY Arduino's built-in <Wire.h> (no external sensor libraries needed).
 *
 * Hardware Wiring (Arduino Nano):
 *   1) ENS160 + AHT21 Combined I2C Module:
 *        VIN -> 5V (on regulator-equipped combo boards; use 3.3V if 3.3V-only board;
 *                   NEVER connect power input to the 3V3 regulator output pin!)
 *        GND -> GND
 *        SDA -> A4
 *        SCL -> A5
 *      I2C Addresses: AHT21 = 0x38, ENS160 = 0x53 (or 0x52 if ADDR pin is LOW)
 *      Note: ENS160 needs ~3 min warm-up after boot (up to 1h on brand-new cold start).
 *
 *   2) HLK-LD2410C mmWave Radar:
 *        VCC -> 5V
 *        GND -> GND
 *        OUT -> D2
 *
 *   3) Optional WS2812B LED Ring (set ENABLE_LED_RING to 1 to enable):
 *        5V  -> External 5V (or Arduino 5V if < 8 LEDs at low brightness)
 *        GND -> Common GND
 *        DIN -> D6 (via 330-470 ohm resistor)
 *      Library required when enabled: Adafruit NeoPixel
 *
 * Serial Protocol (115200 baud, newline-delimited):
 *   Arduino -> Mac/PC (1 Hz):
 *     {"sensor":"ens160_aht21","t":23.45,"h":46.20,"aqi":1,"tvoc":42,"eco2":415,"ens_valid":0,"present":1,"uptime_ms":12050}
 *   Mac/PC -> Arduino (optional LED mood command):
 *     M:calm\n | M:worried\n | M:anxious\n | M:scolding\n | M:smoke\n | M:listening\n
 */

#include <Wire.h>

#define ENABLE_LED_RING 0
#define RADAR_OUT_PIN 2
#define LED_PIN 6
#define LED_COUNT 16

#define SERIAL_BAUD 115200
#define SAMPLE_INTERVAL_MS 1000UL

#define AHT21_ADDR 0x38
#define ENS160_ADDR_PRIMARY 0x53
#define ENS160_ADDR_ALT 0x52

#define ENS160_REG_PART_ID 0x00
#define ENS160_REG_OPMODE 0x10
#define ENS160_REG_TEMP_IN 0x13
#define ENS160_REG_RH_IN 0x15
#define ENS160_REG_DEVICE_STATUS 0x20

#if ENABLE_LED_RING
#include <Adafruit_NeoPixel.h>
Adafruit_NeoPixel ring(LED_COUNT, LED_PIN, NEO_GRB + NEO_KHZ800);
#endif

bool ahtReady = false;
bool ensReady = false;
uint8_t ensAddr = 0;
uint8_t ensRetryCounter = 0;
unsigned long lastSampleMs = 0;

// Fixed-size buffer avoids String heap fragmentation on 2 KB Nano SRAM.
static const size_t CMD_BUF_SIZE = 32;
char cmdBuf[CMD_BUF_SIZE];
size_t cmdLen = 0;

#if ENABLE_LED_RING
void setRingColor(uint8_t r, uint8_t g, uint8_t b) {
  for (int i = 0; i < LED_COUNT; i++) {
    ring.setPixelColor(i, ring.Color(r, g, b));
  }
  ring.show();
}

void applyMoodLed(const char *mood) {
  if (strcmp(mood, "calm") == 0) {
    setRingColor(255, 175, 130);       // Warm motherly peach
  } else if (strcmp(mood, "listening") == 0) {
    setRingColor(120, 210, 255);       // Soft attentive sky blue
  } else if (strcmp(mood, "worried") == 0) {
    setRingColor(255, 180, 40);        // Amber concern
  } else if (strcmp(mood, "anxious") == 0) {
    setRingColor(255, 95, 20);         // Deep orange
  } else if (strcmp(mood, "scolding") == 0) {
    setRingColor(255, 35, 35);         // Stern red
  } else if (strcmp(mood, "smoke") == 0) {
    setRingColor(255, 0, 80);          // Emergency magenta-red
  }
}
#endif

void handleSerialCommand() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') {
      continue;
    }
    if (c == '\n') {
      cmdBuf[cmdLen] = '\0';
      if (strncmp(cmdBuf, "M:", 2) == 0) {
#if ENABLE_LED_RING
        applyMoodLed(cmdBuf + 2);
#endif
      }
      cmdLen = 0;
    } else if (cmdLen < CMD_BUF_SIZE - 1) {
      cmdBuf[cmdLen++] = c;
    } else {
      cmdLen = 0;
    }
  }
}

bool writeReg8(uint8_t addr, uint8_t reg, uint8_t val) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  Wire.write(val);
  return Wire.endTransmission() == 0;
}

bool writeReg16LE(uint8_t addr, uint8_t reg, uint16_t val) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  Wire.write((uint8_t)(val & 0xFF));
  Wire.write((uint8_t)((val >> 8) & 0xFF));
  return Wire.endTransmission() == 0;
}

bool readRegs(uint8_t addr, uint8_t reg, uint8_t *buf, uint8_t len) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  if (Wire.endTransmission(true) != 0) {
    return false;
  }
  if (Wire.requestFrom(addr, len) < len) {
    return false;
  }
  for (uint8_t i = 0; i < len; i++) {
    buf[i] = Wire.read();
  }
  return true;
}

bool initAHT21() {
  Wire.beginTransmission(AHT21_ADDR);
  if (Wire.endTransmission() != 0) {
    return false;
  }
  if (Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)1) < 1) {
    return false;
  }
  uint8_t status = Wire.read();
  if ((status & 0x08) == 0) {
    Wire.beginTransmission(AHT21_ADDR);
    Wire.write(0xBE);
    Wire.write(0x08);
    Wire.write(0x00);
    if (Wire.endTransmission() != 0) {
      return false;
    }
    delay(10);
  }
  return true;
}

bool readAHT21(float &tempC, float &humPct) {
  Wire.beginTransmission(AHT21_ADDR);
  Wire.write(0xAC);
  Wire.write(0x33);
  Wire.write(0x00);
  if (Wire.endTransmission() != 0) {
    return false;
  }

  // Wait for conversion (~80 ms typical, up to 120 ms max)
  bool ready = false;
  for (uint8_t i = 0; i < 12; i++) {
    delay(10);
    handleSerialCommand();
    if (Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)1) >= 1) {
      uint8_t status = Wire.read();
      if ((status & 0x80) == 0) {
        ready = true;
        break;
      }
    }
  }
  if (!ready) {
    return false;
  }

  uint8_t b[6];
  if (Wire.requestFrom((uint8_t)AHT21_ADDR, (uint8_t)6) < 6) {
    return false;
  }
  for (uint8_t i = 0; i < 6; i++) {
    b[i] = Wire.read();
  }
  if ((b[0] & 0x80) != 0) {
    return false;
  }

  uint32_t rawHum = ((uint32_t)b[1] << 12) | ((uint32_t)b[2] << 4) | ((uint32_t)b[3] >> 4);
  uint32_t rawTemp = (((uint32_t)(b[3] & 0x0F)) << 16) | ((uint32_t)b[4] << 8) | (uint32_t)b[5];

  humPct = (rawHum * 100.0f) / 1048576.0f;
  if (humPct < 0.0f) humPct = 0.0f;
  if (humPct > 100.0f) humPct = 100.0f;

  tempC = ((rawTemp * 200.0f) / 1048576.0f) - 50.0f;
  return true;
}

bool tryInitENS160At(uint8_t addr) {
  Wire.beginTransmission(addr);
  if (Wire.endTransmission() != 0) {
    return false;
  }
  uint8_t idBuf[2] = {0, 0};
  if (!readRegs(addr, ENS160_REG_PART_ID, idBuf, 2)) {
    return false;
  }
  uint16_t partId = (uint16_t)idBuf[0] | ((uint16_t)idBuf[1] << 8);
  if (partId != 0x0160) {
    return false;
  }
  if (!writeReg8(addr, ENS160_REG_OPMODE, 0x02)) {  // Standard Gas Sensing Mode
    return false;
  }
  delay(20);
  ensAddr = addr;
  return true;
}

bool initENS160() {
  if (tryInitENS160At(ENS160_ADDR_PRIMARY)) {
    return true;
  }
  if (tryInitENS160At(ENS160_ADDR_ALT)) {
    return true;
  }
  ensAddr = 0;
  return false;
}

void compensateENS160(float tempC, float humPct) {
  if (ensAddr == 0) {
    return;
  }
  float tempK = tempC + 273.15f;
  if (tempK < 0.0f) tempK = 0.0f;
  uint16_t tIn = (uint16_t)(tempK * 64.0f);
  uint16_t rhIn = (uint16_t)(humPct * 512.0f);
  writeReg16LE(ensAddr, ENS160_REG_TEMP_IN, tIn);
  writeReg16LE(ensAddr, ENS160_REG_RH_IN, rhIn);
}

bool readENS160(uint8_t &validity, uint8_t &aqi, uint16_t &tvoc, uint16_t &eco2) {
  if (ensAddr == 0) {
    return false;
  }
  uint8_t buf[6];
  if (!readRegs(ensAddr, ENS160_REG_DEVICE_STATUS, buf, 6)) {
    return false;
  }
  validity = (buf[0] >> 2) & 0x03;
  aqi = buf[1] & 0x07;
  tvoc = (uint16_t)buf[2] | ((uint16_t)buf[3] << 8);
  eco2 = (uint16_t)buf[4] | ((uint16_t)buf[5] << 8);
  return true;
}

void printNotFoundJson(int present, unsigned long now) {
  uint8_t foundAddrs[8];
  uint8_t foundCount = 0;

  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      if (foundCount < 8) {
        foundAddrs[foundCount++] = addr;
      }
    }
  }

  Serial.print(F("{\"error\":\"ens160_aht21_not_found\",\"aht21\":"));
  Serial.print(ahtReady ? F("true") : F("false"));
  Serial.print(F(",\"ens160\":"));
  Serial.print(ensReady ? F("true") : F("false"));
  Serial.print(F(",\"i2c\":["));
  for (uint8_t i = 0; i < foundCount; i++) {
    if (i > 0) {
      Serial.print(',');
    }
    Serial.print(F("\"0x"));
    if (foundAddrs[i] < 16) {
      Serial.print('0');
    }
    Serial.print(foundAddrs[i], HEX);
    Serial.print('"');
  }
  Serial.print(F("],\"present\":"));
  Serial.print(present);
  Serial.print(F(",\"uptime_ms\":"));
  Serial.print(now);
  Serial.println(F("}"));
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  pinMode(RADAR_OUT_PIN, INPUT);
  Wire.begin();
  // Disable internal 5V I2C pull-ups so the 3.3V ENS160 bus isn't pulled up to 5V.
  digitalWrite(SDA, LOW);
  digitalWrite(SCL, LOW);
  Wire.setClock(50000UL);
  delay(40);  // Allow AHT21 / ENS160 power-on stabilization

#if ENABLE_LED_RING
  ring.begin();
  ring.setBrightness(48);
  setRingColor(255, 175, 130);
#endif

  int present = (digitalRead(RADAR_OUT_PIN) == HIGH) ? 1 : 0;
  ahtReady = initAHT21();
  ensReady = initENS160();
  if (!ahtReady || !ensReady) {
    printNotFoundJson(present, millis());
  }
}

void loop() {
  handleSerialCommand();

  unsigned long now = millis();
  if (now - lastSampleMs < SAMPLE_INTERVAL_MS) {
    return;
  }
  lastSampleMs = now;

  int present = (digitalRead(RADAR_OUT_PIN) == HIGH) ? 1 : 0;

  if (!ahtReady) {
    ahtReady = initAHT21();
  }
  if (!ahtReady) {
    printNotFoundJson(present, now);
    return;
  }

  float tempC = 0.0f;
  float humPct = 0.0f;
  if (!readAHT21(tempC, humPct)) {
    ahtReady = false;
    printNotFoundJson(present, now);
    return;
  }

  if (!ensReady) {
    ensRetryCounter++;
    if (ensRetryCounter >= 5) {
      ensRetryCounter = 0;
      ensReady = initENS160();
    }
  }

  uint8_t validity = 3;
  uint8_t aqi = 0;
  uint16_t tvoc = 0;
  uint16_t eco2 = 400;
  if (ensReady) {
    compensateENS160(tempC, humPct);
    if (!readENS160(validity, aqi, tvoc, eco2)) {
      ensReady = false;
      ensAddr = 0;
      validity = 3;
      aqi = 0;
      tvoc = 0;
      eco2 = 400;
    }
  }

  Serial.print(F("{\"sensor\":\"ens160_aht21\",\"t\":"));
  Serial.print(tempC, 2);
  Serial.print(F(",\"h\":"));
  Serial.print(humPct, 2);
  Serial.print(F(",\"aqi\":"));
  Serial.print(aqi);
  Serial.print(F(",\"tvoc\":"));
  Serial.print(tvoc);
  Serial.print(F(",\"eco2\":"));
  Serial.print(eco2);
  Serial.print(F(",\"ens_valid\":"));
  Serial.print(validity);
  Serial.print(F(",\"present\":"));
  Serial.print(present);
  Serial.print(F(",\"uptime_ms\":"));
  Serial.print(now);
  Serial.println(F("}"));
}
