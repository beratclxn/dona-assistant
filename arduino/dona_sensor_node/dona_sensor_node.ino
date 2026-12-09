/*
 * Dona Care Station — Arduino Nano Sensor Bridge
 *
 * Hardware:
 *   1) BME680 (I2C):
 *        VCC -> 3.3V (or 5V if your breakout has an onboard 3.3V regulator)
 *        GND -> GND
 *        SDA -> A4
 *        SCL -> A5
 *      Libraries required (Arduino Library Manager):
 *        - Adafruit BME680 Library
 *        - Adafruit Unified Sensor
 *
 *   2) HLK-LD2410C mmWave Radar:
 *        VCC -> 5V
 *        GND -> GND
 *        OUT -> D2
 *      Why OUT pin instead of UART?
 *        The HLK-LD2410C defaults to 256000 baud on its UART pins, which is too fast
 *        for AVR SoftwareSerial on an Arduino Nano (16 MHz), while the Nano's single
 *        hardware UART (Serial, D0/D1) is dedicated to USB communication with the Mac.
 *        Configure detection distance & sensitivity via Bluetooth using Hi-Link's
 *        "HLKRadarTool" mobile app; the radar then outputs a clean HIGH/LOW presence
 *        signal on its OUT pin.
 *
 *   3) Optional WS2812B LED Ring (set ENABLE_LED_RING to 1 to enable):
 *        5V  -> External 5V (or Arduino 5V if < 8 LEDs at low brightness)
 *        GND -> Common GND
 *        DIN -> D6 (via 330-470 ohm resistor)
 *      Library required when enabled:
 *        - Adafruit NeoPixel
 *
 * Serial Protocol (115200 baud, newline-delimited):
 *   Arduino -> Mac (every 3 s, low self-heating cadence):
 *     {"t":23.45,"h":46.20,"p":1012.35,"gas":185420,"present":1,"uptime_ms":12050}
 *   Mac -> Arduino (optional LED mood command):
 *     M:calm\n | M:worried\n | M:anxious\n | M:scolding\n | M:smoke\n | M:listening\n
 */

#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BME680.h>

#define ENABLE_LED_RING 0
#define RADAR_OUT_PIN 2
#define LED_PIN 6
#define LED_COUNT 16

#define SERIAL_BAUD 115200
#define SAMPLE_INTERVAL_MS 3000UL

#if ENABLE_LED_RING
#include <Adafruit_NeoPixel.h>
Adafruit_NeoPixel ring(LED_COUNT, LED_PIN, NEO_GRB + NEO_KHZ800);
#endif

Adafruit_BME680 bme;
bool bmeReady = false;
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
      // Overflow guard: reset buffer
      cmdLen = 0;
    }
  }
}

bool initBME680() {
  if (bme.begin(0x76) || bme.begin(0x77)) {
    bme.setTemperatureOversampling(BME680_OS_8X);
    bme.setHumidityOversampling(BME680_OS_2X);
    bme.setPressureOversampling(BME680_OS_4X);
    bme.setIIRFilterSize(BME680_FILTER_SIZE_3);
    bme.setGasHeater(320, 100);  // 320 C for 100 ms (~3.3% duty cycle at 3 s interval to minimize self-heating)
    return true;
  }
  return false;
}

uint8_t readReg(uint8_t addr, uint8_t reg) {
  Wire.beginTransmission(addr);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) {
    return 0;
  }
  if (Wire.requestFrom(addr, (uint8_t)1) < 1) {
    return 0;
  }
  return Wire.read();
}

void printBmeNotFoundJson(int present, unsigned long now) {
  uint8_t foundAddrs[8];
  uint8_t foundCount = 0;
  uint8_t detectedAddr = 0;

  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      if (foundCount < 8) {
        foundAddrs[foundCount++] = addr;
      }
      if (addr == 0x76 || addr == 0x77) {
        detectedAddr = addr;
      }
    }
  }

  Serial.print(F("{\"error\":\"bme680_not_found\",\"i2c\":["));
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
  Serial.print(']');

  if (detectedAddr != 0) {
    uint8_t chipId = readReg(detectedAddr, 0xD0);
    Serial.print(F(",\"chip_id\":\"0x"));
    if (chipId < 16) {
      Serial.print('0');
    }
    Serial.print(chipId, HEX);
    Serial.print('"');
  }

  Serial.print(F(",\"present\":"));
  Serial.print(present);
  Serial.print(F(",\"uptime_ms\":"));
  Serial.print(now);
  Serial.println(F("}"));
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  pinMode(RADAR_OUT_PIN, INPUT);
  Wire.begin();
  Wire.setClock(100000UL);

#if ENABLE_LED_RING
  ring.begin();
  ring.setBrightness(48);
  setRingColor(255, 175, 130);
#endif

  int present = (digitalRead(RADAR_OUT_PIN) == HIGH) ? 1 : 0;
  bmeReady = initBME680();
  if (!bmeReady) {
    printBmeNotFoundJson(present, millis());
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

  if (!bmeReady) {
    bmeReady = initBME680();
    if (!bmeReady) {
      printBmeNotFoundJson(present, now);
      return;
    }
  }

  if (!bme.performReading()) {
    Serial.print(F("{\"error\":\"bme680_read_failed\",\"present\":"));
    Serial.print(present);
    Serial.print(F(",\"uptime_ms\":"));
    Serial.print(now);
    Serial.println(F("}"));
    return;
  }

  float tempC = bme.temperature;
  float humPct = bme.humidity;
  float presHpa = bme.pressure / 100.0f;
  unsigned long gasOhm = bme.gas_resistance;

  Serial.print(F("{\"t\":"));
  Serial.print(tempC, 2);
  Serial.print(F(",\"h\":"));
  Serial.print(humPct, 2);
  Serial.print(F(",\"p\":"));
  Serial.print(presHpa, 2);
  Serial.print(F(",\"gas\":"));
  Serial.print(gasOhm);
  Serial.print(F(",\"present\":"));
  Serial.print(present);
  Serial.print(F(",\"uptime_ms\":"));
  Serial.print(now);
  Serial.println(F("}"));
}
