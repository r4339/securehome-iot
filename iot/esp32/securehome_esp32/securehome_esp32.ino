/*
 * SecureHome — Firmware ESP32
 * ----------------------------------------------------------------------------
 * Rôle : piloter les équipements physiques et dialoguer avec la plateforme
 *        via MQTT sur TLS, avec des messages signés HMAC-SHA256.
 *
 * Câblage (identique à l'inventaire de la plateforme) :
 *   LED salon ...... GPIO 2      Buzzer actif ..... GPIO 25
 *   LED chambre .... GPIO 26     Servo SG90 ....... GPIO 18 (porte)
 *   DHT11 .......... GPIO 4      LCD 16x2 I2C ..... SDA 21 / SCL 22 (adresse 0x27)
 *   Clavier 4x4 .... lignes GPIO 13/14/16/17 · colonnes GPIO 32/33/19/23 (à droite de la porte, extérieur)
 *   PIR HC-SR501 ... GPIO 27     (monté à l'EXTÉRIEUR, au-dessus de la porte, orienté vers l'allée)
 *
 * Bibliothèques (Gestionnaire de bibliothèques Arduino) :
 *   Keypad (Mark Stanley / Alexander Brevig), PubSubClient (Nick O'Leary), ArduinoJson v7, DHT sensor library (Adafruit),
 *   ESP32Servo, LiquidCrystal_I2C. mbedtls est fourni par le core ESP32.
 *
 * Sécurité implémentée côté dispositif :
 *   - TLS vers le broker (certificat CA vérifié) + identifiants MQTT propres à l'ESP32
 *   - Vérification HMAC-SHA256 de CHAQUE commande (clé partagée DEVICE_HMAC_KEY)
 *   - Anti-rejeu : horodatage NTP (±60 s) + mémoire des derniers nonces
 *   - Liste blanche des actions par dispositif
 *   - Chaque ACK / télémétrie / heartbeat est signé
 *
 * Format canonique signé (identique à Python json.dumps(sort_keys=True,
 * separators=(",",":"))) : clés triées alphabétiquement, sans espaces, sans "sig".
 */
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <ESP32Servo.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <Keypad.h>
#include <time.h>
#include "mbedtls/md.h"
#include "secrets.h"   // WIFI_SSID, WIFI_PASS, MQTT_HOST, MQTT_PORT, MQTT_USER, MQTT_PASS, HMAC_KEY, CA_CERT

// ----------------------------------------------------------------- Broches
#define PIN_LED     2
#define PIN_LED2    26
#define PIN_DHT     4
#define PIN_SERVO   18
#define PIN_BUZZER  25
#define PIN_PIR     27

// Clavier 4x4 : '#' = valider, '*' = effacer. Le code est vérifié par la PLATEFORME (empreinte scrypt),
// jamais stocké sur l'ESP32 ; la saisie part dans un message signé HMAC sur MQTT/TLS.
const byte KP_ROWS = 4, KP_COLS = 4;
char kpKeys[KP_ROWS][KP_COLS] = {{'1','2','3','A'},{'4','5','6','B'},{'7','8','9','C'},{'*','0','#','D'}};
byte kpRowPins[KP_ROWS] = {13, 14, 16, 17};
byte kpColPins[KP_COLS] = {32, 33, 19, 23};
Keypad keypad = Keypad(makeKeymap(kpKeys), kpRowPins, kpColPins, KP_ROWS, KP_COLS);
String kpBuffer = "";

// Délai d'entrée LOCAL de secours : si le réseau est coupé, la plateforme ne peut pas décider ;
// l'ESP32 déclenche alors lui-même la sirène si la surveillance n'est pas désarmée à temps.
const unsigned long LOCAL_ENTRY_DELAY_MS = 45000;
unsigned long entryStartedAt = 0;

const char* BASE = "securehome";
const long  MAX_SKEW = 60;           // secondes
const unsigned long HEARTBEAT_MS = 10000;
const unsigned long TELEMETRY_MS = 5000;

