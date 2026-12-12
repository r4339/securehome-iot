#include <WiFi.h>
#include <ArduinoJson.h>
#include <mbedtls/md.h>
#include <esp_system.h>
#include <time.h>
#include "secrets.h"
#include <PubSubClient.h>
#include <DHT.h>
#include <ESP32Servo.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <WiFiClientSecure.h>
// ===== CONFIGURATION WIFI =====
const char* ssid = "SmartHome";
const char* password = WIFI_PASS;

// ===== CONFIGURATION MQTT =====
const char* mqtt_server = "10.75.207.156";
const int mqtt_port = 8883;
const char* mqtt_user = "esp32";
const char* mqtt_password = MQTT_PASSWORD;

// ===== CERTIFICAT TLS =====
const char* ca_cert = R"PEM(
-----BEGIN CERTIFICATE-----
MIIDITCCAgmgAwIBAgIUQ79zEDK3Xb0h3uQ+/cd9HLy0EekwDQYJKoZIhvcNAQEL
BQAwGDEWMBQGA1UEAwwNU2VjdXJlSG9tZS1DQTAeFw0yNjEyMDkyMjUyMTJaFw0y
NzEyMDkyMjUyMTJaMBgxFjAUBgNVBAMMDVNlY3VyZUhvbWUtQ0EwggEiMA0GCSqG
SIb3DQEBAQUAA4IBDwAwggEKAoIBAQDHV77CYtM8tBbYl1Z/+9ixfRiz7isxnftH
BAFu47mTkyn1Eb7YCuSiGzN4bmpUyqBY9bYA8bO2PhPG4GAQZdUTJINQ3k6PimNy
LusoPxFBZoPsNnOIv8z/TkFIKfgcvJ8T3CK5BYqz9okb1t98lsIoKFgT+B30NuuH
xyN8g8nww7zsdtmg6ZolG6kdZZzxO/O1TGoG5DSR7azCiXGJeC/jAUvvSwItEorZ
8WZFWr8rm/ZZ2lVDNEDMzhY/bFmdCheb7XXH5a9vLy1w+mRvJqQrNbPgEVnR5RNE
PjvOHSP97stzHWofH2fdi1djnKs6Tv1D2bFMwbjEAP2lZuVBwspTAgMBAAGjYzBh
MB0GA1UdDgQWBBQGsFUm1r0aWBXnwONPnoh59pp9czAfBgNVHSMEGDAWgBQGsFUm
1r0aWBXnwONPnoh59pp9czAPBgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIB
BjANBgkqhkiG9w0BAQsFAAOCAQEAUXMPaD5NpBcB3gqMcshHJF8GxTeqezcpiMgS
WjU8GbQS4fbOZvx7rjz0W0SaY39/Z0hP7UqE8ghkEwRQI9p+mURrxkozZMMd+q//
hQ74U3csIyVfUAga7VZxO5CbZly/K3Vlri/QxGGI3oH63KnxuKEuHR2kBAGjwt/A
8ZUnlpu/c8l2Euc/zrK10DuI9+xjvD3JPe79hjOmdWWOJtIFAU3TMQNGB90sGB2H
1py7IkIqurksellVZ6GoxbDPmLJsY3jCkgEWzW29zDdYmKLR5rSGtNNBQWn8Fwn+
S392Yit6EGgMoNX9QL53z4F0VigquiIKgR7wVbPAk5XLNpVaag==
-----END CERTIFICATE-----
)PEM";
// ===== CONFIGURATION GPIO =====
#define DHT_PIN 4
#define LED_PIN 21
#define BUZZER_PIN 19
#define SERVO_PIN 18
#define SDA_PIN 23
#define SCL_PIN 22
#define DHTTYPE DHT11

// ===== BROCHES DU CLAVIER =====
#define F1 16
#define F4 17
#define C1 5
#define C2 15

// ===== CONFIGURATION CODE SECRET =====
const String codeSecret = KEYPAD_CODE;
String saisieCode = "";
const unsigned long antiRebond = 50;
char derniereToucheBrute = '\0';
char toucheStable = '\0';
unsigned long dernierChangement = 0;

