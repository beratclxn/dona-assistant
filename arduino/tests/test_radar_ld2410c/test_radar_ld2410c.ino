/*
 * TEST 3: HLK-LD2410C mmWave Radar Testi (Arduino IDE Serial Monitor)
 * Serial Monitor hizi: 115200 baud
 * Kutuphane gerektirmez.
 *
 * Baglanti:
 *   VCC -> 5V
 *   GND -> GND
 *   OUT -> D2
 *   (TX / RX bos birakilir; Nano uzerindeki D13 LED'i varlikta yanar)
 */

#define RADAR_OUT_PIN 2

int lastState = -1;
unsigned long lastPrintMs = 0;
unsigned long detectionCount = 0;

void setup() {
  Serial.begin(115200);
  pinMode(RADAR_OUT_PIN, INPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  delay(300);
  Serial.println(F("=== HLK-LD2410C Radar Testi Basladi (115200 baud) ==="));
}

void loop() {
  int state = digitalRead(RADAR_OUT_PIN);
  digitalWrite(LED_BUILTIN, state == HIGH ? HIGH : LOW);

  if (state != lastState) {
    lastState = state;
    if (state == HIGH) {
      detectionCount++;
      Serial.println(F(">>> DEGISIM: VAR (HIGH) - Hareket/insan algilandi"));
    } else {
      Serial.println(F(">>> DEGISIM: YOK (LOW) - Alan bos"));
    }
  }

  unsigned long now = millis();
  if (now - lastPrintMs >= 1000UL) {
    lastPrintMs = now;
    Serial.print(F("Durum: "));
    Serial.print(state == HIGH ? F("VAR (1)") : F("YOK (0)"));
    Serial.print(F(" | Toplam Tetik: "));
    Serial.print(detectionCount);
    Serial.print(F(" | Sure: "));
    Serial.print(now / 1000UL);
    Serial.println(F(" sn"));
  }

  delay(50);
}
