// Copier ce fichier en "secrets.h" et renseigner les valeurs.
// NE JAMAIS committer secrets.h (il est dans .gitignore).
#pragma once

#define WIFI_SSID  "MonReseauWiFi"
#define WIFI_PASS  "MotDePasseWiFi"

#define MQTT_HOST  "192.168.1.10"     // IP du broker Mosquitto
#define MQTT_PORT  8883               // MQTT sur TLS
#define MQTT_USER  "esp32"
#define MQTT_PASS  "mot-de-passe-mqtt-esp32"

// Doit être IDENTIQUE à DEVICE_HMAC_KEY côté plateforme Flask
#define HMAC_KEY   "change-me-device-shared-secret"

// Certificat de l'autorité (ca.crt) qui a signé le certificat du broker
static const char CA_CERT[] PROGMEM = R"EOF(
-----BEGIN CERTIFICATE-----
...collez ici le contenu de mosquitto/certs/ca.crt...
-----END CERTIFICATE-----
)EOF";