// ===== GESTION AFFICHAGE LCD =====
bool saisieEnCours = false;
bool affichageResultat = false;
unsigned long debutResultat = 0;
unsigned long derniereSaisie = 0;
const unsigned long dureeResultat = 3000;
const unsigned long delaiSaisie = 15000;

// ===== INITIALISATION =====
const bool buzzerActif = false;
const bool buzzerAutorise = true; // false pour un test sans buzzer
DHT dht(DHT_PIN, DHTTYPE);
Servo porte;
LiquidCrystal_I2C lcd27(0x27, 16, 2);
LiquidCrystal_I2C lcd3F(0x3F, 16, 2);
LiquidCrystal_I2C* lcd = nullptr;
WiFiClientSecure espClient;
PubSubClient client(espClient);
unsigned long derniereMesure = 0;
unsigned long derniereTentative = 0;
bool ledAllumee = false;
bool buzzerAllume = false;
int tentativesIncorrectes = 0;
bool porteOuverte = false;
float derniereTemperature = NAN;
float derniereHumidite = NAN;

// ===== SCANNER I2C =====
void scannerI2C() {
  Serial.println("Recherche des appareils I2C...");
  for (byte adresse = 1; adresse < 127; adresse++) {
    Wire.beginTransmission(adresse);
    byte erreur = Wire.endTransmission();
    if (erreur == 0) {
      Serial.print("Appareil I2C trouve : 0x");
      Serial.println(adresse, HEX);
      if (adresse == 0x27) {
        lcd = &lcd27;
      }
      else if (adresse == 0x3F && lcd == nullptr) {
        lcd = &lcd3F;
      }
    }
  }
  if (lcd == nullptr) {
    Serial.println("LCD non detecte !");
  }
}

// ===== INITIALISATION LCD =====
void initialiserLCD() {
  Wire.begin(SDA_PIN, SCL_PIN);
  scannerI2C();
  if (lcd != nullptr) {
    lcd->init();
    lcd->backlight();
    lcd->setCursor(0, 0);
    lcd->print("SmartHome IoT");
    lcd->setCursor(0, 1);
    lcd->print("Demarrage...");
    Serial.println("LCD initialise !");
  }
}

// ===== AFFICHAGE TEMPERATURE ET HUMIDITE =====
void afficherLCD(float temperature, float humidite) {
  if (lcd == nullptr) {
    return;
  }
  // Ne pas effacer la saisie du clavier
  if (saisieEnCours || affichageResultat) {
    return;
  }
  lcd->setCursor(0, 0);
  lcd->print("                ");
  lcd->setCursor(0, 0);
  lcd->print("Temp: ");
  lcd->print(temperature, 1);
  lcd->write((uint8_t)223);
  lcd->print("C");
  lcd->setCursor(0, 1);
  lcd->print("                ");
  lcd->setCursor(0, 1);
  lcd->print("Hum: ");
  lcd->print(humidite, 1);
  lcd->print(" %");
}

// ===== AFFICHAGE DU CODE SECRET =====
void afficherSaisieCode() {
  if (lcd == nullptr) {
    return;
  }
  lcd->clear();
  lcd->setCursor(0, 0);
  lcd->print("Entrer le code:");
  lcd->setCursor(0, 1);
  // Afficher des etoiles au lieu des chiffres
  for (unsigned int i = 0; i < saisieCode.length(); i++) {
    lcd->print("*");
  }
}

// ===== AFFICHAGE RESULTAT AUTHENTIFICATION =====
void afficherMessageCode(const char* ligne1,
                         const char* ligne2) {
  saisieEnCours = false;
  affichageResultat = true;
  debutResultat = millis();
  if (lcd != nullptr) {
    lcd->clear();
    lcd->setCursor(0, 0);
    lcd->print(ligne1);
    lcd->setCursor(0, 1);
    lcd->print(ligne2);
  }
}

// ===== COMMANDE BUZZER =====
void commanderBuzzer(bool etat) {
  if (!buzzerAutorise) return;
  if (buzzerActif) {
    digitalWrite(BUZZER_PIN, etat ? HIGH : LOW);
  } else {
    if (etat) {
      tone(BUZZER_PIN, 2000);
    } else {
      noTone(BUZZER_PIN);
    }
  }
}

