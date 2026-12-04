/* ==========================================================================
   SecureHome — utilitaires communs (API, notifications, formatage, UI)
   Aucun script inline : compatible avec la Content-Security-Policy stricte.
   ========================================================================== */
const SH = (() => {
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const role = document.body.dataset.role;
  const username = document.body.dataset.username;

  /** Appel API JSON : ajoute le jeton CSRF, gère l'expiration de session. */
  async function api(url, { method = "GET", body } = {}) {
    const opts = { method, headers: { "Accept": "application/json" }, credentials: "same-origin" };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    if (method !== "GET") opts.headers["X-CSRF-Token"] = csrf;
    let res;
    try { res = await fetch(url, opts); }
    catch { throw new Error("Serveur injoignable. Vérifiez votre connexion."); }
    if (res.status === 401) { window.location.href = "/login?expired=1"; throw new Error("Session expirée"); }
    const data = await res.json().catch(() => ({ ok: false, error: "Réponse invalide du serveur." }));
    if (!res.ok || data.ok === false) { const e = new Error(data.error || `Erreur ${res.status}`); e.status = res.status; throw e; }
    return data;
  }

  /** Échappement HTML systématique de toute donnée injectée dans le DOM (anti-XSS). */
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const fmtDate = (iso) => iso ? new Date(iso).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
  const fmtTime = (iso) => iso ? new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
  function relTime(iso) {
    if (!iso) return "jamais";
    const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 5) return "à l'instant";
    if (s < 60) return `il y a ${s} s`;
    if (s < 3600) return `il y a ${Math.floor(s / 60)} min`;
    if (s < 86400) return `il y a ${Math.floor(s / 3600)} h`;
    return `il y a ${Math.floor(s / 86400)} j`;
  }

  const DEVICE_NAMES = { led: "LED salon", led2: "LED chambre", lcd: "LCD", door: "Porte", dht11: "DHT11", pir: "PIR", buzzer: "Buzzer", servo: "Servo" };
  const CATEGORY = {
    auth: ["Authentification", "bi-person-lock", "tint-violet"], command: ["Commande", "bi-terminal", "tint-blue"],
    security: ["Sécurité", "bi-shield-exclamation", "tint-red"], sensor: ["Capteur", "bi-broadcast", "tint-cyan"],
    system: ["Système", "bi-gear", "tint-amber"], admin: ["Administration", "bi-person-gear", "tint-violet"],
  };
  const RESULT = { authorized: ["Autorisé", "pill-green"], denied: ["Refusé", "pill-red"], info: ["Info", "pill-blue"] };
  const SEVERITY = { normal: ["Normal", "pill-green"], suspect: ["Suspect", "pill-amber"], denied: ["Refusé", "pill-red"] };

  const pill = (map, key) => { const [l, c] = map[key] || [key, "pill-gray"]; return `<span class="pill ${c}">${esc(l)}</span>`; };

  /** Notifications toast */
  function toast(message, type = "info", title) {
    const icons = { success: "bi-check-circle-fill", error: "bi-x-octagon-fill", warning: "bi-exclamation-triangle-fill", info: "bi-info-circle-fill" };
    const el = document.createElement("div");
    el.className = `toast-x ${type}`;
    el.innerHTML = `<i class="bi ${icons[type]} ic"></i><div>${title ? `<div style="font-weight:600">${esc(title)}</div>` : ""}<div class="text-2">${esc(message)}</div></div>`;
    document.getElementById("toast-stack")?.appendChild(el);
    setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, 4800);
  }

  /** Bouton en état de chargement pendant une action */
  async function withLoading(btn, fn) {
    btn?.classList.add("loading"); if (btn) btn.disabled = true;
    try { return await fn(); } finally { btn?.classList.remove("loading"); if (btn) btn.disabled = false; }
  }

  // ---------------------------------------------------------------- Chart.js
  if (window.Chart) {
    Chart.defaults.color = "#9aa6cc";
    Chart.defaults.font.family = "Inter, system-ui, sans-serif";
    Chart.defaults.borderColor = "rgba(120,150,255,0.08)";
    Chart.defaults.plugins.tooltip.backgroundColor = "rgba(13,20,45,0.96)";
    Chart.defaults.plugins.tooltip.borderColor = "rgba(120,150,255,0.25)";
    Chart.defaults.plugins.tooltip.borderWidth = 1;
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 10;
  }

  // ------------------------------------------------------ Barre latérale mobile
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  document.getElementById("sidebar-toggle")?.addEventListener("click", () => { sidebar.classList.add("open"); backdrop.classList.add("show"); });
  backdrop?.addEventListener("click", () => { sidebar.classList.remove("open"); backdrop.classList.remove("show"); });

  // ------------------------------------------------------ Bouton d'actualisation
  document.getElementById("refresh-btn")?.addEventListener("click", (e) => {
    const i = e.currentTarget.querySelector("i");
    i.classList.remove("refresh-spin"); void i.offsetWidth; i.classList.add("refresh-spin");
    document.dispatchEvent(new CustomEvent("sh:refresh"));
    refreshGateway();
  });

  // ------------------------------------------------------ Notifications temps réel
  let lastId = Number(sessionStorage.getItem("sh-last-notif") || 0);
  let unread = [];
  let firstPoll = !lastId;
  function renderNotifs() {
    const list = document.getElementById("notif-list");
    const count = document.getElementById("notif-count");
    if (!list) return;
    count.textContent = unread.length > 9 ? "9+" : unread.length;
    count.classList.toggle("d-none", unread.length === 0);
    if (!unread.length) { list.innerHTML = `<div class="empty"><i class="bi bi-bell-slash"></i>Aucune notification</div>`; return; }
    list.innerHTML = unread.map((n) => {
      const [, icon, tint] = CATEGORY[n.category] || ["", "bi-info", "tint-blue"];
      return `<div class="notif"><div class="feed"><div class="ic ${tint}"><i class="bi ${icon}"></i></div></div>
        <div class="flex-fill"><div style="font-weight:500">${esc(n.action)}</div>
        <div class="text-3" style="font-size:11.5px">${esc(n.username || "système")} · ${esc(DEVICE_NAMES[n.device_key] || "")} · ${relTime(n.ts)}</div></div>
        ${pill(SEVERITY, n.severity)}</div>`;
    }).join("");
  }
  async function pollNotifications() {
    try {
      const d = await api(`/api/notifications?after=${lastId}`);
      if (!firstPoll) {
        const fresh = d.items.filter((n) => n.username !== username || n.severity !== "normal");
        fresh.slice(0, 3).reverse().forEach((n) => {
          if (n.severity === "denied") toast(n.action, "error", "Accès refusé");
          else if (n.severity === "suspect") toast(n.action, "warning", "Alerte de sécurité");
        });
        unread = [...d.items, ...unread].slice(0, 25);
      }
      firstPoll = false;
      lastId = d.last_id;
      sessionStorage.setItem("sh-last-notif", lastId);
      renderNotifs();
    } catch { /* silencieux : réessai au prochain cycle */ }
  }
  document.getElementById("notif-clear")?.addEventListener("click", () => { unread = []; renderNotifs(); });

  // ------------------------------------------------------ Statut passerelle
  async function refreshGateway() {
    try {
      const d = await api("/api/devices");
      syncAlarm(d.devices);
      const online = d.devices.filter((x) => x.online).length;
      const p = document.getElementById("gw-pill");
      p.className = `pill ${online ? "pill-green live" : "pill-red"}`;
      p.textContent = `${online}/${d.devices.length} en ligne`;
      document.getElementById("gw-transport").textContent = d.transport.name;
    } catch { /* ignore */ }
  }

  // ------------------------------------------------------ Sirène d'alarme (son)
  /*
   * Le buzzer physique de l'ESP32 émet son propre son. Dans le navigateur, on
   * reproduit une sirène avec la Web Audio API dès que l'état CONFIRMÉ du buzzer
   * est "alarme active". Les navigateurs bloquent le son tant que l'utilisateur
   * n'a pas interagi avec la page : le premier clic (n'importe où) le débloque.
   */
  const siren = (() => {
    let ctx = null, nodes = null, wanted = false;
    let muted = localStorage.getItem("sh-sound") === "off";
    const btn = document.getElementById("sound-btn");

    function ensureCtx() {
      if (!ctx) { const AC = window.AudioContext || window.webkitAudioContext; if (!AC) return null; ctx = new AC(); }
      if (ctx.state === "suspended") ctx.resume().catch(() => {});
      return ctx;
    }
    function startTone() {
      const c = ensureCtx(); if (!c || nodes) return;
      // Deux oscillateurs balayés par un LFO : son de sirène « deux tons »
      const gain = c.createGain(); gain.gain.value = 0;
      gain.gain.linearRampToValueAtTime(0.12, c.currentTime + 0.15);
      const osc = c.createOscillator(); osc.type = "sawtooth"; osc.frequency.value = 880;
      const osc2 = c.createOscillator(); osc2.type = "square"; osc2.frequency.value = 880;
      const lfo = c.createOscillator(); lfo.type = "square"; lfo.frequency.value = 2.2;   // alternance 2,2 Hz
      const lfoGain = c.createGain(); lfoGain.gain.value = 260;
      lfo.connect(lfoGain); lfoGain.connect(osc.frequency); lfoGain.connect(osc2.frequency);
      const filter = c.createBiquadFilter(); filter.type = "lowpass"; filter.frequency.value = 2400;
      osc.connect(filter); osc2.connect(filter); filter.connect(gain); gain.connect(c.destination);
      [osc, osc2, lfo].forEach((o) => o.start());
      nodes = { gain, osc, osc2, lfo };
    }
    function stopTone() {
      if (!nodes || !ctx) return;
      const n = nodes; nodes = null;
      n.gain.gain.cancelScheduledValues(ctx.currentTime);
      n.gain.gain.linearRampToValueAtTime(0, ctx.currentTime + 0.15);
      setTimeout(() => [n.osc, n.osc2, n.lfo].forEach((o) => { try { o.stop(); } catch { /* déjà arrêté */ } }), 250);
    }
    function apply() {
      if (wanted && !muted) startTone(); else stopTone();
      if (btn) {
        btn.innerHTML = `<i class="bi ${muted ? "bi-volume-mute" : wanted ? "bi-volume-up-fill" : "bi-volume-up"}"></i>`;
        btn.classList.toggle("alarm-on", wanted && !muted);
        btn.title = muted ? "Son de l'alarme coupé (cliquer pour réactiver)" : "Son de l'alarme activé (cliquer pour couper)";
      }
    }
    let warned = false;
    function set(active) {
      if (active && !wanted && !muted && (!ctx || ctx.state !== "running") && !warned) {
        warned = true;
        toast("Cliquez n'importe où sur la page pour autoriser le son de la sirène.", "warning", "Alarme active");
      }
      wanted = !!active; apply();
    }
    // Premier geste de l'utilisateur → déblocage de l'audio
    ["pointerdown", "keydown"].forEach((ev) => document.addEventListener(ev, () => { if (ensureCtx() && wanted) apply(); }, { passive: true }));
    btn?.addEventListener("click", () => { muted = !muted; localStorage.setItem("sh-sound", muted ? "off" : "on"); ensureCtx(); apply(); });
    apply();
    return { set };
  })();

  /** Met à jour la sirène à partir de la liste des dispositifs (état confirmé). */
  function syncAlarm(devices) {
    const buz = (devices || []).find((d) => d.key === "buzzer");
    siren.set(!!(buz && buz.online && buz.state && buz.state.alarm === "on"));
  }

  if (role) {
    pollNotifications(); setInterval(pollNotifications, 5000);
    refreshGateway(); setInterval(refreshGateway, 3000);
  }

  return { syncAlarm, api, esc, toast, fmtDate, fmtTime, relTime, pill, withLoading, role, username, DEVICE_NAMES, CATEGORY, RESULT, SEVERITY };
})();
