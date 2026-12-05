/* ==========================================================================
   SmartHouse3D — module 3D indépendant de la maison intelligente (Three.js)
   --------------------------------------------------------------------------
   Utilisation :
       const house = new SmartHouse3D(conteneurHTML, { onSelect: (key, pos) => … });
       house.update(listeDesDispositifs, transport);   // données de /api/devices
       house.setRoofVisible(true|false); house.setCutaway(true|false);
       house.setLabelsVisible(true|false); house.resetView(); house.focus("door");

   Le module NE FAIT AUCUN appel réseau et ne connaît pas la sécurité :
   il se contente d'afficher l'état qu'on lui donne. C'est la page hôte
   (house-page.js) qui interroge l'API protégée et envoie les commandes.

   Règle respectée : un dispositif hors ligne est affiché grisé, sans état
   (l'état n'est jamais "inventé" côté 3D).

   Repère : 1 unité = 1 mètre. Axe X = largeur, Z = profondeur (avant = +Z), Y = hauteur.
   ========================================================================== */
import * as THREE from "https://cdn.jsdelivr.net/npm/three@0.170.0/+esm";
import { OrbitControls } from "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/controls/OrbitControls.js/+esm";
import { CSS2DRenderer, CSS2DObject } from "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/renderers/CSS2DRenderer.js/+esm";

const H = 2.8;        // hauteur sous plafond
const T = 0.15;       // épaisseur des murs
const CUT = 0.55;     // facteur de hauteur des murs en vue en coupe

// ---------------------------------------------------------------- Matériaux
const mat = (color, opts = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.85, metalness: 0, ...opts });
const M = {
  wallExt: mat(0xe8e4dd), wallInt: mat(0xf2f0eb), plinth: mat(0x5d6470),
  frame: mat(0x2b2f36, { roughness: 0.5, metalness: 0.4 }),
  glass: new THREE.MeshStandardMaterial({ color: 0x9fd3ff, transparent: true, opacity: 0.22, roughness: 0.05, metalness: 0.1 }),
  wood: mat(0x9a7556), woodDark: mat(0x5b4636), oak: mat(0xc8a27a),
  floorSalon: mat(0xb08d6a), floorHall: mat(0xbdb6aa), floorKitchen: mat(0xd8d4cc), floorBed: mat(0xa89279),
  fabric: mat(0x4b5a78), fabric2: mat(0x7d8fb3), white: mat(0xf5f5f2), black: mat(0x16181d, { roughness: 0.4 }),
  counter: mat(0xe9e7e2, { roughness: 0.35 }), cabinet: mat(0x3d4b5c), steel: mat(0xb9c0c8, { roughness: 0.3, metalness: 0.8 }),
  rug: mat(0x2f3b57), plant: mat(0x3b7d5a, { flatShading: true }), pot: mat(0xd9cfc1),
  ground: mat(0x223028), path: mat(0x8e9096), tree: mat(0x2f6b4f, { flatShading: true }), trunk: mat(0x5a4332),
  roof: mat(0x3a3f47, { transparent: true }),
};

/** Ajoute une boîte (coordonnées du centre + dimensions). */
function box(parent, x, y, z, sx, sy, sz, material, shadow = true) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz), material);
  m.position.set(x, y, z);
  m.castShadow = shadow; m.receiveShadow = true;
  parent.add(m);
  return m;
}

