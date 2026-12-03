/*
 * TEST 2: BME680 Okuma Testi (Arduino IDE Serial Monitor)
 * Serial Monitor hizi: 115200 baud
 * Gerekli kutuphaneler: Adafruit BME680 Library + Adafruit Unified Sensor
 *
 * Baglanti:
 *   VCC -> 3.3V (kartta voltaj regulatoru varsa 5V)
 *   GND -> GND
 *   SDA -> A4
 *   SCL -> A5
 *   CS  -> 3.3V (6 pinli kartta I2C modu icin)
 *   SDO -> GND  (0x76 adresi icin)
 */

#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BME680.h>

Adafruit_BME680 bme;
bool bmeReady = false;

bool connectBME680() {
  if (bme.begin(0x76)) {
    Serial.println(F("BME680 bulundu! Adres: 0x76"));
  } else if (bme.begin(0x77)) {
    Serial.println(F("BME680 bulundu! Adres: 0x77"));
  } else {
    return false;
  }

  bme.setTemperatureOversampling(BME680_OS_8X);
  bme.setHumidityOversampling(BME680_OS_2X);
  bme.setPressureOversampling(BME680_OS_4X);
  bme.setIIRFilterSize(BME680_FILTER_SIZE_3);
  bme.setGasHeater(320, 150);
  return true;
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(100000UL);
  delay(300);
  Serial.println(F("=== BME680 Test Basladi (115200 baud) ==="));
}

void loop() {
  if (!bmeReady) {
    bmeReady = connectBME680();
    if (!bmeReady) {
      Serial.println(F("BME680 bulunamadi (0x76 / 0x77). Kablo/lehim/CS/VCC kontrol edin..."));
      delay(2000);
      return;
    }
  }

  if (!bme.performReading()) {
    Serial.println(F("BME680 okuma hatasi! Tekrar deneniyor..."));
    bmeReady = false;
    delay(1000);
    return;
  }

  Serial.print(F("Sicaklik: "));
  Serial.print(bme.temperature, 2);
  Serial.print(F(" C | Nem: "));
  Serial.print(bme.humidity, 2);
  Serial.print(F(" % | Basinc: "));
  Serial.print(bme.pressure / 100.0f, 2);
  Serial.print(F(" hPa | Gaz: "));
  Serial.print(bme.gas_resistance / 1000.0f, 1);
  Serial.println(F(" kOhm"));

  delay(1000);
}
