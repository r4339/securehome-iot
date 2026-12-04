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
      const online = d.devices.filter((x) => x.online).length;
      const p = document.getElementById("gw-pill");
      p.className = `pill ${online ? "pill-green live" : "pill-red"}`;
      p.textContent = `${online}/${d.devices.length} en ligne`;
      document.getElementById("gw-transport").textContent = d.transport.name;
    } catch { /* ignore */ }
  }

  if (role) {
    pollNotifications(); setInterval(pollNotifications, 5000);
    refreshGateway(); setInterval(refreshGateway, 10000);
  }

  return { api, esc, toast, fmtDate, fmtTime, relTime, pill, withLoading, role, username, DEVICE_NAMES, CATEGORY, RESULT, SEVERITY };
})();