void publierEtats();
bool commanderPorte(bool ouvrir);

// Protocole Flask : JSON canonique, HMAC, horodatage et nonce.
unsigned long dernierHeartbeat = 0;
bool ntpLance = false;
struct ReplayEntry { String nonce; int64_t expiration; };
ReplayEntry replay[64];
String hexBytes(const uint8_t* b, size_t n) {
  const char* h = "0123456789abcdef"; String out;
  for(size_t i=0;i<n;i++){ out += h[b[i]>>4]; out += h[b[i]&15]; }
  return out;
}
String signature(const String& body) {
  uint8_t key[64] = {0};
  uint8_t ipad[64];
  uint8_t opad[64];
  uint8_t inner[32];
  uint8_t digest[32];

  size_t keyLen = strlen(HMAC_KEY);

  const mbedtls_md_info_t* info =
      mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);

  if (info == nullptr) return "";

  // Preparation de la cle
  if (keyLen > 64) {
    if (mbedtls_md(
          info,
          (const unsigned char*)HMAC_KEY,
          keyLen,
          key
        ) != 0) return "";
  } else {
    memcpy(key, HMAC_KEY, keyLen);
  }

  // Preparation des blocs HMAC
  for (int i = 0; i < 64; i++) {
    ipad[i] = key[i] ^ 0x36;
    opad[i] = key[i] ^ 0x5C;
  }

  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);

  int ret = mbedtls_md_setup(&ctx, info, 0);

  // Premier calcul SHA-256
  if (ret == 0)
    ret = mbedtls_md_starts(&ctx);

  if (ret == 0)
    ret = mbedtls_md_update(&ctx, ipad, 64);

  if (ret == 0)
    ret = mbedtls_md_update(
        &ctx,
        (const unsigned char*)body.c_str(),
        body.length()
    );

  if (ret == 0)
    ret = mbedtls_md_finish(&ctx, inner);

  // Deuxieme calcul SHA-256
  if (ret == 0)
    ret = mbedtls_md_starts(&ctx);

  if (ret == 0)
    ret = mbedtls_md_update(&ctx, opad, 64);

  if (ret == 0)
    ret = mbedtls_md_update(&ctx, inner, 32);

  if (ret == 0)
    ret = mbedtls_md_finish(&ctx, digest);

  mbedtls_md_free(&ctx);

  if (ret != 0) return "";

  return hexBytes(digest, 32);
}
bool heureOK(){ return time(nullptr)>1700000000; }
bool envoyerSigne(const String& topic, JsonDocument& d) {
  if(!client.connected() || !heureOK()) return false;
  // Les appelants inserent les champs dans l'ordre alphabetique.
  String body; serializeJson(d,body);
  String sig=signature(body); if(sig.length()!=64) return false;
  d["sig"]=sig; String wire; serializeJson(d,wire);
  return client.publish(topic.c_str(),wire.c_str());
}
String nonceNeuf(){ uint8_t b[8]; esp_fill_random(b,sizeof(b)); return hexBytes(b,8); }
void etatPour(JsonObject o, const String& dev){
  if(dev=="led") o["power"]=ledAllumee?"on":"off";
  else if(dev=="door") o["door"]=porteOuverte?"open":"closed";
  else if(dev=="servo"){o["angle"]=porteOuverte?90:0; o["position"]=porteOuverte?"open":"closed";}
  else if(dev=="buzzer"){o["alarm"]=buzzerAllume?"on":"off";o["armed"]=false;}
}
void heartbeatSigne(){
  if(!heureOK() || !client.connected()) return;
  JsonDocument d; JsonArray a=d["devices"].to<JsonArray>();
  a.add("led");a.add("buzzer");a.add("keypad");
  if(porte.attached()){a.add("door");a.add("servo");}
  if(!isnan(derniereTemperature)) a.add("dht11");
  d["nonce"]=nonceNeuf(); JsonObject st=d["states"].to<JsonObject>();
  etatPour(st["buzzer"].to<JsonObject>(),"buzzer");
  if(porte.attached()) etatPour(st["door"].to<JsonObject>(),"door");
  etatPour(st["led"].to<JsonObject>(),"led");
  if(porte.attached()) etatPour(st["servo"].to<JsonObject>(),"servo");
  d["ts"]=(int64_t)time(nullptr);d["type"]="heartbeat";
  envoyerSigne("securehome/heartbeat",d);
}
void mesureSignee(float t,float h){
  JsonDocument d;d["device"]="dht11";d["humidity"]=serialized(String(h,1));
  d["nonce"]=nonceNeuf();d["temperature"]=serialized(String(t,1));
  d["ts"]=(int64_t)time(nullptr);d["type"]="telemetry";
  envoyerSigne("securehome/telemetry/dht11",d);
}
bool accepterNonce(const String& n,int64_t ts){
  int64_t now=time(nullptr);int libre=-1;
  for(int i=0;i<64;i++){
    if(replay[i].expiration<now){if(libre<0)libre=i;}
    else if(replay[i].nonce==n)return false;
  }
  if(libre<0)return false;
  replay[libre].nonce=n;replay[libre].expiration=ts+60;return true;
}
void commandeSignee(const String& topic,const String& msg){
  JsonDocument d;if(deserializeJson(d,msg)||!heureOK()||d.size()!=7)return;
  for(const char* k : {"action","by","device","nonce","type","sig"}) if(!d[k].is<const char*>())return;
  if(!d["ts"].is<int64_t>())return;
  String dev=d["device"].as<String>(), action=d["action"].as<String>(), n=d["nonce"].as<String>();
  String sig=d["sig"].as<String>();int64_t ts=d["ts"].as<int64_t>();
  if(d["type"].as<String>()!="cmd" || topic!=String("securehome/cmd/")+dev || n.length()!=16 || sig.length()!=64 || llabs((int64_t)time(nullptr)-ts)>60)return;
  // Les comptes de demonstration utilisent des identifiants ASCII.
  String by=d["by"].as<String>();for(size_t i=0;i<by.length();i++)if((unsigned char)by[i]<32||(unsigned char)by[i]>126)return;
  JsonDocument c;c["action"]=action;c["by"]=by;c["device"]=dev;c["nonce"]=n;c["ts"]=ts;c["type"]="cmd";
  String body;serializeJson(c,body);String expected=signature(body);if(expected.length()!=64)return;
  unsigned char diff=0;for(int i=0;i<64;i++)diff|=sig[i]^expected[i];
  if(diff || !accepterNonce(n,ts)){Serial.println("Commande HMAC rejetee");return;}
  if(dev!="led"&&dev!="door"&&dev!="buzzer")return;
  bool ok=false;
  if(dev=="led"&&(action=="on"||action=="off")){ledAllumee=action=="on";digitalWrite(LED_PIN,ledAllumee?HIGH:LOW);ok=true;}
  if (dev == "buzzer" &&
    (action == "on" || action == "off") &&
    buzzerAutorise) {

  buzzerAllume = (action == "on");
  commanderBuzzer(buzzerAllume);

  if (action == "off") {
    tentativesIncorrectes = 0;
    Serial.println("Compteur reinitialise");
  }

  ok = true;
}
  if(dev=="door"&&(action=="open"||action=="close"))ok=commanderPorte(action=="open");
  JsonDocument a;a["cmd_nonce"]=n;a["device"]=dev;
  if(dev=="door"&&porte.attached())etatPour(a["linked"].to<JsonObject>()["servo"].to<JsonObject>(),"servo");
  a["nonce"]=nonceNeuf();a["ok"]=ok;etatPour(a["state"].to<JsonObject>(),dev);
  a["ts"]=(int64_t)time(nullptr);a["type"]="ack";
  envoyerSigne(String("securehome/ack/")+dev,a);publierEtats();
  Serial.println(ok?"Commande Flask executee":"Commande Flask non prise en charge");
}

