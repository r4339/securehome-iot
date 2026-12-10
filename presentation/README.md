# Présentation de soutenance — Sécurisation des dispositifs IoT dans un réseau domestique intelligent

Présentation web autonome de 26 diapositives (HTML / CSS / JavaScript, **aucune dépendance**,
fonctionne **hors ligne**).

## Lancer la présentation

**Méthode simple :** double-cliquez sur `index.html` (Chrome ou Edge recommandés).

**Méthode recommandée** (plus fiable pour les images et l'export PDF) : dans un terminal PowerShell
ouvert dans le dossier `presentation` :

```powershell
python -m http.server 8765
```

Puis ouvrez <http://localhost:8765> et appuyez sur **F** pour passer en plein écran.

## Commandes pendant la présentation

| Touche | Action |
|---|---|
| `→` `Espace` `Entrée` | étape suivante (les schémas se construisent), puis diapositive suivante |
| `←` | étape ou diapositive précédente |
| `F` | plein écran |
| `M` | menu des sections : aller directement à une diapositive |
| `E` | mode édition (textes, statuts, images) |
| `P` | export PDF |
| `N` | notes orales de la diapositive (jamais visibles dans la diapositive ni dans le PDF) |
| `Début` / `Fin` | première / dernière diapositive |

Une télécommande de présentation (qui envoie `PageSuivante` / `PagePrécédente`) fonctionne aussi.
Les contrôles se masquent seuls après 2,6 s sans mouvement de souris.

**Diapositives à étapes :** 3, 5, 11-13 (HMAC, rejeu), 16, 17, 21 et la démonstration (24) : les schémas
se construisent au fil des appuis sur `→`.

## Organisation (26 diapositives)

| Diapositives | Partie |
|---|---|
| 1 – 7 | Ouverture, contexte, enjeux, solution, maquette (membres 1 et 2) |
| 8 – 10 | Interface web : création, authentification et contrôle d'accès, tableau de bord (membre 3, démonstration en direct) |
| 11 – 14 | Protection des communications : architecture, HMAC-SHA256, anti-rejeu, renforcement — **notes orales ≈ 3 min 30 (touche N)** |
| 15 – 23 | MQTT et sécurisation IoT : Mosquitto, circulation des données, Node-RED, authentification, ACL, HMAC, anti-rejeu, TLS, tests (membre 4) |
| 24 – 26 | Démonstration, bilan, conclusion |

Les extraits de code des diapositives 12, 18, 20 et 22 sont tirés du projet et restent modifiables (touche `E`).
Sur la diapositive 17, déposez la capture du flux Node-RED dans `assets/captures/nodered-flux.png`.

## Personnaliser sans toucher au code

1. Appuyez sur **E** : les zones modifiables sont entourées en orange.
2. Cliquez sur un texte pour le modifier : noms des 4 étudiants, enseignant·e, établissement, année
   (diapositive 1, recopiés automatiquement sur la 13), résultats observés des tests (diapositive 10),
   outils réseau, etc.
3. Cliquez sur un **statut** pour le faire changer :
   - diapositive 10 : À compléter → Conforme → Non conforme ;
   - diapositive 9 : Réalisé → Préparé → À implémenter.
4. Appuyez de nouveau sur **E** pour terminer.

Les modifications sont enregistrées dans le navigateur utilisé. **Faites-les sur l'ordinateur de la
soutenance**, ou reportez-les directement dans `index.html` (chercher `data-edit="etudiant1"`, etc.).
Le menu (`M`) contient un bouton pour tout réinitialiser.

## Ajouter vos photos et captures

**Option A (définitive, recommandée) :** copiez vos fichiers avec ces noms exacts.

| Fichier | Diapositive |
|---|---|
| `assets/photos/maquette.jpg` | 7 — photo de la maquette complète |
| `assets/photos/cablage.jpg` | 7 — détail du câblage |
| `assets/photos/esp32.jpg` | 7 — ESP32 et breadboard |
| `assets/captures/nodered-flux.png` | 17 — flux final Node-RED |

**Option B (rapide) :** glissez-déposez une image sur un emplacement, ou cliquez dessus en mode
édition. L'image reste alors enregistrée dans ce navigateur uniquement.

## Exporter en PDF

1. Appuyez sur **P** (ou cliquez sur l'icône d'imprimante).
2. Choisissez **Destination : Enregistrer au format PDF**.
3. Dans « Plus de paramètres » : marges **Aucune**, cochez **Graphiques d'arrière-plan**.

Chaque diapositive devient une page 16:9, avec toutes les étapes affichées.

## Organisation des fichiers

```
presentation/
├── index.html            les 13 diapositives et la bibliothèque d'icônes
├── css/
│   ├── theme.css         direction artistique : palette, typographies, ombres, courbes
│   ├── deck.css          moteur : scène 16:9, transitions, progression, menu, impression
│   ├── components.css    composants réutilisables : cartes, puces, statuts, emplacements d'images
│   └── slides.css        mise en page de chaque diapositive (#s1 … #s13)
├── js/
│   ├── deck.js           navigation, étapes, plein écran, sections, tactile, lien direct (#5)
│   └── content.js        textes modifiables, statuts, images (glisser-déposer)
└── assets/
    ├── photos/           photos du montage réel
    └── captures/         captures d'écran de l'application
```

## Direction artistique

- **Palette :** bleu nuit `#10243A` (texte), bleu électrique `#3478F6` (commandes), violet `#8B5CF6`
  et mauve clair `#F3EEFD` (repris de l'interface web SecureHome), cyan `#45C6D9` (données, flux),
  vert `#46B881` (sécurité validée), blanc cassé `#F7F9FC` et gris clair `#E8EEF5` (surfaces).
  Le rouge est réservé aux refus et aux menaces.
- **Rythme :** alternance de diapositives à fond **mauve clair** (1, 3, 5, 7, 9, 11, 13) et à fond blanc
  cassé ; les titres utilisent le dégradé bleu → violet du logo de l'application.
- **Code couleur constant :** bleu = commande qui descend, cyan = donnée qui remonte,
  vert = contrôle réussi.
- **Typographie :** Manrope pour les titres, Inter pour le texte, JetBrains Mono pour le code.
  Sans Internet, la présentation utilise automatiquement Segoe UI et Consolas.

## Honnêteté du contenu

- **Faits vérifiés dans le code du projet :**
  - les broches GPIO (firmware) ;
  - le rôle de Node-RED (relais de la remontée de données, signatures re-vérifiées par la plateforme) ;
  - la réponse HTTP 401 ;
  - les 41 tests pytest (exécutés le 08/12/2026).
- **Statut « Préparé » :** MQTT sur TLS et la connexion TLS de Node-RED sont configurés mais
  désactivés en démonstration (`MQTT_ENABLED=false`).
- **À compléter par le groupe :** les résultats observés des tests manuels.
- **À vérifier sur la maquette :** les composants « à confirmer » (PIR, buzzer, clavier, LCD).
- **Maquette du tableau de bord (diapositive 8) :** les valeurs sont illustratives et signalées comme
  telles ; remplacez-les par vos vraies captures.
