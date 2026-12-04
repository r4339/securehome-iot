/* Gestion des dispositifs : cartes interactives + cycle commande → ACK confirmé. */
(() => {
  const { api, esc, relTime, toast } = SH;
  const grid = document.getElementById("device-grid");
  const waiting = new Set(); // dispositifs dont on attend l'ACK côté UI

  const ICONS = { led: "bi-lightbulb-fill", led2: "bi-lightbulb-fill", lcd: "bi-display", door: "bi-door-closed-fill", dht11: "bi-thermometer-sun", pir: "bi-person-walking", buzzer: "bi-megaphone-fill", servo: "bi-gear-wide-connected" };
  const TINT = { led: "tint-amber", led2: "tint-amber", lcd: "tint-cyan", door: "tint-blue", dht11: "tint-cyan", pir: "tint-violet", buzzer: "tint-red", servo: "tint-blue" };

  function gauge(value, max, color, unit, label) {
    const c = 2 * Math.PI * 46, pct = value == null ? 0 : Math.min(1, value / max);
    return `<div class="gauge"><svg width="110" height="110" viewBox="0 0 110 110">
      <circle cx="55" cy="55" r="46" stroke="rgba(120,150,255,.1)" stroke-width="9" fill="none"/>
      <circle cx="55" cy="55" r="46" stroke="${color}" stroke-width="9" fill="none" stroke-linecap="round"
        stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - pct)}" style="transition:stroke-dashoffset .8s ease;filter:drop-shadow(0 0 6px ${color})"/></svg>
      <div class="val"><div>${value == null ? "—" : value}<small>${unit} · ${label}</small></div></div></div>`;
  }

  /** Boutons segmentés ; désactivés si pas de droit, hors ligne ou commande en attente. */
  function controls(d, buttons) {
    const blocked = !d.can_control || !d.online || d.pending || waiting.has(d.key);
    let note = "";
    if (!d.can_control) note = `<div class="lock-note"><i class="bi bi-lock-fill"></i> Réservé à l'administrateur (refusé côté serveur)</div>`;
    else if (!d.online) note = `<div class="lock-note" style="color:var(--red)"><i class="bi bi-wifi-off"></i> Dispositif non connecté : commande impossible</div>`;
    else if (d.pending || waiting.has(d.key)) note = `<div class="lock-note" style="color:var(--amber)"><span class="spinner-border spinner-border-sm"></span> En attente de confirmation du dispositif…</div>`;
    return `<div class="seg">${buttons.map(([action, label, icon, active, danger]) =>
      `<button data-device="${d.key}" data-action="${action}" class="${active ? "active" : ""} ${danger ? "danger" : ""}" ${blocked ? "disabled" : ""}>
        <i class="bi ${icon}"></i>${label}</button>`).join("")}</div>${note}`;
  }

  function body(d) {
    const s = d.state || {};
    const unconfirmed = `<div class="device-state text-3">État non confirmé</div>`;
    switch (d.key) {
      case "lcd": return `
        <div class="mono p-3" style="border-radius:10px;background:#0b2a3a;border:2px solid #123c52;color:#7ff3ff;font-size:15px;line-height:1.5;letter-spacing:.06em;white-space:pre;text-shadow:0 0 8px rgba(34,211,238,.6)">${d.online ? esc((s.line1 || "").padEnd(16)) + "\n" + esc((s.line2 || "").padEnd(16)) : " \n "}</div>
        <div class="lock-note"><i class="bi bi-eye"></i> Texte calculé et envoyé par l'ESP32 (lecture seule)</div>`;
      case "led": case "led2": return `
        <div class="device-state">${d.online ? (s.power === "on" ? "Allumée" : "Éteinte") : unconfirmed}</div>
        ${controls(d, [["on", "ON", "bi-power", s.power === "on"], ["off", "OFF", "bi-circle", s.power === "off"]])}`;
      case "door": return `
        <div class="device-state">${d.online ? (s.door === "open" ? "Porte ouverte" : "Porte fermée & verrouillée") : unconfirmed}</div>
        ${controls(d, [["open", "Ouvrir", "bi-unlock", s.door === "open", true], ["close", "Fermer", "bi-lock", s.door === "closed"]])}`;
      case "dht11": return `
        <div class="d-flex justify-content-around">
          ${gauge(d.online ? s.temperature : null, 50, "#f5b841", "°C", "Temp.")}
          ${gauge(d.online ? s.humidity : null, 100, "#22d3ee", "%", "Humidité")}</div>
        <div class="lock-note"><i class="bi bi-eye"></i> Capteur en lecture seule · mesure toutes les 5 s</div>`;
      case "pir": return `
        <div class="d-flex align-items-center gap-3">
          <div class="radar ${!d.online ? "off" : s.motion ? "alert" : ""}"><div class="sweep"></div></div>
          <div><div class="device-state" style="${s.motion && d.online ? "color:var(--red)" : ""}">${d.online ? (s.motion ? "Mouvement détecté" : "Aucun mouvement") : "État non confirmé"}</div>
          <div class="text-3" style="font-size:12px">Dernière détection : ${s.last_motion ? relTime(s.last_motion) : "aucune"}</div></div></div>
        <div class="lock-note"><i class="bi bi-eye"></i> Capteur en lecture seule · portée ~7 m</div>`;
      case "buzzer": return `
        <div class="device-state">${d.online ? (s.alarm === "on" ? `<span style="color:var(--red)">Alarme en cours</span>` : "Silencieux") : unconfirmed}
          ${d.online ? `<span class="pill ${s.armed ? "pill-violet" : "pill-gray"} ms-2" style="vertical-align:middle">${s.armed ? "Armé" : "Désarmé"}</span>` : ""}</div>
        ${controls(d, [["on", "Activer", "bi-volume-up", s.alarm === "on", true], ["off", "Couper", "bi-volume-mute", s.alarm === "off"]])}
        ${d.can_control && d.online ? `<button class="btn-x btn-sm-x" data-device="buzzer" data-action="${s.armed ? "disarm" : "arm"}" ${d.pending || waiting.has("buzzer") ? "disabled" : ""}>
          <i class="bi ${s.armed ? "bi-shield-slash" : "bi-shield-check"}"></i> ${s.armed ? "Désarmer" : "Armer"} la surveillance</button>` : ""}`;
      case "servo": return `
        <div class="servo-dial"><div class="arc"></div><div class="arm" style="transform:rotate(${-(d.online ? s.angle || 0 : 0)}deg)"></div><div class="hub"></div></div>
        <div class="text-center"><div class="device-state">${d.online ? `${s.angle ?? 0}°` : "—"}</div>
          <div class="text-3" style="font-size:12px">${d.online ? (s.position === "open" ? "Position : porte ouverte" : "Position : porte fermée") : "État non confirmé"}</div></div>
        <div class="lock-note"><i class="bi bi-link-45deg"></i> Piloté via la Porte intelligente</div>`;
    }
    return "";
  }

  function card(d) {
    const s = d.state || {};
    const lit = d.online && ((d.key === "led" || d.key === "led2") && s.power === "on");
    const alarm = d.online && d.key === "buzzer" && s.alarm === "on";
    const icon = d.key === "door" && s.door === "open" ? "bi-door-open-fill" : ICONS[d.key];
    return `<div class="col-md-6 col-xxl-4">
      <div class="card-x hover device-card ${d.online ? "" : "device-offline"}">
        <div class="device-head">
          <div class="device-icon ${TINT[d.key]} ${lit ? "lit" : ""} ${alarm ? "alarm" : ""}"><i class="bi ${icon}"></i></div>
          <div class="flex-fill" style="min-width:0">
            <div class="d-flex align-items-center gap-2 flex-wrap"><h3 class="card-title">${esc(d.name)}</h3>
              ${d.simulated ? `<span class="pill pill-amber no-dot" style="font-size:10px" title="Données produites par l'ESP32 virtuel">SIMULÉ</span>` : ""}</div>
            <div class="text-3" style="font-size:12px">${esc(d.model)} · ${esc(d.location)}</div>
          </div>
          <span class="pill ${d.online ? "pill-green live" : "pill-red"}">${d.online ? "Connecté" : "Hors ligne"}</span>
        </div>
        ${body(d)}
        <div class="device-meta mt-auto">
          <div><span>Broche</span><span class="mono" style="color:var(--text);font-size:12px;text-transform:none;letter-spacing:0">${esc(d.gpio)}</span></div>
          <div><span>Dernier signal</span>${d.last_seen ? relTime(d.last_seen) : "jamais confirmé"}</div>
          <div><span>Type</span>${d.type === "sensor" ? "Capteur" : "Actionneur"}</div>
          <div><span>Protection</span><i class="bi bi-shield-lock" style="color:var(--green)"></i> HMAC</div>
        </div>
      </div></div>`;
  }

  async function load() {
    try {
      const d = await api("/api/devices");
      document.getElementById("transport-name").textContent = `${d.transport.name} · ${d.transport.published} commandes publiées · ${d.transport.rejected} messages rejetés`;
      grid.innerHTML = d.devices.map(card).join("");
      requestAnimationFrame(() => grid.classList.add("settled"));
    } catch (e) { toast(e.message, "error"); }
  }

  /** Attend l'ACK signé du dispositif (ou le timeout). */
  async function waitAck(cmdId, key) {
    const t0 = Date.now();
    while (Date.now() - t0 < 12000) {
      await new Promise((r) => setTimeout(r, 500));
      const { command } = await api(`/api/commands/${cmdId}`);
      if (command.status === "acked") return toast("Exécution confirmée par le dispositif.", "success", SH.DEVICE_NAMES[key]);
      if (command.status === "failed") return toast("Le dispositif a signalé un échec.", "error", SH.DEVICE_NAMES[key]);
      if (command.status === "timeout") break;
    }
    toast("Aucune confirmation reçue : l'état affiché n'a pas été modifié.", "warning", "Commande non confirmée");
  }

  grid.addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn || btn.disabled) return;
    const { device, action } = btn.dataset;
    if (device === "door" && action === "open" && !confirm("Confirmer l'ouverture de la porte d'entrée ?")) return;
    waiting.add(device);
    btn.classList.add("loading");
    try {
      const { command } = await api(`/api/devices/${device}/command`, { method: "POST", body: { action } });
      toast("Commande signée envoyée, en attente d'acquittement…", "info", SH.DEVICE_NAMES[device]);
      await load();
      await waitAck(command.id, device);
    } catch (err) {
      toast(err.message, err.status === 403 ? "error" : "warning", err.status === 403 ? "Accès refusé" : "Commande refusée");
    } finally {
      waiting.delete(device);
      load();
    }
  });

  document.addEventListener("sh:refresh", load);
  load();
  setInterval(() => { if (!waiting.size) load(); }, 3000);
})();
