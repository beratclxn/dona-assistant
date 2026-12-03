/*
 * TEST 1: Arduino Nano I2C Tarayici & Bosch Cip Kimligi
 * Serial Monitor hizi: 115200 baud
 *
 * Baglanti (BME680):
 *   VCC -> 3.3V (kartta voltaj regulatoru varsa 5V)
 *   GND -> GND
 *   SDA -> A4
 *   SCL -> A5
 *   CS  -> 3.3V (6 pinli kartta I2C modu icin sart)
 *   SDO -> GND  (I2C adresini 0x76 yapar)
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

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(100000UL);
  delay(300);
  Serial.println(F("=== I2C Tarayici Basladi (115200 baud) ==="));
}

void loop() {
  int found = 0;
  Serial.println(F("Taraniyor..."));

  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      found++;
      Serial.print(F("  [BULUNDU] I2C Adres: 0x"));
      if (addr < 16) Serial.print('0');
      Serial.print(addr, HEX);

      if (addr == 0x76 || addr == 0x77) {
        uint8_t id = readChipId(addr);
        Serial.print(F(" | Chip ID (0xD0): 0x"));
        if (id < 16) Serial.print('0');
        Serial.print(id, HEX);

        if (id == 0x61) {
          Serial.print(F(" -> BME680 / BME688 (DOGRU!)"));
        } else if (id == 0x60) {
          Serial.print(F(" -> DIKKAT: Bu BME280 (BME680 degil)"));
        } else if (id == 0x58) {
          Serial.print(F(" -> DIKKAT: Bu BMP280 (BME680 degil)"));
        } else {
          Serial.print(F(" -> Bilinmeyen Bosch/I2C cipi"));
        }
      }
      Serial.println();
    }
  }

  if (found == 0) {
    Serial.println(F("  [BOS] I2C hatinda hic cihaz yok!"));
    Serial.println(F("  Kontrol: A4=SDA, A5=SCL, CS=3.3V, SDO=GND, VCC=3.3V veya 5V, pin lehimi."));
  }

  delay(2000);
}
