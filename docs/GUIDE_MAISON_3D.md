# Guide pas à pas — Maison intelligente 3D

Ce guide accompagne l'intégration de la maison 3D (Three.js) dans la plateforme SecureHome.
Il est écrit pour un débutant en Three.js : chaque étape dit **quoi faire**, **avec quel logiciel**,
**où se trouvent les fichiers** et **comment vérifier** que l'étape fonctionne avant de passer à la suivante.

---

## Étape 0 — Ce qu'on a construit (vue d'ensemble)

```
Navigateur                                   Serveur Flask (inchangé côté sécurité)
┌──────────────────────────────┐             ┌───────────────────────────────────┐
│ house.html  (page du dashboard)            │ /api/devices      état CONFIRMÉ   │
│   ├─ house-page.js  ── fetch ─────────────►│ /api/devices/<k>/command          │
│   │    (API, commandes, démo sécurité)     │   session + RBAC + CSRF + HMAC    │
│   └─ SmartHouse3D.js (module 3D pur)       │ /api/notifications  alertes       │
│        Three.js : scène, maison, capteurs  └──────────────┬────────────────────┘
└──────────────────────────────┘                            │ MQTT/TLS signé HMAC
                                                    ESP32 réel ou ESP32 virtuel
```

Deux idées clés :

1. **Le module 3D ne parle jamais directement à l'ESP32.** Il affiche uniquement ce que le serveur
   a reçu *et confirmé*. Une commande passe toujours par l'API protégée (authentification, rôle,
   CSRF, signature HMAC). C'est ce qui rend la démonstration de sécurité crédible.
2. **Le module 3D est indépendant** (`SmartHouse3D.js`) : il ne fait aucun appel réseau. On peut
   le réutiliser dans une autre page en lui donnant simplement une liste de dispositifs.

Fichiers ajoutés ou modifiés :