// ===== PUBLICATION DES ETATS MQTT =====
void publierEtats() {
  if (!client.connected()) {
    return;
  }
  client.publish("maison/led/etat",
                 ledAllumee ? "ON" : "OFF", true);
  client.publish("maison/buzzer/etat",
                 buzzerAllume ? "ON" : "OFF", true);
  client.publish("maison/porte/etat",
                 porteOuverte ? "OPEN" : "CLOSED", true);
  heartbeatSigne();
}

// ===== COMMANDE DU SERVOMOTEUR =====
bool commanderPorte(bool ouvrir) {
  int angle = ouvrir ? 90 : 0;
  Serial.print("Servo attache : ");
  Serial.println(porte.attached() ? "OUI" : "NON");
  if (!porte.attached()) {
    Serial.println("ERREUR : servo non attache !");
    return false;
  }
  porte.write(angle);
  porteOuverte = ouvrir;
  Serial.print("Angle demande : ");
  Serial.println(angle);
  Serial.print("Angle enregistre : ");
  Serial.println(porte.read());
  publierEtats();
  return true;
}

// ===== OUVERTURE DE LA PORTE =====
void ouvrirPorte() {
  Serial.println("Commande ouverture porte");
  if (commanderPorte(true)) {
    afficherMessageCode("Acces autorise",
                        "Ouverture porte");
  } else {
    afficherMessageCode("Erreur servo",
                        "Verifier moteur");
  }
}

