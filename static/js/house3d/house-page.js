/* ==========================================================================
   Page « Maison 3D » : relie le module SmartHouse3D à l'API sécurisée.
   - Lit l'état CONFIRMÉ des dispositifs (/api/devices) toutes les 1,5 s
   - Envoie les commandes via SH.api (session + CSRF + RBAC côté serveur)
   - Démonstration : commande sans authentification → 401 journalisé
   ========================================================================== */
import { SmartHouse3D } from "./SmartHouse3D.js";

const { api, esc, toast, relTime, pill, SEVERITY, CATEGORY, DEVICE_NAMES, role } = SH;
const $ = (id) => document.getElementById(id);

// Descriptions affichées dans la fenêtre d'information
const INFO = {
  led:    { icon: "bi-lightbulb", fn: "Éclairage intelligent au plafond du salon, piloté à distance." },
  led2:   { icon: "bi-lightbulb", fn: "Éclairage intelligent au plafond de la chambre." },
  door:   { icon: "bi-door-closed", fn: "Porte d'entrée automatisée. Son ouverture est réservée à l'administrateur." },
  servo:  { icon: "bi-gear-wide-connected", fn: "Servo-moteur SG90 qui actionne la porte (0° fermée, 90° ouverte)." },
  pir:    { icon: "bi-person-walking", fn: "Détecteur infrarouge passif : détecte les mouvements près de l'entrée." },
  dht11:  { icon: "bi-thermometer-half", fn: "Mesure la température et l'humidité du salon toutes les 5 s." },
  buzzer: { icon: "bi-megaphone", fn: "Alarme sonore : signale une intrusion ou un événement suspect." },
  keypad: { icon: "bi-grid-3x3-gap", fn: "Clavier à code de la porte : le bon code désarme la surveillance et ouvre la porte ; trop d'erreurs déclenchent l'alarme." },
  lcd:    { icon: "bi-display", fn: "Écran 16×2 : affiche les informations système calculées par l'ESP32." },
  esp32:  { icon: "bi-cpu", fn: "Microcontrôleur central : pilote les équipements et dialogue avec la plateforme (messages signés HMAC)." },
};
const ACTION_LABELS = { on: "Allumer", off: "Éteindre", open: "Ouvrir", close: "Fermer", arm: "Armer", disarm: "Désarmer" };

let house, devices = [], transport = null, world = null, selected = null, busy = new Set();

// ------------------------------------------------------------------ Démarrage
try {
  house = new SmartHouse3D($("house3d"), { onSelect: showPopup });
  $("h3d-loading").remove();
} catch (e) {
  $("h3d-loading").innerHTML = `<div class="text-center"><i class="bi bi-exclamation-triangle" style="color:var(--amber);font-size:28px"></i><br>
    Impossible d'initialiser la 3D (WebGL indisponible ?)<br><span class="text-3">${esc(e.message)}</span></div>`;
}

async function refresh() {
  try {
    const d = await api("/api/devices");
    devices = d.devices; transport = d.transport; world = d.world;
    house?.update(devices, transport, world);
    renderVisitor();
    renderKeypad();
    SH.syncAlarm(devices);          // sirène sonore synchronisée avec le buzzer 3D
    renderSource(); renderControls(); renderSensors();
    if (selected) showPopup(selected, null, true);
  } catch (e) { /* message déjà géré par SH.api (session expirée → login) */ }
}

// ------------------------------------------------------------------ Bandeau "source des données"
function renderSource() {
  const sim = transport?.simulation;
  $("h3d-source").innerHTML = sim
    ? `<span class="sim-badge" title="Aucun ESP32 physique : les états viennent de l'ESP32 virtuel du serveur"><span class="pulse"></span>DONNÉES SIMULÉES</span>`
    : `<span class="sim-badge live-badge"><span class="pulse"></span>ESP32 RÉEL · ${esc(transport?.name || "")}</span>`;
}