| Fichier | Rôle |
|---|---|
| `static/js/house3d/SmartHouse3D.js` | **Nouveau.** Module Three.js : maison, meubles, 9 dispositifs, animations, clics |
| `static/js/house3d/house-page.js` | **Nouveau.** Relie le module à l'API : synchronisation, commandes, démo sécurité |
| `static/css/house3d.css` | **Nouveau.** Styles propres à la page 3D (n'affecte pas le reste) |
| `templates/house.html` | **Nouveau.** Page « Maison 3D » du dashboard |
| `securehome/views.py` | Route `/house` (protégée : connexion obligatoire) |
| `templates/base.html` | Lien « Maison 3D » dans le menu |
| `securehome/db.py`, `devices.py`, `security.py` | Deux dispositifs ajoutés : **LED chambre** (`led2`) et **écran LCD 16×2** (`lcd`) |
| `iot/esp32/.../securehome_esp32.ino` | Firmware : LED chambre (GPIO 26) + LCD I2C |
| `tests/test_security.py` | 6 tests de plus (22 au total) |

---

## Étape 1 — Lancer la plateforme

**Logiciel :** VS Code, ouvrir le dossier `smart-home-secure`, puis un terminal (`Ctrl + ù`).

```powershell
.venv\Scripts\python run.py
```

Ouvrir **http://127.0.0.1:5000** et se connecter (`admin@securehome.local` / `Admin@2026!`).

**Vérification :** dans le menu de gauche, un lien **« Maison 3D »** apparaît sous « Dispositifs IoT ».

> Si votre base existait déjà, les deux nouveaux dispositifs (LED chambre, LCD) sont ajoutés
> automatiquement au démarrage : rien à supprimer.

---

## Étape 2 — Ouvrir la maison 3D

Cliquer sur **Maison 3D**.

**Vérification :**
- la maison apparaît en quelques secondes (entrée, salon, cuisine, chambre, fenêtres, meubles) ;
- le badge **« DONNÉES SIMULÉES »** est affiché en haut à droite tant qu'aucun ESP32 réel n'est branché ;
- chaque dispositif porte une étiquette avec une pastille **verte** (connecté et confirmé).

Si la page reste sur « Chargement… » : vérifier la connexion Internet (Three.js est chargé depuis
le CDN jsDelivr) et ouvrir la console du navigateur (`F12`) pour lire l'erreur.

---

## Étape 3 — Naviguer dans la maison

| Action | Souris |
|---|---|
| Tourner autour | clic gauche + glisser |
| Zoomer | molette |
| Se déplacer | clic droit + glisser |
| Détails d'un dispositif | clic sur l'objet ou sur son étiquette |

Barre d'outils en haut à gauche :

- **Toit** : pose / retire le toit (animation).
- **Coupe** : abaisse les murs pour voir l'intérieur (vue en coupe).
- **Étiquettes** : affiche / masque les étiquettes.
- **Liaisons** : câbles animés entre l'ESP32 et chaque dispositif (cyan = liaison OK, rouge = perdue).
- **Vue** : revient au point de vue initial.

**Vérification :** chaque bouton change la scène immédiatement.

---

## Étape 4 — Tester chaque interaction demandée

Utiliser le panneau **Commandes** à droite (ou les boutons dans la fenêtre d'un dispositif).

| # | Test | Résultat attendu dans la 3D |
|---|---|---|
| 1 | LED salon → **ON** | le plafonnier du salon s'allume, la pièce est éclairée, étiquette « ON » |
| 2 | LED chambre → **ON** / **OFF** | même chose dans la chambre |
| 3 | Porte → **Ouvrir** | le palonnier du servo tourne à 90°, puis la porte pivote ; voyant vert → orange |
| 4 | Attendre un mouvement PIR | le cône de détection devient rouge et pulse, des ondes apparaissent au sol |
| 5 | Lire le DHT11 | température et humidité sur son étiquette, mises à jour toutes les 5 s |
| 6 | Alarme → **Activer** | le buzzer clignote en rouge, ondes sonores, lueur rouge dans l'entrée |
| 7 | Regarder l'écran LCD | 1re ligne `T:23.4C H:55%`, 2e ligne état de la porte ou `!! ALARME !!` |

Point important à expliquer au jury : **l'animation ne démarre qu'après la confirmation du
dispositif** (ACK signé). Pendant l'attente, la pastille devient orange (« commande en attente »).
Si le dispositif ne répond pas, la 3D ne change pas : on n'affiche jamais un état non confirmé.

Synchronisation avec le dashboard : ouvrir **Dispositifs IoT** dans un autre onglet, allumer la LED
là-bas ; la maison 3D se met à jour en moins de 2 secondes.

---

## Étape 5 — Démonstration sécurité (pour le jury)

Panneau **Démonstration sécurité** :

1. **Commande sans authentification** : le navigateur envoie `POST /api/devices/door/command`
   **sans cookie de session**, comme le ferait un attaquant présent sur le réseau.
   → Résultat : `HTTP 401 — Authentification requise`, la porte 3D ne bouge pas, et la tentative
   apparaît dans **Alertes récentes** et dans le **Journal**.
2. **Commande hors de mes droits** (connecté en `user@securehome.local`) : ouverture de porte → `HTTP 403`, refus RBAC journalisé.
3. **Message ESP32 falsifié** (admin, simulation) : un faux ACK « porte ouverte » avec une
   signature HMAC invalide est injecté → rejeté, la 3D ne change pas.
4. Bonus — **perte de liaison** : Centre de sécurité › Laboratoire › couper « Porte ».
   Après 30 s, l'étiquette passe au rouge (« hors ligne »), le câble devient rouge et les
   commandes sont refusées.

La même démonstration en ligne de commande (PowerShell) :

```powershell
curl.exe -i -X POST http://127.0.0.1:5000/api/devices/door/command -H "Content-Type: application/json" -d "{\"action\":\"open\"}"
```

→ `HTTP/1.1 401 UNAUTHORIZED`.

---

## Étape 6 — Comprendre le code Three.js (pour débutant)

Ouvrir `static/js/house3d/SmartHouse3D.js`. Les notions utilisées :

| Notion Three.js | Où dans le code | Rôle |
|---|---|---|
| `Scene` | `_initRenderer()` | le « monde » qui contient tous les objets |
| `PerspectiveCamera` | `_initRenderer()` | l'œil de l'observateur |
| `WebGLRenderer` | `_initRenderer()` | dessine la scène dans un `<canvas>` |
| `OrbitControls` | `_initRenderer()` | rotation / zoom à la souris |
| `Mesh` = `Geometry` + `Material` | fonction `box()` | un objet visible (mur, meuble, capteur) |
| `HemisphereLight`, `DirectionalLight` | `_buildEnvironment()` | lumière du ciel et du soleil (avec ombres) |
| `PointLight` | `_ledLight()`, `_buzzer()` | lumière d'une LED ou du gyrophare d'alarme |
| `Group` | partout | regroupe des objets (ex. la porte et son pivot) |
| `CanvasTexture` | `_lcd()` | dessine le texte du LCD sur une image appliquée à l'écran 3D |
| `Raycaster` | `_bindPicking()` | détecte l'objet cliqué |
| `CSS2DRenderer` | `_register()` | étiquettes HTML qui suivent les objets 3D |
| boucle `setAnimationLoop` | `_frame()` | ~60 images/s : animations (porte, servo, PIR, buzzer) |

Chaque dispositif est créé par une fonction (`_door`, `_pir`, `_lcd`…) qui appelle `_register(key, objet, { apply, tick })` :

- `apply(données)` est appelée à chaque synchronisation avec l'API : elle fixe l'**état cible**
  (ex. angle d'ouverture de la porte) ;
- `tick(temps)` est appelée à chaque image : elle **anime** doucement vers cet état.

### Exemple : ajouter un nouveau capteur

1. Dans `securehome/db.py`, ajouter une ligne dans `DEVICES` (clé, nom, type, modèle, pièce, broche, état initial).
2. Dans `SmartHouse3D.js`, créer une fonction, par exemple :

```js
_smoke() {
  const g = new THREE.Group(); g.position.set(-3, H - 0.05, -2);     // plafond de la cuisine
  const body = new THREE.Mesh(new THREE.CylinderGeometry(0.1, 0.1, 0.05, 24), M.white);
  g.add(body);
  this._register("smoke", g, {
    anchorY: 0.25,
    apply: (d) => { body.material = d.online && d.state.alarm ? M.black : M.white; },
    tick: () => {},
  });
}
```

3. L'appeler dans `_buildDevices()` : `this._smoke();`
4. Recharger la page : l'objet apparaît, il est cliquable et synchronisé.

---

## Étape 7 — Réutiliser un modèle SketchUp (optionnel)

Si vous avez modélisé la maison dans SketchUp :

1. **SketchUp** : exporter au format **glTF binaire (`.glb`)** (extension gratuite
   « glTF Exporter » depuis l'Extension Warehouse, ou SketchUp Pro › Fichier › Exporter › Modèle 3D).
   Unité : mètres. Nommer les composants des capteurs (`PIR`, `DHT11`, `LCD`…).
2. Copier le fichier dans `static/models/maison.glb`.
3. Dans `SmartHouse3D.js`, importer le chargeur :

```js
import { GLTFLoader } from "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/loaders/GLTFLoader.js/+esm";
```

4. Dans le constructeur, remplacer `this._buildHouse(); this._buildFurniture();` par :

```js
new GLTFLoader().load("/static/models/maison.glb", (gltf) => {
  gltf.scene.traverse((o) => { if (o.isMesh) { o.castShadow = o.receiveShadow = true; } });
  this.scene.add(gltf.scene);
});
this.structure = new THREE.Group(); this.scene.add(this.structure);   // requis par la porte et la vue en coupe
this.roof = new THREE.Group(); this.roomLabels = [];                  // requis par les boutons Toit
```

5. Ajuster les positions des dispositifs (`g.position.set(...)`) pour qu'ils tombent à leur place dans votre modèle.

---

## Étape 8 — Passage au matériel réel

Le firmware `iot/esp32/securehome_esp32/securehome_esp32.ino` gère maintenant :

| Composant | Branchement |
|---|---|
| LED salon | GPIO 2 (+ résistance 220 Ω) |
| LED chambre | GPIO 26 (+ résistance 220 Ω) |
| DHT11 | GPIO 4 |
| PIR HC-SR501 | GPIO 27 |
| Buzzer | GPIO 25 |
| Servo SG90 | GPIO 18 (alimentation 5 V séparée conseillée) |
| LCD 16×2 I2C | SDA 21, SCL 22, adresse 0x27 (parfois 0x3F) |

Bibliothèque supplémentaire à installer dans l'IDE Arduino : **LiquidCrystal_I2C**.

Avec le matériel réel (`SIMULATION_MODE=false`, `MQTT_ENABLED=true`, voir le README), le badge
passe à **« ESP32 RÉEL »** et la maison 3D reflète les vrais capteurs, sans modifier une ligne du module 3D.