// ===== FERMETURE DE LA PORTE =====
void fermerPorte() {
  Serial.println("Commande fermeture porte");
  if (commanderPorte(false)) {
    afficherMessageCode("Fermeture porte",
                        "Commande envoyee");
  } else {
    afficherMessageCode("Erreur servo",
                        "Verifier moteur");
  }
}

// ===== CODE SECRET INCORRECT =====
void envoyerAlerteIntrusion() {
  JsonDocument doc;

  doc["attempts"] = 3;
  doc["device"] = "keypad";
  doc["nonce"] = nonceNeuf();
  doc["ts"] = (int64_t)time(nullptr);
  doc["type"] = "intrusion";

  if (envoyerSigne("securehome/keypad", doc)) {
    Serial.println("Alerte intrusion publiee via MQTT");
  } else {
    Serial.println("Echec envoi alerte intrusion");
  }
}
void codeFaux() {
  saisieCode = "";

  bool nouvelleIntrusion = false;

  if (tentativesIncorrectes < 3) {
    tentativesIncorrectes++;

    if (tentativesIncorrectes == 3) {
      nouvelleIntrusion = true;
    }
  }

  Serial.print("Tentatives incorrectes : ");
  Serial.println(tentativesIncorrectes);

  if (tentativesIncorrectes >= 3) {
    buzzerAllume = buzzerAutorise;
    commanderBuzzer(buzzerAllume);

    afficherMessageCode("Alerte securite",
                        "3 codes faux");

    publierEtats();

    if (nouvelleIntrusion) {
      envoyerAlerteIntrusion();
    }

  } else {
    String message = "Tentative " +
                     String(tentativesIncorrectes) + "/3";

    afficherMessageCode("Acces refuse",
                        message.c_str());
  }

  if (client.connected()) {
    client.publish("maison/porte/auth", "REFUSED");
  }
}

// ===== INITIALISATION CLAVIER =====
void initialiserClavier() {
  // Lignes en entree avec resistance pull-up
  pinMode(F1, INPUT_PULLUP);
  pinMode(F4, INPUT_PULLUP);
  // Colonnes en haute impedance
  pinMode(C1, INPUT);
  pinMode(C2, INPUT);
  Serial.println("Clavier initialise !");
}

// ===== BALAYAGE DU CLAVIER =====
char lireClavier() {
  char touche = '\0';
  int nombreTouches = 0;
  // ----- BALAYAGE COLONNE C1 -----
  pinMode(C2, INPUT);
  digitalWrite(C1, LOW);
  pinMode(C1, OUTPUT);
  delayMicroseconds(10);
  if (digitalRead(F1) == LOW) {
    touche = '1';
    nombreTouches++;
  }
  if (digitalRead(F4) == LOW) {
    touche = '*';
    nombreTouches++;
  }
  pinMode(C1, INPUT);
  // ----- BALAYAGE COLONNE C2 -----
  digitalWrite(C2, LOW);
  pinMode(C2, OUTPUT);
  delayMicroseconds(10);
  if (digitalRead(F1) == LOW) {
    touche = '2';
    nombreTouches++;
  }
  if (digitalRead(F4) == LOW) {
    touche = '0';
    nombreTouches++;
  }
  pinMode(C2, INPUT);
  // Ignorer les appuis simultanes
  if (nombreTouches > 1) return '\x01';
  if (nombreTouches == 0) return '\0';
  return touche;
}

