/*
 * TEST 3: HLK-LD2410C mmWave Radar Live Monitor (Arduino IDE Serial Monitor)
 * Serial Monitor baud rate: 115200
 * No external libraries required.
 *
 * Wiring:
 *   VCC -> 5V
 *   GND -> GND
 *   OUT -> D2
 *   (TX/RX left unconnected; Nano onboard LED D13 mirrors presence)
 */

#define RADAR_OUT_PIN 2

int lastState = -1;
unsigned long lastPrintMs = 0;
unsigned long lastLoopMs = 0;
unsigned long stateStartMs = 0;
unsigned long presentTotalMs = 0;
unsigned long triggerCount = 0;

void setup() {
  Serial.begin(115200);
  pinMode(RADAR_OUT_PIN, INPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  delay(300);

  lastLoopMs = millis();
  stateStartMs = lastLoopMs;
  Serial.println(F("=== HLK-LD2410C mmWave Radar Monitor Started (115200 baud) ==="));
}

void loop() {
  unsigned long now = millis();
  unsigned long dt = now - lastLoopMs;
  lastLoopMs = now;

  int state = digitalRead(RADAR_OUT_PIN);
  digitalWrite(LED_BUILTIN, state == HIGH ? HIGH : LOW);

  if (state == HIGH) {
    presentTotalMs += dt;
  }

  if (state != lastState) {
    unsigned long prevDurSec = (now - stateStartMs) / 1000UL;
    if (lastState != -1) {
      Serial.print(F("  (Previous state lasted "));
      Serial.print(prevDurSec);
      Serial.println(F("s)"));
    }
    lastState = state;
    stateStartMs = now;
    if (state == HIGH) {
      triggerCount++;
      Serial.println(F(">>> EVENT: PRESENCE DETECTED (D2 = HIGH)"));
    } else {
      Serial.println(F(">>> EVENT: ROOM EMPTY (D2 = LOW)"));
    }
  }

  if (now - lastPrintMs >= 500UL) {
    lastPrintMs = now;
    float stateDurSec = (now - stateStartMs) / 1000.0f;
    float presentPct = (now > 0) ? ((float)presentTotalMs * 100.0f / (float)now) : 0.0f;

    Serial.print(state == HIGH ? F("[##########] PRESENT ") : F("[..........] EMPTY   "));
    Serial.print(F("| Raw D2="));
    Serial.print(state);
    Serial.print(F(" | StateFor="));
    Serial.print(stateDurSec, 1);
    Serial.print(F("s | Triggers="));
    Serial.print(triggerCount);
    Serial.print(F(" | PresentTime="));
    Serial.print(presentTotalMs / 1000UL);
    Serial.print(F("s ("));
    Serial.print(presentPct, 0);
    Serial.print(F("%) | Uptime="));
    Serial.print(now / 1000UL);
    Serial.println(F("s"));
  }

  delay(25);
}
