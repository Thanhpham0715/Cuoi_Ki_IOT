#include <Adafruit_NeoPixel.h>

constexpr uint8_t TRIG_PIN = 7;
constexpr uint8_t ECHO_PIN = 8;
constexpr uint8_t LED_PIN = 6;
constexpr uint8_t LED_COUNT = 16;
constexpr uint8_t BRIGHTNESS = 24;
constexpr float NEAR_CM = 20.0f;
constexpr unsigned long PRESENCE_HOLD_MS = 20000;
constexpr unsigned long WELCOME_LIGHT_MS = 10000;
constexpr unsigned long rearmAfterMs = 1500;
constexpr unsigned long sessionLightTimeoutMs = 5000;
constexpr unsigned long SAMPLE_INTERVAL_MS = 120;
constexpr unsigned long REPORT_INTERVAL_MS = 1000;

Adafruit_NeoPixel ring(LED_COUNT, LED_PIN, NEO_GRB + NEO_KHZ800);
bool present = false;
bool lightOn = false;
bool welcomeArmed = true;
bool welcomeLight = false;
bool sessionLight = false;
uint8_t nearSamples = 0;
unsigned long lastNear = 0;
unsigned long welcomeStarted = 0;
unsigned long lastSessionCommand = 0;
unsigned long lastSample = 0;
unsigned long lastReport = 0;

float readDistanceCm() {
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long echoUs = pulseIn(ECHO_PIN, HIGH, 25000);
  return echoUs * 0.01715f;
}

void sendPresence() {
  Serial.println(present ? F("PRESENCE 1") : F("PRESENCE 0"));
}

void readSessionLight(unsigned long now) {
  while (Serial.available()) {
    int command = Serial.read();
    if (command == 'L') {
      sessionLight = true;
      lastSessionCommand = now;
      welcomeLight = false;
    } else if (command == 'l') {
      sessionLight = false;
    }
  }
  if (sessionLight && now - lastSessionCommand >= sessionLightTimeoutMs) {
    sessionLight = false;
  }
}

void updateLight(unsigned long now) {
  if (welcomeLight && now - welcomeStarted >= WELCOME_LIGHT_MS) {
    welcomeLight = false;
  }
  bool nextLight = sessionLight || welcomeLight;
  if (nextLight == lightOn) return;
  lightOn = nextLight;
  ring.fill(lightOn ? ring.Color(255, 255, 255) : 0);
  ring.show();
  Serial.println(lightOn ? F("LIGHT 1") : F("LIGHT 0"));
}

void setup() {
  pinMode(TRIG_PIN, OUTPUT);
  digitalWrite(TRIG_PIN, LOW);
  pinMode(ECHO_PIN, INPUT);
  ring.begin();
  ring.setBrightness(BRIGHTNESS);
  ring.clear();
  ring.show();
  Serial.begin(115200);
  sendPresence();
}

void loop() {
  unsigned long now = millis();
  readSessionLight(now);
  updateLight(now);
  if (now - lastSample < SAMPLE_INTERVAL_MS) return;
  lastSample = now;

  float distance = readDistanceCm();
  bool near = distance >= 2.0f && distance <= NEAR_CM;
  if (near && nearSamples < 2) ++nearSamples;
  if (!near) nearSamples = 0;

  now = millis();
  if (nearSamples >= 2) {
    lastNear = now;
    if (welcomeArmed) {
      welcomeArmed = false;
      if (!sessionLight) {
        welcomeLight = true;
        welcomeStarted = now;
      }
    }
  } else if (!near && now - lastNear >= rearmAfterMs) {
    welcomeArmed = true;
  }
  updateLight(now);
  bool nextPresence = nearSamples >= 2 || (present && now - lastNear < PRESENCE_HOLD_MS);
  if (nextPresence != present) {
    present = nextPresence;
    sendPresence();
    lastReport = now;
  } else if (now - lastReport >= REPORT_INTERVAL_MS) {
    sendPresence();
    lastReport = now;
  }
}