// ===== TRAITEMENT D'UNE TOUCHE =====
void traiterTouche(char touche) {
  derniereSaisie = millis();
  // La touche * valide le code
  if (touche == '*') {
    Serial.println("Validation du code...");
    bool codeCorrect = (saisieCode == codeSecret);
    saisieCode = "";
    saisieEnCours = false;
    if (codeCorrect) {
      tentativesIncorrectes = 0;
      Serial.println("Code correct : acces autorise");
      if (client.connected()) {
        client.publish("maison/porte/auth",
                       "AUTHORIZED");
      }
      ouvrirPorte();
    } else {
      codeFaux();
    }
    return;
  }
  // Touches autorisees : 1, 2 et 0
  if (touche == '1' ||
      touche == '2' ||
      touche == '0') {
    saisieEnCours = true;
    affichageResultat = false;
    // Limiter la saisie a 16 caracteres
    if (saisieCode.length() < 16) {
      saisieCode += touche;
    } else {
      codeFaux();
      return;
    }
    // Ne pas afficher le code secret
    // dans le moniteur serie
    Serial.print("Nombre de caracteres saisis : ");
    Serial.println(saisieCode.length());
    afficherSaisieCode();
  }
}

// ===== ANTI-REBOND NON BLOQUANT =====
void gererClavier() {
  char toucheBrute = lireClavier();
  // Detecter un changement de touche
  if (toucheBrute != derniereToucheBrute) {
    derniereToucheBrute = toucheBrute;
    dernierChangement = millis();
  }
  // Attendre 50 ms de stabilite
  if (millis() - dernierChangement >= antiRebond) {
    if (toucheBrute != toucheStable) {
      char ancienneTouche = toucheStable;
      toucheStable = toucheBrute;
      // Traiter uniquement un nouvel appui
      if (ancienneTouche == '\0' && toucheStable != '\0' &&
          toucheStable != '\x01') {
        traiterTouche(toucheStable);
      }
    }
  }
}

// ===== GESTION DU TEMPS D'AFFICHAGE =====
void gererAffichageLCD() {
  // Annuler une saisie abandonnee
  // apres 15 secondes
  if (saisieEnCours &&
      millis() - derniereSaisie >= delaiSaisie) {
    saisieCode = "";
    saisieEnCours = false;
    Serial.println("Saisie annulee : delai depasse");
    afficherMessageCode("Saisie annulee",
                        "Reessayer");
  }
  // Revenir aux mesures apres 3 secondes
  if (affichageResultat &&
      millis() - debutResultat >= dureeResultat) {
    affichageResultat = false;
    if (!isnan(derniereTemperature) &&
        !isnan(derniereHumidite)) {
      afficherLCD(derniereTemperature,
                  derniereHumidite);
    } else if (lcd != nullptr) {
      lcd->clear();
      lcd->print("SmartHome IoT");
    }
  }
}