// ------------------------------------------------------------------ Commandes rapides
function ctrlButton(key, action, icon, label, active) {
  const d = devices.find((x) => x.key === key);
  const allowed = d?.can_control;
  const disabled = !d || !allowed || !d.online || d.pending || busy.has(key);
  const why = !allowed ? "Réservé à l'administrateur" : !d?.online ? "Dispositif hors ligne" : "";
  return `<button class="btn-x btn-sm-x w-100 ${active ? "btn-primary-x" : ""}" data-key="${key}" data-action="${action}" ${disabled ? "disabled" : ""} title="${why}">
    <i class="bi ${allowed ? icon : "bi-lock-fill"}"></i> ${label}</button>`;
}
function renderControls() {
  const s = (k) => devices.find((x) => x.key === k)?.state || {};
  const row = (title, html) => `<div><div class="text-3 mb-1" style="font-size:11.5px">${title}</div><div class="d-flex gap-2">${html}</div></div>`;
  $("quick-controls").innerHTML =
    row("LED salon", ctrlButton("led", "on", "bi-lightbulb-fill", "ON", s("led").power === "on") + ctrlButton("led", "off", "bi-lightbulb", "OFF", s("led").power === "off")) +
    row("LED chambre", ctrlButton("led2", "on", "bi-lightbulb-fill", "ON", s("led2").power === "on") + ctrlButton("led2", "off", "bi-lightbulb", "OFF", s("led2").power === "off")) +
    row("Porte d'entrée", ctrlButton("door", "open", "bi-unlock", "Ouvrir", s("door").door === "open") + ctrlButton("door", "close", "bi-lock", "Fermer", s("door").door === "closed")) +
    row("Alarme", ctrlButton("buzzer", "on", "bi-volume-up", "Activer", s("buzzer").alarm === "on") + ctrlButton("buzzer", "off", "bi-volume-mute", "Couper", s("buzzer").alarm === "off"));
}

function renderSensors() {
  const dht = devices.find((x) => x.key === "dht11"), pir = devices.find((x) => x.key === "pir");
  const tile = (label, value, color) => `<div class="col-4"><div class="device-meta d-block"><div><span>${label}</span>
    <strong style="font-size:15px;color:${color}">${value}</strong></div></div></div>`;
  const nc = `<span class="text-3" style="font-size:12px">non confirmé</span>`;
  $("sensor-box").innerHTML =
    tile("Temp.", dht?.online && dht.state.temperature != null ? `${Number(dht.state.temperature).toFixed(1)}°` : nc, "var(--amber)") +
    tile("Humidité", dht?.online && dht.state.humidity != null ? `${Number(dht.state.humidity).toFixed(0)}%` : nc, "var(--cyan)") +
    tile("PIR", pir?.online ? (pir.state.motion ? "Mouvement" : "Calme") : nc, pir?.state.motion ? "var(--red)" : "var(--green)");
}

/** Envoie une commande via l'API sécurisée puis attend l'acquittement du dispositif. */
async function sendCommand(key, action) {
  busy.add(key); renderControls();
  try {
    const { command } = await api(`/api/devices/${key}/command`, { method: "POST", body: { action } });
    toast(`${ACTION_LABELS[action]} : commande signée envoyée, attente de confirmation…`, "info", DEVICE_NAMES[key]);
    for (let i = 0; i < 24; i++) {
      await new Promise((r) => setTimeout(r, 400));
      const st = (await api(`/api/commands/${command.id}`)).command.status;
      if (st === "acked") { toast("Exécution confirmée par le dispositif.", "success", DEVICE_NAMES[key]); break; }
      if (st === "timeout" || st === "failed") { toast("Aucune confirmation : l'état 3D n'a pas changé.", "warning", DEVICE_NAMES[key]); break; }
    }
  } catch (e) {
    toast(e.message, e.status === 403 ? "error" : "warning", e.status === 403 ? "Accès refusé" : "Commande refusée");
  } finally {
    busy.delete(key); refresh();
  }
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-key][data-action]");
  if (!b || b.disabled) return;
  if (b.dataset.action === "open" && !confirm("Confirmer l'ouverture de la porte d'entrée ?")) return;
  sendCommand(b.dataset.key, b.dataset.action);
});