/** Texture radiale pour les halos lumineux (LED, buzzer). */
function haloTexture(rgb) {
  const c = document.createElement("canvas"); c.width = c.height = 128;
  const g = c.getContext("2d"), grd = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grd.addColorStop(0, `rgba(${rgb},1)`); grd.addColorStop(0.35, `rgba(${rgb},.35)`); grd.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = grd; g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export class SmartHouse3D {
  constructor(container, { onSelect } = {}) {
    this.container = container;
    this.onSelect = onSelect || (() => {});
    this.devices = {};          // key → objet 3D {root, apply(data), tick(t, dt), anchor}
    this.data = {};             // key → dernières données reçues de l'API
    this.wires = [];
    this.selected = null;
    this.cutaway = false;
    this.roofVisible = false;
    this.clock = new THREE.Clock();

    this._initRenderer();
    this._buildEnvironment();
    this._buildHouse();
    this._buildFurniture();
    this._buildDevices();
    this._buildWires();
    this._bindPicking();

    this._ro = new ResizeObserver(() => this._resize());
    this._ro.observe(container);
    this._resize();
    this.renderer.setAnimationLoop(() => this._frame());
  }

  // ======================================================== Moteur de rendu
  _initRenderer() {
    const r = this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    r.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFSoftShadowMap;
    r.toneMapping = THREE.ACESFilmicToneMapping;
    r.toneMappingExposure = 1.05;
    r.outputColorSpace = THREE.SRGBColorSpace;
    this.container.appendChild(r.domElement);

    // Calque HTML pour les étiquettes flottantes
    this.labels = new CSS2DRenderer();
    this.labels.domElement.className = "h3d-label-layer";
    this.container.appendChild(this.labels.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0a1026);
    this.scene.fog = new THREE.Fog(0x0a1026, 30, 60);

    this.camera = new THREE.PerspectiveCamera(42, 1, 0.1, 200);
    this.controls = new OrbitControls(this.camera, this.labels.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.minDistance = 4;
    this.controls.maxDistance = 32;
    this.controls.maxPolarAngle = Math.PI * 0.47;   // on ne passe pas sous le sol
    this.resetView();
  }

  _resize() {
    const w = this.container.clientWidth, h = this.container.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  // ======================================================== Environnement
  _buildEnvironment() {
    const s = this.scene;
    s.add(new THREE.HemisphereLight(0xc9dbff, 0x2a2733, 1.1));
    const sun = new THREE.DirectionalLight(0xfff0dc, 2.4);
    sun.position.set(9, 14, 8);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -12, right: 12, top: 12, bottom: -12, near: 1, far: 40 });
    sun.shadow.bias = -0.0005;
    sun.shadow.normalBias = 0.02;
    s.add(sun);

    // Sol, terrasse et allée
    const ground = new THREE.Mesh(new THREE.CircleGeometry(30, 64), M.ground);
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.08; ground.receiveShadow = true;
    s.add(ground);
    box(s, 0, -0.04, 0, 12.8, 0.08, 8.8, M.plinth, false);
    box(s, -4.2, -0.06, 8.2, 1.6, 0.04, 8.4, M.path, false);        // allée jusqu'à la porte

    // Quelques arbres stylisés
    for (const [x, z, k] of [[-9, 3, 1], [8.5, 5, 0.8], [9, -4, 1.1], [-8, -5, 0.9], [2, -8, 0.85]]) {
      box(s, x, 0.6 * k, z, 0.18, 1.2 * k, 0.18, M.trunk);
      const c = new THREE.Mesh(new THREE.IcosahedronGeometry(0.9 * k, 0), M.tree);
      c.position.set(x, 1.7 * k, z); c.castShadow = true; s.add(c);
    }
  }

  // ======================================================== Murs, sols, toit
  /** Mur parallèle à X (z constant), avec ouvertures {a, b, bottom, top, glass}. */
  _wallX(z, x1, x2, openings, material, parent) {
    let cur = x1;
    for (const o of openings.sort((p, q) => p.a - q.a)) {
      if (o.a > cur) box(parent, (cur + o.a) / 2, H / 2, z, o.a - cur, H, T, material);
      if (o.bottom > 0) box(parent, (o.a + o.b) / 2, o.bottom / 2, z, o.b - o.a, o.bottom, T, material);
      if (o.top < H) box(parent, (o.a + o.b) / 2, (o.top + H) / 2, z, o.b - o.a, H - o.top, T, material);
      if (o.glass) this._window(parent, (o.a + o.b) / 2, (o.bottom + o.top) / 2, z, o.b - o.a, o.top - o.bottom, false);
      cur = o.b;
    }
    if (x2 > cur) box(parent, (cur + x2) / 2, H / 2, z, x2 - cur, H, T, material);
  }

  /** Mur parallèle à Z (x constant). */
  _wallZ(x, z1, z2, openings, material, parent) {
    let cur = z1;
    for (const o of openings.sort((p, q) => p.a - q.a)) {
      if (o.a > cur) box(parent, x, H / 2, (cur + o.a) / 2, T, H, o.a - cur, material);
      if (o.bottom > 0) box(parent, x, o.bottom / 2, (o.a + o.b) / 2, T, o.bottom, o.b - o.a, material);
      if (o.top < H) box(parent, x, (o.top + H) / 2, (o.a + o.b) / 2, T, H - o.top, o.b - o.a, material);
      if (o.glass) this._window(parent, x, (o.bottom + o.top) / 2, (o.a + o.b) / 2, o.b - o.a, o.top - o.bottom, true);
      cur = o.b;
    }
    if (z2 > cur) box(parent, x, H / 2, (cur + z2) / 2, T, H, z2 - cur, material);
  }

  /** Fenêtre : vitre + cadre fin. */
  _window(parent, x, y, z, w, h, alongZ) {
    const g = new THREE.Group(); g.position.set(x, y, z);
    if (alongZ) g.rotation.y = Math.PI / 2;
    const pane = box(g, 0, 0, 0, w, h, 0.02, M.glass, false);
    pane.castShadow = false;
    box(g, 0, h / 2, 0, w, 0.05, 0.08, M.frame); box(g, 0, -h / 2, 0, w, 0.05, 0.1, M.frame);
    box(g, -w / 2, 0, 0, 0.05, h, 0.08, M.frame); box(g, w / 2, 0, 0, 0.05, h, 0.08, M.frame);
    box(g, 0, 0, 0, 0.03, h, 0.05, M.frame);
    parent.add(g);
  }

  _buildHouse() {
    const s = this.structure = new THREE.Group();     // murs (réduits en vue en coupe)
    this.scene.add(s);
    const win = (a, b, bottom = 0.9, top = 2.2) => ({ a, b, bottom, top, glass: true });
    const door = (a, b, top = 2.1) => ({ a, b, bottom: 0, top, glass: false });
    const E = 6 + T / 2;

    // Murs extérieurs
    this._wallX(4, -E, E, [door(-4.7, -3.7, 2.15), win(0, 2), win(3.4, 5.2)], M.wallExt, s);   // façade
    this._wallX(-4, -E, E, [win(-4, -2.4, 1.2, 2.1)], M.wallExt, s);                           // arrière
    this._wallZ(-6, -4, 4, [win(2.4, 3.4, 1.0, 2.0)], M.wallExt, s);                           // gauche
    this._wallZ(6, -4, 4, [win(1, 3), win(-3.2, -1.2)], M.wallExt, s);                         // droite

    // Cloisons intérieures
    this._wallZ(-2.5, 0, 4, [door(1.6, 2.6)], M.wallInt, s);                     // entrée | salon
    this._wallX(0, -6, 6, [door(-4.5, -3.5), door(1.5, 2.5)], M.wallInt, s);      // avant | arrière
    this._wallZ(1, -4, 0, [], M.wallInt, s);                                      // cuisine | chambre

    // Sols (une matière par pièce)
    const floor = (x1, x2, z1, z2, m) => box(this.scene, (x1 + x2) / 2, 0.01, (z1 + z2) / 2, x2 - x1, 0.02, z2 - z1, m, false);
    floor(-6, -2.5, 0, 4, M.floorHall); floor(-2.5, 6, 0, 4, M.floorSalon);
    floor(-6, 1, -4, 0, M.floorKitchen); floor(1, 6, -4, 0, M.floorBed);

    // Noms des pièces (étiquettes au sol)
    for (const [name, x, z] of [["Entrée", -4.3, 1.9], ["Salon", -0.4, 2.7], ["Cuisine", -4.3, -1.9], ["Chambre", 2.5, -1.4]]) {
      const el = document.createElement("div"); el.className = "h3d-room"; el.textContent = name;
      const o = new CSS2DObject(el); o.position.set(x, 0.05, z); this.scene.add(o);
      (this.roomLabels ||= []).push(o);
    }

    // Toit plat moderne (amovible)
    const roof = this.roof = new THREE.Group();
    box(roof, 0, 0, 0, 12.9, 0.22, 8.9, M.roof);
    box(roof, 0, 0.2, 4.4, 12.9, 0.2, 0.1, M.roof); box(roof, 0, 0.2, -4.4, 12.9, 0.2, 0.1, M.roof);
    box(roof, 6.4, 0.2, 0, 0.1, 0.2, 8.9, M.roof); box(roof, -6.4, 0.2, 0, 0.1, 0.2, 8.9, M.roof);
    roof.position.y = H + 4;
    roof.visible = false;
    this.scene.add(roof);
  }

  // ======================================================== Mobilier
  _buildFurniture() {
    const f = new THREE.Group(); this.scene.add(f);
    // --- Salon
    box(f, 1.9, 0.02, 2.2, 3.2, 0.01, 2.0, M.rug, false);
    box(f, 2.0, 0.22, 3.35, 2.6, 0.44, 0.9, M.fabric);                 // assise canapé
    box(f, 2.0, 0.62, 3.75, 2.6, 0.5, 0.18, M.fabric);                 // dossier
    box(f, 0.62, 0.45, 3.35, 0.16, 0.5, 0.9, M.fabric); box(f, 3.38, 0.45, 3.35, 0.16, 0.5, 0.9, M.fabric);
    box(f, 1.4, 0.5, 3.25, 0.5, 0.14, 0.45, M.fabric2); box(f, 2.6, 0.5, 3.25, 0.5, 0.14, 0.45, M.fabric2);
    box(f, 2.0, 0.2, 2.1, 1.1, 0.06, 0.6, M.oak); box(f, 2.0, 0.09, 2.1, 0.9, 0.18, 0.45, M.woodDark);
    box(f, 4.2, 0.22, 0.32, 1.9, 0.44, 0.42, M.woodDark);              // meuble TV
    box(f, 4.2, 1.35, 0.11, 1.5, 0.85, 0.05, M.black);                  // TV murale
    this._plant(f, 5.5, 3.5, 1.0); this._plant(f, -2.05, 0.45, 0.8);
    // --- Entrée
    box(f, -4.2, 0.015, 3.45, 1.0, 0.01, 0.6, M.rug, false);            // paillasson
    box(f, -3.0, 0.23, 0.35, 0.9, 0.46, 0.38, M.oak);                   // banc
    box(f, -5.75, 0.95, 3.6, 0.05, 1.9, 0.05, M.woodDark);              // porte-manteau
    // --- Cuisine
    box(f, -3.45, 0.45, -3.62, 4.9, 0.9, 0.62, M.cabinet);              // meubles bas
    box(f, -3.45, 0.92, -3.62, 4.95, 0.05, 0.66, M.counter);            // plan de travail
    box(f, -5.05, 1.95, -3.75, 1.7, 0.7, 0.36, M.cabinet); box(f, -1.6, 1.95, -3.75, 1.2, 0.7, 0.36, M.cabinet);
    box(f, -3.2, 0.95, -3.6, 0.6, 0.02, 0.4, M.steel);                  // évier
    box(f, -5.55, 0.95, -0.85, 0.7, 1.9, 0.7, M.steel);                 // réfrigérateur
    box(f, -2.3, 0.45, -1.9, 1.8, 0.9, 0.8, M.cabinet); box(f, -2.3, 0.92, -1.9, 1.9, 0.05, 0.9, M.counter);
    for (const x of [-2.8, -1.8]) { box(f, x, 0.33, -1.25, 0.32, 0.05, 0.32, M.oak); box(f, x, 0.16, -1.25, 0.05, 0.32, 0.05, M.steel); }
    // --- Chambre
    box(f, 3.95, 0.22, -2.85, 1.7, 0.36, 2.1, M.oak);                   // lit
    box(f, 3.95, 0.46, -2.8, 1.62, 0.14, 2.0, M.white);                 // matelas
    box(f, 3.95, 0.55, -2.4, 1.64, 0.06, 1.2, M.fabric);                // couette
    box(f, 3.95, 0.75, -3.88, 1.8, 1.1, 0.08, M.woodDark);              // tête de lit
    box(f, 3.5, 0.6, -3.55, 0.6, 0.12, 0.35, M.white); box(f, 4.4, 0.6, -3.55, 0.6, 0.12, 0.35, M.white);
    box(f, 2.75, 0.25, -3.6, 0.45, 0.5, 0.4, M.oak); box(f, 5.15, 0.25, -3.6, 0.45, 0.5, 0.4, M.oak);
    box(f, 1.42, 1.0, -1.6, 0.6, 2.0, 1.6, M.wood);                     // armoire
  }

  _plant(parent, x, z, k) {
    box(parent, x, 0.2 * k, z, 0.35 * k, 0.4 * k, 0.35 * k, M.pot);
    const p = new THREE.Mesh(new THREE.IcosahedronGeometry(0.35 * k, 0), M.plant);
    p.position.set(x, 0.75 * k, z); p.castShadow = true; parent.add(p);
  }

  // ======================================================== Dispositifs IoT
  /** Enregistre un dispositif cliquable. */
  _register(key, root, { apply, tick, anchorY = 0.3 }) {
    root.traverse((o) => { o.userData.deviceKey = key; });
    if (!root.parent) this.devGroup.add(root);      // la porte reste dans le groupe des murs
    // Étiquette flottante (nom + pastille d'état)
    const el = document.createElement("button");
    el.className = "h3d-label"; el.type = "button";
    el.innerHTML = `<span class="dot"></span><span class="name"></span><span class="val"></span>`;
    // pointerdown arrêté ici : sinon OrbitControls « capture » le pointeur et le clic n'arrive jamais à l'étiquette
    el.addEventListener("pointerdown", (e) => e.stopPropagation());
    el.addEventListener("click", (e) => { e.stopPropagation(); this._select(key, e.clientX, e.clientY); });
    const label = new CSS2DObject(el);
    label.position.set(0, anchorY, 0);
    root.add(label);
    this.devices[key] = { root, apply, tick, label: el, labelObj: label };
  }

  _buildDevices() {
    this.devGroup = new THREE.Group();
    this.scene.add(this.devGroup);
    this._ledLight("led", 1.9, 2.1);          // plafond salon
    this._ledLight("led2", 3.95, -2.2);       // plafond chambre
    this._door();
    this._servo();
    this._pir();
    this._keypad();
    this._human();
    this._dht();
    this._buzzer();
    this._lcd();
    this._esp32();
  }

  /** LED de plafond : plafonnier + ampoule émissive + lumière ponctuelle + halo. */
  _ledLight(key, x, z) {
    const g = new THREE.Group(); g.position.set(x, H - 0.02, z);
    const base = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.24, 0.04, 32), M.white);
    const bulbMat = new THREE.MeshStandardMaterial({ color: 0xfff6e0, emissive: 0x000000, roughness: 0.3 });
    const bulb = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.2, 0.05, 32), bulbMat);
    bulb.position.y = -0.04;
    const light = new THREE.PointLight(0xffd59a, 0, 9, 1.6);
    light.position.y = -0.3;
    const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: haloTexture("255,210,140"), transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    halo.scale.set(1.6, 1.6, 1); halo.position.y = -0.08; halo.visible = false;
    g.add(base, bulb, light, halo);
    let target = 0;
    this._register(key, g, {
      anchorY: -0.35,
      apply: (d) => {
        const on = d.online && d.state.power === "on";
        target = on ? 1 : 0;
        bulbMat.color.set(d.online ? 0xfff6e0 : 0x5a5f69);
      },
      tick: () => {
        light.intensity += (target * 14 - light.intensity) * 0.15;
        bulbMat.emissive.setRGB(1, 0.82, 0.55).multiplyScalar(light.intensity / 14 * 2.2);
        halo.visible = light.intensity > 0.5;
        halo.material.opacity = light.intensity / 14;
      },
    });
  }

  /** Porte d'entrée : pivote sur ses gonds (animation pilotée par l'état confirmé). */
  _door() {
    const pivot = new THREE.Group();
    pivot.position.set(-4.68, 0, 4);
    const panelMat = M.woodDark.clone();
    const panel = box(pivot, 0.48, 1.05, 0, 0.94, 2.1, 0.05, panelMat);
    box(pivot, 0.48, 1.55, 0.03, 0.12, 0.7, 0.01, M.glass, false);
    const handle = box(pivot, 0.85, 1.0, -0.06, 0.03, 0.03, 0.12, M.steel);
    const lock = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.12, 0.03),
      new THREE.MeshStandardMaterial({ color: 0x111, emissive: 0x22c58b, emissiveIntensity: 1.2 }));
    lock.position.set(0.85, 1.2, -0.04); pivot.add(lock);
    this.structure.add(pivot);         // suit la vue en coupe
    let target = 0;
    this._register("door", pivot, {
      anchorY: 1.05,
      apply: (d) => {
        target = d.online && d.state.door === "open" ? Math.PI / 2 * 0.92 : 0;
        panelMat.color.set(d.online ? 0x5b4636 : 0x3b3f47);
        lock.material.emissive.set(!d.online ? 0x333333 : d.state.door === "open" ? 0xf5b841 : 0x22c58b);
      },
      tick: () => { pivot.rotation.y += (target - pivot.rotation.y) * 0.06; },
    });
    this.devices.door.label.dataset.offset = "top";
    void panel; void handle;
  }

  /** Servo SG90 au-dessus de la porte, avec palonnier animé (angle confirmé). */
  _servo() {
    const g = new THREE.Group(); g.position.set(-4.5, 2.28, 3.86);
    const bodyMat = new THREE.MeshStandardMaterial({ color: 0x1f5fbf, roughness: 0.5 });
    box(g, 0, 0, 0, 0.23, 0.12, 0.06, bodyMat);
    const horn = new THREE.Group(); horn.position.set(0.06, 0, -0.04);
    box(horn, 0.07, 0, 0, 0.16, 0.025, 0.01, M.white);
    g.add(horn);
    let target = 0;
    this._register("servo", g, {
      anchorY: 0.42,
      apply: (d) => {
        bodyMat.color.set(d.online ? 0x1f5fbf : 0x3b3f47);
        target = d.online ? THREE.MathUtils.degToRad(d.state.angle || 0) : 0;
      },
      tick: () => { horn.rotation.z += (target - horn.rotation.z) * 0.08; },
    });
  }

  /** Clavier à code 4×4 sur la façade, à droite de la porte, avec voyant d'état. */
  _keypad() {
    const g = new THREE.Group(); g.position.set(-3.5, 1.3, 4.1);
    const panelMat = new THREE.MeshStandardMaterial({ color: 0x1b1f27, roughness: 0.4, metalness: 0.3 });
    box(g, 0, 0, 0, 0.14, 0.2, 0.025, panelMat);
    const keyMat = new THREE.MeshStandardMaterial({ color: 0xc9ced8, roughness: 0.5 });
    for (let r = 0; r < 4; r++) for (let c = 0; c < 3; c++) box(g, -0.04 + c * 0.04, 0.045 - r * 0.035, 0.015, 0.03, 0.025, 0.01, keyMat, false);
    const ledMat = new THREE.MeshStandardMaterial({ color: 0x111111, emissive: 0x000000 });
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.011, 10, 10), ledMat); led.position.set(0, 0.085, 0.016); g.add(led);
    const glow = new THREE.PointLight(0x22c58b, 0, 1.2, 2); glow.position.set(0, 0.08, 0.15); g.add(glow);
    let st = {}, online = false;
    this._register("keypad", g, {
      anchorY: 0.2,
      apply: (d) => { st = d.state || {}; online = d.online; panelMat.color.set(online ? 0x1b1f27 : 0x3b3f47); },
      tick: (t) => {
        let c = 0x000000, k = 0;
        if (!online) { c = 0x000000; }
        else if (st.locked_until || st.last === "alarme") { c = Math.sin(t * 10) > 0 ? 0xf0506e : 0x3a0a14; k = 1.5; }
        else if (st.entry_deadline) { c = Math.sin(t * 6) > 0 ? 0xf5b841 : 0x2a1d05; k = 1.2; }   // code attendu
        else if (st.last === "ok") { c = 0x22c58b; k = 1.5; }
        else if (st.last === "erreur") { c = 0xf0506e; k = 1.2; }
        else { c = 0x1f6fff; k = 0.6; }                                                          // prêt
        ledMat.emissive.set(c); glow.color.set(c); glow.intensity = k;
      },
    });
  }

  /** Capteur PIR au plafond de l'entrée + cône de détection animé. */
  _pir() {
    // HC-SR501 monté à l'EXTÉRIEUR, au-dessus de la porte, orienté vers l'allée :
    // il couvre la zone où une personne s'approche de l'entrée.
    const g = new THREE.Group(); g.position.set(-4.2, 2.42, 4.13);
    box(g, 0, 0, 0, 0.16, 0.16, 0.06, M.white);
    const domeMat = new THREE.MeshStandardMaterial({ color: 0xf5f5f2, roughness: 0.2, transparent: true, opacity: 0.95 });
    const dome = new THREE.Mesh(new THREE.SphereGeometry(0.07, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), domeMat);
    dome.rotation.x = Math.PI / 2 - 0.5; dome.position.z = 0.03; g.add(dome);
    const ledMat = new THREE.MeshStandardMaterial({ color: 0x220000, emissive: 0x000000 });
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.012, 8, 8), ledMat); led.position.set(0.06, -0.06, 0.035); g.add(led);

    // Zone de détection au sol (demi-disque devant la porte), en coordonnées monde
    const zoneMat = new THREE.MeshBasicMaterial({ color: 0x22d3ee, transparent: true, opacity: 0.1, depthWrite: false, side: THREE.DoubleSide });
    const zone = new THREE.Mesh(new THREE.CircleGeometry(1, 48, 0, Math.PI), zoneMat);
    zone.rotation.x = Math.PI / 2;          // à plat, ouvert vers +Z (vers l'allée)
    zone.position.set(-4.2, 0.012, 4.08);
    zone.raycast = () => {};
    const edgeMat = new THREE.MeshBasicMaterial({ color: 0x22d3ee, transparent: true, opacity: 0.5, depthWrite: false, side: THREE.DoubleSide });
    const edge = new THREE.Mesh(new THREE.RingGeometry(0.97, 1, 64, 1, 0, Math.PI), edgeMat);
    edge.rotation.x = Math.PI / 2; edge.position.copy(zone.position); edge.position.y = 0.014; edge.raycast = () => {};
    // Faisceau translucide du capteur vers la zone
    const beamMat = new THREE.MeshBasicMaterial({ color: 0x22d3ee, transparent: true, opacity: 0.05, depthWrite: false, side: THREE.DoubleSide });
    const beam = new THREE.Mesh(new THREE.ConeGeometry(1, 1, 40, 1, true, 0, Math.PI), beamMat);
    beam.raycast = () => {};
    this.scene.add(zone, edge, beam);
    // Ondes au sol lors d'une détection
    const ringMat = new THREE.MeshBasicMaterial({ color: 0xf0506e, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide });
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.9, 1, 64, 1, 0, Math.PI), ringMat);
    ring.rotation.x = Math.PI / 2; ring.position.set(-4.2, 0.016, 4.08); ring.raycast = () => {};
    this.scene.add(ring);

    this.setPirRange = (r) => {
      zone.scale.set(r, r, 1); edge.scale.set(r, r, 1);
      // cône : sommet au capteur, base = zone au sol
      beam.scale.set(r, 2.42, r); beam.position.set(-4.2, 2.42 / 2, 4.08); beam.rotation.set(0, -Math.PI / 2, 0);   // demi-cône tourné vers +Z
      this._pirRange = r;
    };
    this.setPirRange(3.2);

    let motion = false, online = false;
    this._register("pir", g, {
      anchorY: 0.22,
      apply: (d) => { online = d.online; motion = d.online && !!d.state.motion; [zone, edge, beam].forEach((m) => { m.visible = d.online; }); },
      tick: (t) => {
        const c = motion ? 0xf0506e : 0x22d3ee;
        zoneMat.color.set(c); edgeMat.color.set(c); beamMat.color.set(c);
        zoneMat.opacity = motion ? 0.18 + 0.1 * Math.sin(t * 10) : 0.08;
        beamMat.opacity = motion ? 0.09 : 0.04;
        ledMat.emissive.set(motion && Math.sin(t * 12) > 0 ? 0xff2244 : 0x000000);
        const k = (t * 1.2) % 1;
        ring.scale.set(this._pirRange * (0.2 + k * 0.8), this._pirRange * (0.2 + k * 0.8), 1);
        ringMat.opacity = motion ? (1 - k) * 0.7 : 0;
        domeMat.color.set(online ? 0xf5f5f2 : 0x6b7080);
      },
    });
  }

  /** Personnage virtuel (SIMULATION uniquement) : marche sur l'allée vers la porte.
      Sa position vient du serveur ; c'est le PIR virtuel qui décide s'il y a détection. */
  _human() {
    const g = this.human = new THREE.Group();
    const skin = mat(0xd6a27c), jacket = mat(0x3f4d6b), pants = mat(0x252a35), shoes = mat(0x15171c), hair = mat(0x2a1d16);
    const limb = (w, h, d, m, x, y) => {             // membre articulé en haut (pivot)
      const pivot = new THREE.Group(); pivot.position.set(x, y, 0);
      const part = box(pivot, 0, -h / 2, 0, w, h, d, m); part.castShadow = true;
      g.add(pivot); return pivot;
    };
    this.legL = limb(0.14, 0.82, 0.16, pants, -0.1, 0.86); this.legR = limb(0.14, 0.82, 0.16, pants, 0.1, 0.86);
    box(this.legL, 0, -0.84, 0.04, 0.15, 0.06, 0.26, shoes); box(this.legR, 0, -0.84, 0.04, 0.15, 0.06, 0.26, shoes);
    const torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.2, 0.42, 6, 16), jacket);
    torso.position.y = 1.18; torso.scale.set(1.05, 1, 0.68); torso.castShadow = true; g.add(torso);
    this.armL = limb(0.1, 0.62, 0.1, jacket, -0.28, 1.46); this.armR = limb(0.1, 0.62, 0.1, jacket, 0.28, 1.46);
    box(this.armL, 0, -0.66, 0, 0.09, 0.1, 0.09, skin); box(this.armR, 0, -0.66, 0, 0.09, 0.1, 0.09, skin);
    const head = new THREE.Mesh(new THREE.SphereGeometry(0.12, 20, 16), skin); head.position.y = 1.63; head.castShadow = true; g.add(head);
    const cap = new THREE.Mesh(new THREE.SphereGeometry(0.125, 20, 10, 0, Math.PI * 2, 0, Math.PI / 2.2), hair); cap.position.y = 1.645; g.add(cap);
    g.traverse((o) => { o.raycast = () => {}; });
    g.position.set(-4.2, 0, 11.5);
    g.visible = false;
    this.scene.add(g);
    const el = document.createElement("div"); el.className = "h3d-visitor"; el.textContent = "Visiteur (simulation)";
    const lbl = new CSS2DObject(el); lbl.position.set(0, 1.95, 0); g.add(lbl);
    this._visitor = { dist: null, server: null, target: null, speed: 1.1, phase: 0 };
  }

  _tickHuman(dt) {
    const v = this._visitor; if (!this.human.visible || v.dist == null) return;
    const before = v.dist;
    // Avance vers la cible à la vitesse réelle, et se recale doucement sur la position serveur
    const step = v.speed * dt;
    if (Math.abs(v.target - v.dist) <= step) v.dist = v.target; else v.dist += Math.sign(v.target - v.dist) * step;
    if (Math.abs(v.server - v.dist) > 0.3) v.dist += (v.server - v.dist) * 0.1;
    const moving = Math.abs(v.dist - before) > 1e-4;
    this.human.position.z = 4 + v.dist;
    this.human.rotation.y += ((v.target < v.dist || (!moving && v.target < 2) ? Math.PI : 0) - this.human.rotation.y) * 0.15;
    v.phase += moving ? dt * 7 : 0;
    const a = moving ? Math.sin(v.phase) * 0.55 : this.legL.rotation.x * 0.8;
    this.legL.rotation.x = a; this.legR.rotation.x = -a; this.armL.rotation.x = -a * 0.8; this.armR.rotation.x = a * 0.8;
  }

  /** Met à jour le monde simulé (null en mode réel → personnage masqué). */
  _applyWorld(world) {
    if (!world) { this.human.visible = false; return; }
    this.setPirRange(world.pir_range);
    const v = this._visitor, w = world.visitor;
    if (v.dist == null) v.dist = w.distance;
    v.server = w.distance; v.target = w.target; v.speed = w.speed;
    this.human.visible = true;
  }

  /** DHT11 mural dans le salon (boîtier bleu + grille). */
  _dht() {
    const g = new THREE.Group(); g.position.set(0.3, 1.55, 0.1);
    const bodyMat = new THREE.MeshStandardMaterial({ color: 0x2f7fd8, roughness: 0.6 });
    box(g, 0, 0, 0, 0.12, 0.16, 0.04, bodyMat);
    for (let i = 0; i < 4; i++) box(g, 0, 0.045 - i * 0.03, 0.022, 0.09, 0.01, 0.005, M.white, false);
    box(g, 0, -0.11, 0, 0.16, 0.06, 0.02, new THREE.MeshStandardMaterial({ color: 0x1a6b3a }));   // PCB
    this._register("dht11", g, {
      anchorY: 0.28,
      apply: (d) => { bodyMat.color.set(d.online ? 0x2f7fd8 : 0x3b3f47); },
      tick: () => {},
    });
  }

  /** Buzzer près de l'entrée : pulsations et ondes rouges quand l'alarme est active. */
  _buzzer() {
    const g = new THREE.Group(); g.position.set(-3.2, 1.6, 3.88);
    g.rotation.x = Math.PI / 2;
    const bodyMat = new THREE.MeshStandardMaterial({ color: 0x15171c, emissive: 0x000000, roughness: 0.4 });
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.06, 0.05, 24), bodyMat); g.add(body);
    const waves = [];
    for (let i = 0; i < 3; i++) {
      const w = new THREE.Mesh(new THREE.TorusGeometry(0.12, 0.008, 8, 40),
        new THREE.MeshBasicMaterial({ color: 0xf0506e, transparent: true, opacity: 0, depthWrite: false }));
      w.rotation.x = Math.PI / 2; w.position.y = -0.03; w.raycast = () => {};
      g.add(w); waves.push(w);
    }
    const light = new THREE.PointLight(0xff2244, 0, 6, 1.8); light.position.y = -0.4; g.add(light);
    let alarm = false, armed = false, online = false;
    this._register("buzzer", g, {
      anchorY: 0,
      apply: (d) => { online = d.online; alarm = d.online && d.state.alarm === "on"; armed = d.online && d.state.armed; },
      tick: (t) => {
        const p = alarm ? (Math.sin(t * 14) + 1) / 2 : 0;
        bodyMat.emissive.setRGB(p * 0.9, 0, p * 0.15);
        bodyMat.color.set(online ? (armed ? 0x2a1d33 : 0x15171c) : 0x3b3f47);
        light.intensity = alarm ? 4 + p * 10 : 0;
        waves.forEach((w, i) => {
          const k = ((t * 0.9) + i / 3) % 1;
          w.scale.setScalar(1 + k * 4);
          w.material.opacity = alarm ? (1 - k) * 0.8 : 0;
        });
      },
    });
    this.devices.buzzer.labelObj.position.set(0, -0.2, 0.25);
  }

  /** Écran LCD 16×2 dans le salon : texture dessinée à partir du texte envoyé par l'ESP32. */
  _lcd() {
    const g = new THREE.Group(); g.position.set(-1.2, 1.45, 0.1);
    box(g, 0, 0, -0.01, 0.62, 0.24, 0.02, new THREE.MeshStandardMaterial({ color: 0x1a6b3a }));   // PCB
    box(g, 0, 0, 0.005, 0.56, 0.17, 0.015, M.black);                                           // cadre
    const canvas = document.createElement("canvas"); canvas.width = 512; canvas.height = 128;
    const tex = new THREE.CanvasTexture(canvas); tex.colorSpace = THREE.SRGBColorSpace;
    const screenMat = new THREE.MeshBasicMaterial({ map: tex, toneMapped: false });
    const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.5, 0.125), screenMat);
    screen.position.z = 0.0135; g.add(screen);
    const draw = (l1, l2, on) => {
      const c = canvas.getContext("2d");
      c.fillStyle = on ? "#2f5fd6" : "#0d1424"; c.fillRect(0, 0, 512, 128);
      if (on) {
        c.fillStyle = "rgba(255,255,255,.06)";
        for (let i = 0; i < 16; i++) for (let r = 0; r < 2; r++) c.fillRect(8 + i * 31.5, 10 + r * 58, 28, 50);
        c.fillStyle = "#e9f1ff"; c.font = "bold 44px 'JetBrains Mono', Consolas, monospace"; c.textBaseline = "top";
        [l1, l2].forEach((line, r) => [...(line || "").padEnd(16).slice(0, 16)].forEach((ch, i) => c.fillText(ch, 10 + i * 31.5, 12 + r * 58)));
      }
      tex.needsUpdate = true;
    };
    draw("", "", false);
    let last = "";
    this._register("lcd", g, {
      anchorY: -0.24,
      apply: (d) => {
        const sig = `${d.online}|${d.state.line1}|${d.state.line2}`;
        if (sig !== last) { last = sig; draw(d.state.line1, d.state.line2, d.online); }
      },
      tick: () => {},
    });
  }

  /** ESP32 dans un petit boîtier technique (mur de l'entrée), LED d'activité. */
  _esp32() {
    const g = new THREE.Group(); g.position.set(-5.88, 1.45, 1.2);
    g.rotation.y = Math.PI / 2;
    const cab = new THREE.MeshStandardMaterial({ color: 0x4a515c, roughness: 0.6, metalness: 0.3 });
    box(g, 0, 0, 0, 0.5, 0.6, 0.02, cab);
    box(g, 0, 0.3, 0.07, 0.5, 0.02, 0.14, cab); box(g, 0, -0.3, 0.07, 0.5, 0.02, 0.14, cab);
    box(g, -0.25, 0, 0.07, 0.02, 0.6, 0.14, cab); box(g, 0.25, 0, 0.07, 0.02, 0.6, 0.14, cab);
    box(g, 0, 0, 0.14, 0.5, 0.6, 0.01, M.glass, false);
    box(g, 0, 0.05, 0.03, 0.2, 0.32, 0.015, M.black);                                // carte ESP32
    box(g, 0, 0.13, 0.042, 0.13, 0.12, 0.01, M.steel);                               // blindage Wi-Fi
    box(g, 0, -0.18, 0.03, 0.34, 0.08, 0.02, new THREE.MeshStandardMaterial({ color: 0x1a6b3a })); // bornier
    const ledMat = new THREE.MeshStandardMaterial({ color: 0x111, emissive: 0x000000 });
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.012, 8, 8), ledMat); led.position.set(0.06, -0.05, 0.045); g.add(led);
    let online = false;
    this._register("esp32", g, {
      anchorY: 0.42,
      apply: (d) => { online = d.online; },
      tick: (t) => { ledMat.emissive.set(online && Math.sin(t * 6) > -0.2 ? 0x3d7bff : 0x000000); },
    });
  }

  // ======================================================== Câblage animé (ESP32 → dispositifs)
  _buildWires() {
    const from = new THREE.Vector3(-5.8, 1.75, 1.2);
    const targets = { led: [1.9, 2.1], led2: [3.95, -2.2], pir: [-4.2, 3.9], keypad: [-3.5, 3.95], servo: [-4.5, 3.86], buzzer: [-3.2, 3.88],
      door: [-4.6, 3.9], dht11: [0.3, 0.1], lcd: [-1.2, 0.1] };
    const ys = { keypad: 1.35, pir: 2.42, dht11: 1.62, lcd: 1.56, buzzer: 1.66, servo: 2.32, door: 2.15 };
    for (const [key, [x, z]] of Object.entries(targets)) {
      const y = H - 0.08;
      const pts = [from, new THREE.Vector3(-5.8, y, 1.2), new THREE.Vector3(x, y, 1.2), new THREE.Vector3(x, y, z),
        new THREE.Vector3(x, ys[key] ?? H - 0.1, z)];
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const m = new THREE.LineDashedMaterial({ color: 0x22d3ee, dashSize: 0.12, gapSize: 0.1, transparent: true, opacity: 0.55 });
      const line = new THREE.Line(geo, m); line.computeLineDistances();
      line.raycast = () => {};
      this.scene.add(line);
      this.wires.push({ key, line, m });
    }
  }

  // ======================================================== Sélection à la souris
  _bindPicking() {
    const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
    const el = this.labels.domElement;
    let down = null;
    const pick = (e) => {
      const r = el.getBoundingClientRect();
      ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(ndc, this.camera);
      const hit = ray.intersectObjects(this.devGroup.children.concat(this.structure.children.filter((o) => o.userData.deviceKey)), true)
        .find((h) => h.object.userData.deviceKey);
      return hit?.object.userData.deviceKey || null;
    };
    el.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    el.addEventListener("pointerup", (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;   // c'était une rotation
      const key = pick(e);
      if (key) this._select(key, e.clientX, e.clientY); else this._select(null);
    });
    el.addEventListener("pointermove", (e) => { if (!e.buttons) el.style.cursor = pick(e) ? "pointer" : "grab"; });
    this.highlight = new THREE.BoxHelper(undefined, 0x22d3ee);
    this.highlight.visible = false;
    this.scene.add(this.highlight);
  }

  _select(key, x, y) {
    this.selected = key;
    if (key) {
      this.highlight.setFromObject(this.devices[key].root);
      this.highlight.visible = true;
    } else this.highlight.visible = false;
    this.onSelect(key, { x, y });
  }

  // ======================================================== API publique
  /** Applique les données de /api/devices (état CONFIRMÉ uniquement). */
  update(devices, transport, world = null) {
    this._applyWorld(world);
    for (const d of devices) {
      this.data[d.key] = d;
      const dev = this.devices[d.key];
      if (!dev) continue;
      dev.apply(d);
      dev.label.classList.toggle("offline", !d.online);
      dev.label.classList.toggle("pending", !!d.pending);
      dev.label.querySelector(".name").textContent = d.name;
      dev.label.querySelector(".val").textContent = this._shortValue(d);
    }
    // L'ESP32 est considéré actif s'il a confirmé au moins un dispositif
    const anyOnline = devices.some((d) => d.online);
    const esp = { key: "esp32", name: "ESP32 (contrôleur)", online: anyOnline, state: {}, transport,
      simulated: devices[0]?.simulated, model: "ESP32-WROOM-32", location: "Entrée — boîtier technique", gpio: "—",
      last_seen: devices.map((d) => d.last_seen).filter(Boolean).sort().pop() };
    this.data.esp32 = esp;
    this.devices.esp32.apply(esp);
    this.devices.esp32.label.classList.toggle("offline", !anyOnline);
    this.devices.esp32.label.querySelector(".name").textContent = "ESP32";
    this.devices.esp32.label.querySelector(".val").textContent = anyOnline ? (transport?.simulation ? "virtuel" : "MQTT") : "";
    for (const w of this.wires) {
      const on = this.data[w.key]?.online;
      w.m.color.set(on ? 0x22d3ee : 0xf0506e);
      w.m.opacity = on ? 0.55 : 0.25;
    }
    if (this.selected) this.highlight.setFromObject(this.devices[this.selected].root);
  }

  _shortValue(d) {
    if (!d.online) return "hors ligne";
    const s = d.state || {};
    switch (d.key) {
      case "led": case "led2": return s.power === "on" ? "ON" : "OFF";
      case "door": return s.door === "open" ? "ouverte" : "fermée";
      case "servo": return `${s.angle ?? 0}°`;
      case "dht11": return s.temperature != null ? `${Number(s.temperature).toFixed(1)} °C · ${Number(s.humidity).toFixed(0)} %` : "—";
      case "pir": return s.motion ? "MOUVEMENT" : "calme";
      case "buzzer": return s.alarm === "on" ? "ALARME" : s.armed ? "armé" : "désarmé";
      case "lcd": return "";
      case "keypad": return s.locked_until ? "BLOQUÉ" : s.entry_deadline ? "code attendu" : !s.code_defined ? "aucun code" : s.last === "ok" ? "accès OK" : s.last === "erreur" ? `erreur ${s.failures}/${s.max}` : "prêt";
      default: return "";
    }
  }

  setRoofVisible(v) {
    this.roofVisible = v;
    if (v) this.roof.visible = true;
    this.roomLabels.forEach((o) => { o.visible = !v; });    // noms des pièces masqués sous le toit
  }
  setCutaway(v) { this.cutaway = v; }
  setLabelsVisible(v) { this.labels.domElement.classList.toggle("hide-labels", !v); }
  setWiresVisible(v) { this.wires.forEach((w) => { w.line.visible = v; }); }

  resetView() {
    this.camera.position.set(1.5, 12.5, 13.5);
    this._targetGoal = new THREE.Vector3(-0.5, 0.4, 0.6);
    this.controls.target.copy(this._targetGoal);
    this.controls.update();
  }

  /** Recentre la caméra sur un dispositif. */
  focus(key) {
    const dev = this.devices[key]; if (!dev) return;
    const p = new THREE.Vector3(); dev.root.getWorldPosition(p);
    this._targetGoal = p;
    const dir = this.camera.position.clone().sub(this.controls.target).normalize();
    this._camGoal = p.clone().add(dir.multiplyScalar(6));
  }

  /** Position écran (px, relative au conteneur) d'un dispositif. */
  screenPosition(key) {
    const dev = this.devices[key]; if (!dev) return null;
    const p = new THREE.Vector3(); dev.root.getWorldPosition(p); p.project(this.camera);
    return { x: (p.x + 1) / 2 * this.container.clientWidth, y: (1 - p.y) / 2 * this.container.clientHeight, visible: p.z < 1 };
  }

  dispose() {
    this.renderer.setAnimationLoop(null);
    this._ro.disconnect();
    this.renderer.dispose();
    this.container.innerHTML = "";
  }

  // ======================================================== Boucle d'animation
  _frame() {
    const dt = Math.min(this.clock.getDelta(), 0.05), t = this.clock.elapsedTime;
    // Vue en coupe : les murs descendent en douceur
    const sy = this.cutaway ? CUT : 1;
    this.structure.scale.y += (sy - this.structure.scale.y) * 0.1;
    // Toit amovible : glisse vers le haut et s'efface
    const ry = this.roofVisible ? H + 0.11 : H + 4;
    this.roof.position.y += (ry - this.roof.position.y) * 0.1;
    M.roof.opacity = THREE.MathUtils.clamp(1 - (this.roof.position.y - H - 0.11) / 3, 0, 1);
    if (!this.roofVisible && M.roof.opacity < 0.02) this.roof.visible = false;
    // Câbles : flux de données animé
    for (const w of this.wires) w.m.dashOffset = -t * 0.4;
    // Dispositifs
    for (const dev of Object.values(this.devices)) dev.tick(t, dt);
    this._tickHuman(dt);
    // Recentrage caméra
    if (this._camGoal) {
      this.camera.position.lerp(this._camGoal, 0.08);
      if (this.camera.position.distanceTo(this._camGoal) < 0.05) this._camGoal = null;
    }
    this.controls.target.lerp(this._targetGoal, 0.08);
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
  }
}