WiFiClientSecure net;
PubSubClient mqtt(net);
DHT dht(PIN_DHT, DHT11);
Servo servo;
LiquidCrystal_I2C lcd(0x27, 16, 2);     // adresse 0x27 (parfois 0x3F)

// État CONFIRMÉ des actionneurs (source de vérité renvoyée à la plateforme)
bool ledOn = false, led2On = false, doorOpen = false, alarmOn = false, armed = true, motion = false;
int  servoAngle = 0;
String lastMotionIso = "";
float lastT = NAN, lastH = NAN;

// Mémoire anti-rejeu
String seenNonces[16];
uint8_t nonceIdx = 0;

// ============================================================ Utilitaires
String hmacHex(const String& msg) {
  byte out[32];
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 1);
  mbedtls_md_hmac_starts(&ctx, (const unsigned char*)HMAC_KEY, strlen(HMAC_KEY));
  mbedtls_md_hmac_update(&ctx, (const unsigned char*)msg.c_str(), msg.length());
  mbedtls_md_hmac_finish(&ctx, out);
  mbedtls_md_free(&ctx);
  char hex[65];
  for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", out[i]);
  return String(hex);
}

// Comparaison à temps constant (évite les attaques temporelles)
bool safeEquals(const String& a, const String& b) {
  if (a.length() != b.length()) return false;
  uint8_t r = 0;
  for (size_t i = 0; i < a.length(); i++) r |= a[i] ^ b[i];
  return r == 0;
}

String newNonce() {
  char buf[17];
  for (int i = 0; i < 8; i++) sprintf(buf + i * 2, "%02x", (uint8_t)esp_random());
  return String(buf);
}

String isoNow() {
  time_t now = time(nullptr);
  struct tm t; gmtime_r(&now, &t);
  char buf[32]; strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%S+00:00", &t);
  return String(buf);
}

bool nonceSeen(const String& n) {
  for (auto& s : seenNonces) if (s == n) return true;
  seenNonces[nonceIdx] = n; nonceIdx = (nonceIdx + 1) % 16;
  return false;
}

/* Sérialise un document dont les clés ont été insérées dans l'ordre alphabétique,
   le signe, puis ajoute "sig" et publie. */
void publishSigned(const String& topic, JsonDocument& doc) {
  String canonical; serializeJson(doc, canonical);
  doc["sig"] = hmacHex(canonical);
  String out; serializeJson(doc, out);
  mqtt.publish(topic.c_str(), out.c_str(), false);
}

// ============================================================ Messages sortants
void sendAck(const String& device, const String& cmdNonce, bool ok) {
  JsonDocument doc;                       // clés en ordre alphabétique !
  doc["cmd_nonce"] = cmdNonce;
  doc["device"] = device;
  if (device == "door") {
    JsonObject servoState = doc["linked"]["servo"].to<JsonObject>();
    servoState["angle"] = servoAngle;
    servoState["position"] = doorOpen ? "open" : "closed";
  }
  doc["nonce"] = newNonce();
  doc["ok"] = ok;
  JsonObject st = doc["state"].to<JsonObject>();
  if (device == "led")    { st["power"] = ledOn ? "on" : "off"; }
  if (device == "led2")   { st["power"] = led2On ? "on" : "off"; }
  if (device == "door")   { st["door"] = doorOpen ? "open" : "closed"; }
  if (device == "buzzer") { st["alarm"] = alarmOn ? "on" : "off"; st["armed"] = armed; }
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "ack";
  publishSigned(String(BASE) + "/ack/" + device, doc);
}

void sendHeartbeat() {
  JsonDocument doc;
  JsonArray d = doc["devices"].to<JsonArray>();
  for (const char* k : {"led", "led2", "door", "dht11", "pir", "buzzer", "servo", "lcd", "keypad"}) d.add(k);
  doc["nonce"] = newNonce();
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "heartbeat";
  publishSigned(String(BASE) + "/heartbeat", doc);
}

void sendDht() {
  float t = dht.readTemperature(), h = dht.readHumidity();
  lastT = t; lastH = h;
  if (isnan(t) || isnan(h)) return;      // lecture invalide : rien n'est envoyé
  JsonDocument doc;
  doc["device"] = "dht11";
  doc["humidity"] = serialized(String(h, 1));
  doc["nonce"] = newNonce();
  doc["temperature"] = serialized(String(t, 1));
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "telemetry";
  publishSigned(String(BASE) + "/telemetry/dht11", doc);
}