// ------------------------------------------------------------------ Fenêtre d'information
function stateRows(d) {
  if (!d.online) return `<span>État</span><span style="color:var(--red)">Non confirmé (hors ligne)</span>`;
  const s = d.state || {};
  switch (d.key) {
    case "led": case "led2": return `<span>État</span><span>${s.power === "on" ? "Allumée" : "Éteinte"}</span>`;
    case "door": return `<span>État</span><span>${s.door === "open" ? "Ouverte" : "Fermée"}</span>`;
    case "servo": return `<span>Angle</span><span>${s.angle ?? 0}° (${s.position === "open" ? "ouvert" : "fermé"})</span>`;
    case "pir": return `<span>Mouvement</span><span>${s.motion ? "Détecté" : "Aucun"}</span><span>Dernière détection</span><span>${s.last_motion ? relTime(s.last_motion) : "aucune"}</span>`;
    case "dht11": return `<span>Température</span><span>${Number(s.temperature).toFixed(1)} °C</span><span>Humidité</span><span>${Number(s.humidity).toFixed(1)} %</span>`;
    case "buzzer": return `<span>Alarme</span><span>${s.alarm === "on" ? "En cours" : "Silencieuse"}</span><span>Surveillance</span><span>${s.armed ? "Armée" : "Désarmée"}</span>`;
    case "keypad": return `<span>Code configuré</span><span>${s.code_defined ? "oui (empreinte)" : "non"}</span>
      <span>Erreurs</span><span>${s.failures ?? 0} / ${s.max ?? 3}</span>
      <span>État</span><span>${s.locked_until ? "bloqué" : s.entry_deadline ? "code attendu" : "prêt"}</span>`;
    case "lcd": return `<span>Affichage</span><span><div class="h3d-lcd">${esc((s.line1 || "").padEnd(16))}\n${esc((s.line2 || "").padEnd(16))}</div></span>`;
    case "esp32": return `<span>Liaison</span><span>${esc(d.transport?.name || "—")}</span>
      <span>Dispositifs</span><span>${devices.filter((x) => x.online).length}/${devices.length} confirmés</span>
      <span>Messages</span><span>${d.transport?.published ?? 0} envoyés · ${d.transport?.received ?? 0} reçus · <span style="color:${d.transport?.rejected ? "var(--red)" : "inherit"}">${d.transport?.rejected ?? 0} rejetés</span></span>`;
    default: return "";
  }
}