// ===== CONNEXION WIFI =====
void connexionWiFi() {
  Serial.print("Connexion au WiFi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password);
  unsigned long debut = millis();
  while (WiFi.status() != WL_CONNECTED &&
         millis() - debut < 15000) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\nWiFi connecte !");
    Serial.print("Adresse IP ESP32 : ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("\nWiFi non connecte !");
  }
}

// ===== RECEPTION DES COMMANDES MQTT =====
void callback(char* topic, byte* payload,
              unsigned int length) {

  String message = "";

  for (unsigned int i = 0; i < length; i++) {
    message += (char)payload[i];
  }

  message.trim();
  String sujet = String(topic);

  if (sujet.startsWith("securehome/cmd/")) {
    commandeSignee(sujet, message);
  } else {
    Serial.println("Commande non autorisee : rejetee");
  }
}

// ===== CONNEXION MQTT =====
void connexionMQTT() {

    if (!heureOK()) {
    Serial.println("Attente synchronisation NTP...");
    return;
  }
  Serial.println("Connexion a Mosquitto...");

  if (client.connect("ESP32-SmartHome",
                     mqtt_user, mqtt_password)) {

    Serial.println("MQTT connecte !");

    client.subscribe("securehome/cmd/+", 1);

    publierEtats();

    client.publish("maison/esp32/test",
                   "ESP32 operationnel");

  } else {
    Serial.print("Erreur MQTT : ");
    Serial.println(client.state());
  }
}
// ===== SETUP =====
void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  digitalWrite(BUZZER_PIN, LOW);
  // Initialisation DHT11
  dht.begin();
  // Initialisation servomoteur : configuration validee en test
  porte.setPeriodHertz(50);
  porte.attach(SERVO_PIN, 500, 2400);
  Serial.print("Servo attache : ");
  Serial.println(porte.attached() ? "OUI" : "NON");
  // Position initiale : porte fermee
  porte.write(0);
  // Initialisation du clavier
  initialiserClavier();
  // Initialisation LCD
  initialiserLCD();
  // Connexion WiFi
  connexionWiFi();
  // Configuration MQTT
  espClient.setCACert(ca_cert);
  client.setServer(mqtt_server, mqtt_port);
  client.setCallback(callback);
  client.setSocketTimeout(2);
  client.setBufferSize(2048);
  if (WiFi.status() == WL_CONNECTED) {
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    ntpLance = true;
    Serial.println("Synchronisation NTP lancee");
  }
  Serial.println("Systeme SmartHome operationnel");
}

// ===== LOOP =====
void loop() {
  // Lecture permanente du clavier
  gererClavier();
  // Gestion de l'affichage LCD
  gererAffichageLCD();
  // Synchronisation NTP
  if (WiFi.status() == WL_CONNECTED && !ntpLance) {
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    ntpLance = true;
  }
  // ===== GESTION WIFI ET MQTT =====
  if (WiFi.status() == WL_CONNECTED) {
    if (!client.connected()) {
      if (millis() - derniereTentative >= 5000) {
        derniereTentative = millis();
        connexionMQTT();
      }
    } else {
      client.loop();
    }
  } else {
    if (millis() - derniereTentative >= 5000) {
      derniereTentative = millis();
      WiFi.reconnect();
    }
  }
 
  if(millis()-dernierHeartbeat>=10000){dernierHeartbeat=millis();heartbeatSigne();if(!heureOK())Serial.println("Attente heure NTP");}
  // ===== LECTURE DHT11 =====
  if (millis() - derniereMesure >= 2000) {
    derniereMesure = millis();
    float temperature = dht.readTemperature();
    float humidite = dht.readHumidity();
    if (isnan(temperature) || isnan(humidite)) {
      Serial.println("Erreur de lecture DHT11 !");
      if (lcd != nullptr &&
          !saisieEnCours &&
          !affichageResultat) {
        lcd->setCursor(0, 0);
        lcd->print("Erreur DHT11    ");
        lcd->setCursor(0, 1);
        lcd->print("Verifier capteur");
      }
      return;
    }
    // Memoriser les dernieres mesures
    derniereTemperature = temperature;
    derniereHumidite = humidite;
    Serial.println("--------------------");
    Serial.print("Temperature : ");
    Serial.print(temperature);
    Serial.println(" C");
    Serial.print("Humidite : ");
    Serial.print(humidite);
    Serial.println(" %");
    // Afficher les mesures si aucune
    // saisie de code n'est en cours
    afficherLCD(temperature, humidite);
    // Transmission MQTT
    if (client.connected()) {
      char temp[16];
      char hum[16];
      snprintf(temp, sizeof(temp),
               "%.2f", temperature);
      snprintf(hum, sizeof(hum),
               "%.2f", humidite);
      client.publish("maison/temperature", temp);
      client.publish("maison/humidite", hum);
      mesureSignee(temperature,humidite);
      Serial.println("Mesures envoyees via MQTT");
    }
  }
}