/* Met à jour l'écran LCD physique puis publie son contenu (signé) pour la maison 3D.
   Le texte est calculé à partir de ce que l'ESP32 mesure réellement. */
void updateLcd() {
  char l1[17], l2[17];
  if (isnan(lastT) || isnan(lastH)) snprintf(l1, sizeof(l1), "DHT11: ERREUR");
  else snprintf(l1, sizeof(l1), "T:%.1fC H:%.0f%%", lastT, lastH);
  if (alarmOn) snprintf(l2, sizeof(l2), "!! ALARME !!");
  else snprintf(l2, sizeof(l2), "%s%s", doorOpen ? "Porte:OUVERTE" : "Porte:FERMEE", armed ? " A" : "");
  lcd.setCursor(0, 0); lcd.print(String(l1) + String("                ").substring(strlen(l1)));
  lcd.setCursor(0, 1); lcd.print(String(l2) + String("                ").substring(strlen(l2)));

  JsonDocument doc;                       // clés triées : device, line1, line2, nonce, ts, type
  doc["device"] = "lcd";
  doc["line1"] = l1;
  doc["line2"] = l2;
  doc["nonce"] = newNonce();
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "telemetry";
  publishSigned(String(BASE) + "/telemetry/lcd", doc);
}

/* Signale un changement d'état décidé localement par l'ESP32 (ex. sirène
   déclenchée par le PIR). Clés triées : device, nonce, state{alarm, armed}, ts, type. */
void sendBuzzerState() {
  JsonDocument doc;
  doc["device"] = "buzzer";
  doc["nonce"] = newNonce();
  JsonObject st = doc["state"].to<JsonObject>();
  st["alarm"] = alarmOn ? "on" : "off";
  st["armed"] = armed;
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "state";
  publishSigned(String(BASE) + "/state/buzzer", doc);
}

/* Saisie du clavier → plateforme. Clés triées : code, device, nonce, ts, type. */
void sendKeypad(const String& code) {
  JsonDocument doc;
  doc["code"] = code;
  doc["device"] = "keypad";
  doc["nonce"] = newNonce();
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "keypad";
  publishSigned(String(BASE) + "/keypad", doc);
}

void sendPir() {
  JsonDocument doc;
  doc["device"] = "pir";
  if (lastMotionIso.length()) doc["last_motion"] = lastMotionIso; else doc["last_motion"] = nullptr;
  doc["motion"] = motion;
  doc["nonce"] = newNonce();
  doc["ts"] = (long)time(nullptr);
  doc["type"] = "telemetry";
  publishSigned(String(BASE) + "/telemetry/pir", doc);
}

// ============================================================ Commandes entrantes
void applyCommand(const String& device, const String& action, const String& nonce) {
  bool ok = true;
  if (device == "led" && (action == "on" || action == "off")) {
    ledOn = action == "on"; digitalWrite(PIN_LED, ledOn);
  } else if (device == "led2" && (action == "on" || action == "off")) {
    led2On = action == "on"; digitalWrite(PIN_LED2, led2On);
  } else if (device == "door" && (action == "open" || action == "close")) {
    doorOpen = action == "open"; servoAngle = doorOpen ? 90 : 0; servo.write(servoAngle);
  } else if (device == "buzzer" && (action == "on" || action == "off")) {
    alarmOn = action == "on"; digitalWrite(PIN_BUZZER, alarmOn);
  } else if (device == "buzzer" && (action == "arm" || action == "disarm")) {
    armed = action == "arm"; if (!armed) { alarmOn = false; digitalWrite(PIN_BUZZER, LOW); entryStartedAt = 0; }
  } else {
    ok = false;                            // action hors liste blanche
  }
  sendAck(device, nonce, ok);
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, len)) return;                 // JSON invalide → ignoré

  const char* sig = doc["sig"] | "";
  String action = doc["action"] | "", by = doc["by"] | "", device = doc["device"] | "",
         nonce = doc["nonce"] | "", type = doc["type"] | "";
  long ts = doc["ts"] | 0L;

  // Reconstruction du message canonique (clés triées : action, by, device, nonce, ts, type)
  JsonDocument canon;
  canon["action"] = action; canon["by"] = by; canon["device"] = device;
  canon["nonce"] = nonce; canon["ts"] = ts; canon["type"] = type;
  String c; serializeJson(canon, c);

  if (!safeEquals(hmacHex(c), String(sig))) { Serial.println("[SEC] signature invalide → rejet"); return; }
  if (labs((long)time(nullptr) - ts) > MAX_SKEW) { Serial.println("[SEC] message périmé → rejet"); return; }
  if (nonceSeen(nonce)) { Serial.println("[SEC] rejeu détecté → rejet"); return; }
  if (type != "cmd") return;

  applyCommand(device, action, nonce);
}