function showPopup(key, pos, keepPosition = false) {
  const box = $("h3d-popup");
  selected = key;
  if (!key) { box.classList.add("d-none"); return; }
  const d = key === "esp32" ? house.data.esp32 : devices.find((x) => x.key === key);
  if (!d) return;
  const info = INFO[key] || {};
  const actions = (d.actions || []).filter((a) => ["on", "off", "open", "close"].includes(a));
  box.innerHTML = `
    <button class="close" aria-label="Fermer" id="popup-close"><i class="bi bi-x-lg"></i></button>
    <div class="d-flex align-items-center gap-2">
      <div class="kpi-icon tint-blue" style="width:36px;height:36px;font-size:16px;border-radius:10px"><i class="bi ${info.icon || "bi-cpu"}"></i></div>
      <div><div style="font-weight:700">${esc(d.name)}</div>
        <span class="pill ${d.online ? "pill-green live" : "pill-red"}" style="font-size:10.5px">${d.online ? "Connecté" : "Hors ligne"}</span>
        ${d.simulated ? `<span class="pill pill-amber no-dot" style="font-size:10px">SIMULÉ</span>` : ""}
        ${d.pending ? `<span class="pill pill-amber" style="font-size:10px">en attente</span>` : ""}</div>
    </div>
    <div class="desc">${esc(info.fn || "")}</div>
    <div class="kv">${stateRows(d)}
      <span>Modèle</span><span>${esc(d.model || "—")}</span>
      <span>Emplacement</span><span>${esc(d.location || "—")}</span>
      <span>Broche</span><span class="mono">${esc(d.gpio || "—")}</span>
      <span>Dernier signal</span><span>${d.last_seen ? relTime(d.last_seen) : "jamais confirmé"}</span>
      ${key !== "esp32" ? `<span>Protection</span><span><i class="bi bi-shield-lock" style="color:var(--green)"></i> HMAC + RBAC</span>` : ""}
    </div>
    ${actions.length ? `<div class="d-flex gap-2">${actions.map((a) => {
      const dis = !d.can_control || !d.online || d.pending || busy.has(key);
      return `<button class="btn-x btn-sm-x flex-fill" data-key="${key}" data-action="${a}" ${dis ? "disabled" : ""}>
        <i class="bi ${d.can_control ? "bi-send" : "bi-lock-fill"}"></i> ${ACTION_LABELS[a]}</button>`;
    }).join("")}</div>${!d.can_control ? `<div class="lock-note mt-2"><i class="bi bi-lock-fill"></i> Votre rôle ne permet pas de piloter ce dispositif.</div>` : ""}` : ""}
    <button class="btn-x btn-sm-x w-100 mt-2" id="popup-focus"><i class="bi bi-crosshair"></i> Centrer la vue</button>`;
  box.classList.remove("d-none");
  if (!keepPosition && pos) {
    const r = $("house3d").getBoundingClientRect();
    const x = Math.min(Math.max(12, pos.x - r.left + 16), r.width - box.offsetWidth - 12);
    const y = Math.min(Math.max(60, pos.y - r.top - 40), r.height - box.offsetHeight - 12);
    box.style.left = `${x}px`; box.style.top = `${y}px`;
  }
  $("popup-close").onclick = () => { house._select(null); };
  $("popup-focus").onclick = () => house.focus(key);
}

// ------------------------------------------------------------------ Barre d'outils
function toggle(id, fn) {
  $(id).addEventListener("click", (e) => { const on = !e.currentTarget.classList.contains("active"); e.currentTarget.classList.toggle("active", on); fn(on); });
}
if (house) {
  toggle("t-roof", (v) => house.setRoofVisible(v));
  toggle("t-cut", (v) => house.setCutaway(v));
  toggle("t-labels", (v) => house.setLabelsVisible(v));
  toggle("t-wires", (v) => house.setWiresVisible(v));
  $("t-reset").addEventListener("click", () => house.resetView());
}

// ------------------------------------------------------------------ Personnage virtuel (simulation)
function renderVisitor() {
  const box = $("visitor-status"); if (!box || !world) return;
  const v = world.visitor, pir = devices.find((x) => x.key === "pir"), buz = devices.find((x) => x.key === "buzzer");
  const inZone = v.distance <= world.pir_range;
  box.innerHTML = `Distance à la porte : <strong class="text-2">${v.distance.toFixed(1)} m</strong>
    · zone du PIR : ${world.pir_range} m · ${inZone ? `<span style="color:var(--amber)">dans la zone</span>` : "hors zone"}<br>
    Capteur : ${pir?.online ? (pir.state.motion ? `<span style="color:var(--red)">mouvement détecté</span>` : "aucun mouvement") : "hors ligne"}
    · Surveillance : ${buz?.online ? (buz.state.armed ? `<span style="color:var(--violet)">armée</span> (alerte + sirène)` : "désarmée (simple notification)") : "—"}`;
  $("visitor-approach").disabled = v.target < 1;
  $("visitor-leave").disabled = v.target > 1 && !v.moving;
}
async function moveVisitor(action) {
  try {
    const r = await api("/api/simulation/visitor", { method: "POST", body: { action } });
    world = r.world; house?.update(devices, transport, world); renderVisitor();
  } catch (e) { toast(e.message, "error"); }
}
$("visitor-approach")?.addEventListener("click", () => moveVisitor("approach"));
$("visitor-leave")?.addEventListener("click", () => moveVisitor("leave"));

// ------------------------------------------------------------------ Clavier à code
let kpInput = "", kpTimer = null;
function renderKeypad() {
  const kp = devices.find((x) => x.key === "keypad"), buz = devices.find((x) => x.key === "buzzer");
  if (!kp || !$("kp-status")) return;
  const s = kp.state || {};
  const pillHtml = !kp.online ? `<span class="pill pill-red">Hors ligne</span>`
    : s.locked_until ? `<span class="pill pill-red">Bloqué</span>`
    : s.entry_deadline ? `<span class="pill pill-amber live">Code attendu</span>`
    : !s.code_defined ? `<span class="pill pill-amber">Aucun code</span>` : `<span class="pill pill-green">Prêt</span>`;
  $("kp-pill").innerHTML = pillHtml;
  const remaining = (iso) => Math.max(0, Math.ceil((new Date(iso) - Date.now()) / 1000));
  const lines = [];
  if (s.entry_deadline) lines.push(`<span style="color:var(--amber)"><i class="bi bi-hourglass-split"></i> Saisie du code attendue : <strong id="kp-count">${remaining(s.entry_deadline)}</strong> s</span>`);
  if (s.locked_until) lines.push(`<span style="color:var(--red)"><i class="bi bi-lock-fill"></i> Clavier bloqué encore ${Math.ceil(remaining(s.locked_until) / 60)} min (alarme déclenchée)</span>`);
  lines.push(`Erreurs : <strong>${s.failures ?? 0}</strong> / ${s.max ?? 3} · Surveillance : ${buz?.state?.armed ? `<span style="color:var(--violet)">armée</span>` : "désarmée"}`
    + (buz?.state?.alarm === "on" ? ` · <span style="color:var(--red)">sirène active</span>` : ""));
  if (!s.code_defined) lines.push(`<span style="color:var(--amber)">Aucun code défini : toute saisie est refusée.</span>`);
  $("kp-status").innerHTML = lines.join("<br>");
  clearInterval(kpTimer);
  if (s.entry_deadline) kpTimer = setInterval(() => { const el = $("kp-count"); if (el) el.textContent = remaining(s.entry_deadline); }, 500);
}
function kpScreen(msg, cls = "") {
  const el = $("kp-screen"); if (!el) return;
  el.className = `kp-screen mono ${cls}`;
  el.textContent = msg ?? ("•".repeat(kpInput.length) || " ");
}
$("kp-grid")?.addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-k]"); if (!b) return;
  const k = b.dataset.k;
  if (k === "⌫") { kpInput = kpInput.slice(0, -1); return kpScreen(); }
  if (k !== "✓") { if (kpInput.length < 8) kpInput += k; return kpScreen(); }
  if (!kpInput) return;
  const code = kpInput; kpInput = "";
  kpScreen("…");
  try {
    await api("/api/simulation/keypad", { method: "POST", body: { code } });
    await new Promise((r) => setTimeout(r, 500));
    await refresh();
    const s = devices.find((x) => x.key === "keypad")?.state || {};
    if (s.last === "ok") { kpScreen("ACCÈS OK", "ok"); toast("Code correct : surveillance désarmée, porte ouverte.", "success", "Clavier"); }
    else if (s.last === "alarme") { kpScreen("ALARME", "err"); toast("Trop de codes erronés : alarme et alerte d'intrusion.", "error", "Clavier"); }
    else if (s.last === "bloque") { kpScreen("BLOQUÉ", "err"); }
    else { kpScreen("ERREUR", "err"); toast(`Code erroné (${s.failures}/${s.max}).`, "warning", "Clavier"); }
  } catch (err) { kpScreen("ERREUR", "err"); toast(err.message, "error"); }
  setTimeout(() => kpScreen(), 1800);
});
$("kp-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/api/door-code", { method: "PUT", body: { code: f.code.value, confirm: f.confirm.value, password: f.password.value,
      essais_max: parseInt(f.essais_max.value, 10), delai_entree_s: parseInt(f.delai.value, 10) } });
    toast("Code d'accès enregistré.", "success", "Clavier"); f.reset(); f.closest("details").open = false; refresh();
  } catch (err) { toast(err.message, "error"); }
});