// ============================================================ Connexions
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) { delay(400); Serial.print("."); }
  Serial.printf("\nWi-Fi OK : %s\n", WiFi.localIP().toString().c_str());
  configTime(0, 0, "pool.ntp.org", "time.google.com");           // horloge pour l'anti-rejeu
  while (time(nullptr) < 1700000000) delay(200);
}

void connectMqtt() {
  while (!mqtt.connected()) {
    String id = "esp32-securehome-" + String((uint32_t)ESP.getEfuseMac(), HEX);
    if (mqtt.connect(id.c_str(), MQTT_USER, MQTT_PASS)) {
      mqtt.subscribe((String(BASE) + "/cmd/+").c_str(), 1);
      Serial.println("MQTT/TLS connecté");
      sendHeartbeat();
    } else {
      Serial.printf("MQTT échec (%d), nouvel essai…\n", mqtt.state());
      delay(3000);
    }
  }
}

// ============================================================ Setup / loop
void setup() {
  Serial.begin(115200);
  pinMode(PIN_LED, OUTPUT); pinMode(PIN_LED2, OUTPUT); pinMode(PIN_BUZZER, OUTPUT);
  lcd.init(); lcd.backlight(); lcd.print("SecureHome..."); pinMode(PIN_PIR, INPUT);
  dht.begin();
  servo.attach(PIN_SERVO); servo.write(0);

  connectWifi();
  net.setCACert(CA_CERT);                 // vérification du certificat du broker
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(768);
  mqtt.setCallback(onMessage);
}

unsigned long lastHb = 0, lastTel = 0;

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();
  if (!mqtt.connected()) connectMqtt();
  mqtt.loop();

  // Détection de mouvement (front montant)
  bool m = digitalRead(PIN_PIR);
  if (m != motion) {
    motion = m;
    if (motion) {
      lastMotionIso = isoNow();
      // Pas de sirène immédiate : la plateforme ouvre un délai d'entrée (code attendu).
      if (armed && !alarmOn && entryStartedAt == 0) entryStartedAt = millis();
    }
    sendPir();
  }

  // Clavier : chiffres accumulés, '*' efface, '#' envoie la saisie à la plateforme
  char k = keypad.getKey();
  if (k) {
    if (k == '*') kpBuffer = "";
    else if (k == '#') { if (kpBuffer.length()) sendKeypad(kpBuffer); kpBuffer = ""; }
    else if (isdigit(k) && kpBuffer.length() < 8) kpBuffer += k;
  }

  // Secours hors ligne : délai d'entrée local dépassé sans désarmement → sirène
  if (entryStartedAt && armed && !alarmOn && millis() - entryStartedAt > LOCAL_ENTRY_DELAY_MS) {
    if (!mqtt.connected()) { alarmOn = true; digitalWrite(PIN_BUZZER, HIGH); sendBuzzerState(); }
    entryStartedAt = 0;
  }

  unsigned long now = millis();
  if (now - lastHb > HEARTBEAT_MS) { lastHb = now; sendHeartbeat(); }
  if (now - lastTel > TELEMETRY_MS) { lastTel = now; sendDht(); updateLcd(); }
}