// ------------------------------------------------------------------ Démonstration sécurité
function demoLine(ok, title, detail) {
  $("demo-result").insertAdjacentHTML("afterbegin", `<div class="demo-line ${ok ? "denied" : "fail"}">
    <i class="bi ${ok ? "bi-shield-fill-check" : "bi-shield-fill-x"}" style="color:${ok ? "var(--green)" : "var(--red)"};font-size:16px"></i>
    <div><div style="font-weight:600">${title}</div><div class="text-2">${detail}</div></div></div>`);
}

/** Requête volontairement SANS cookie de session ni jeton CSRF (simulation d'un attaquant). */
$("demo-unauth").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  await SH.withLoading(btn, async () => {
    const res = await fetch("/api/devices/door/command", {
      method: "POST", credentials: "omit",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "open" }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) demoLine(true, `Refusée : HTTP ${res.status}`, `« ${esc(body.error)} » — aucune commande n'a été envoyée à l'ESP32, la tentative est journalisée.`);
    else demoLine(false, `Réponse inattendue : HTTP ${res.status}`, "La commande aurait dû être refusée.");
    refresh(); loadAlerts();
  });
});

$("demo-forbidden")?.addEventListener("click", async () => {
  try {
    await api("/api/devices/door/command", { method: "POST", body: { action: "open" } });
    demoLine(false, "Commande acceptée", "Ce rôle ne devrait pas pouvoir ouvrir la porte.");
  } catch (err) {
    demoLine(err.status === 403, `Refusée : HTTP ${err.status}`, `« ${esc(err.message)} » — contrôle RBAC appliqué par le serveur.`);
  }
  loadAlerts();
});

$("demo-forge")?.addEventListener("click", async () => {
  try {
    await api("/api/simulation/forge", { method: "POST" });
    demoLine(true, "Message falsifié rejeté", "Faux ACK « porte ouverte » avec une signature HMAC invalide : ignoré par le serveur, l'état de la porte 3D ne change pas.");
    setTimeout(loadAlerts, 400);
  } catch (err) { toast(err.message, "error"); }
});

// ------------------------------------------------------------------ Alertes
async function loadAlerts() {
  try {
    const d = await api("/api/notifications?after=0");
    const items = d.items.filter((n) => n.severity !== "normal").slice(0, 10);
    $("alert-feed").innerHTML = items.length ? items.map((n) => {
      const [, icon, tint] = CATEGORY[n.category] || ["", "bi-info", "tint-blue"];
      return `<li><div class="ic ${tint}"><i class="bi ${icon}"></i></div><div class="flex-fill" style="min-width:0">
        <div class="t clamp-2" title="${esc(n.action)}">${esc(n.action)}</div>
        <div class="s d-flex align-items-center gap-2 flex-wrap mt-1">${pill(SEVERITY, n.severity)}<span>${esc(n.username || "système")} · ${relTime(n.ts)}</span></div></div></li>`;
    }).join("") : `<li class="text-3" style="font-size:12.5px">Aucune alerte récente</li>`;
  } catch { /* ignore */ }
}

document.addEventListener("sh:refresh", () => { refresh(); loadAlerts(); });
refresh(); loadAlerts();
setInterval(refresh, 1500);
setInterval(loadAlerts, 5000);
void role;
