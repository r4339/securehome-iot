/* Centre de sécurité : posture, accès, alertes, MQTT, protection, démo. */
(() => {
  const { api, esc, fmtDate, fmtTime, relTime, pill, toast, DEVICE_NAMES, SEVERITY } = SH;
  const $ = (id) => document.getElementById(id);
  let accessChart, sevChart;

  const STATUS = { acked: ["Confirmée", "pill-green"], pending: ["En attente", "pill-blue"], timeout: ["Non confirmée", "pill-amber"], failed: ["Échec", "pill-red"] };
  const ACTIONS = { on: "ON / Activer", off: "OFF / Couper", open: "Ouvrir", close: "Fermer", arm: "Armer", disarm: "Désarmer" };
  const check = (ok, text, sub, warn) => `<div class="check-row"><i class="bi ${ok ? "bi-check-circle-fill ok" : warn ? "bi-exclamation-circle-fill warn" : "bi-x-circle-fill bad"}"></i>
    <div class="flex-fill">${text}${sub ? `<div class="text-3" style="font-size:11.5px">${sub}</div>` : ""}</div></div>`;

  function render(d) {
    // Score
    const p = d.posture;
    $("score-num").textContent = p.score;
    $("score-arc").style.strokeDashoffset = `${427 * (1 - p.score / 100)}px`;
    const cls = { secure: "pill-green", warning: "pill-amber", critical: "pill-red" }[p.level];
    $("score-pill").innerHTML = `<span class="pill ${cls}" style="font-size:13px;padding:6px 14px">${esc(p.label)}</span>`;
    $("score-factors").innerHTML = p.factors.length
      ? p.factors.map((f) => `<li class="py-1 text-2"><i class="bi bi-dot" style="color:var(--amber)"></i>${esc(f)}</li>`).join("")
      : `<li class="text-2 text-center"><i class="bi bi-check2-circle" style="color:var(--green)"></i> Aucun facteur de risque détecté</li>`;

    // Tentatives
    $("att-ok").textContent = d.attempts_stats.success;
    $("att-ko").textContent = d.attempts_stats.failed;
    $("att-ip").textContent = d.attempts_stats.ips;

    // Histogramme horaire
    const labels = [], ok = [], ko = [];
    for (let i = 11; i >= 0; i--) {
      const h = new Date(Date.now() - i * 3600e3);
      const key = h.toISOString().slice(0, 13);
      const row = d.hourly.find((x) => x.h === key) || { a: 0, d: 0 };
      labels.push(h.toLocaleTimeString("fr-FR", { hour: "2-digit" }) + "h");
      ok.push(row.a); ko.push(row.d);
    }
    if (!accessChart) {
      accessChart = new Chart($("access-chart"), {
        type: "bar",
        data: { labels, datasets: [
          { label: "Autorisés", data: ok, backgroundColor: "rgba(34,197,139,.75)", borderRadius: 6, maxBarThickness: 18 },
          { label: "Refusés", data: ko, backgroundColor: "rgba(240,80,110,.8)", borderRadius: 6, maxBarThickness: 18 }] },
        options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } },
          scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } } } },
      });
    } else { accessChart.data.labels = labels; accessChart.data.datasets[0].data = ok; accessChart.data.datasets[1].data = ko; accessChart.update("none"); }

    // Répartition par niveau
    const sev = [d.severity_stats.normal || 0, d.severity_stats.suspect || 0, d.severity_stats.denied || 0];
    if (!sevChart) {
      sevChart = new Chart($("severity-chart"), {
        type: "doughnut",
        data: { labels: ["Normal", "Suspect", "Refusé"], datasets: [{ data: sev, backgroundColor: ["#22c58b", "#f5b841", "#f0506e"], borderColor: "#0f1733", borderWidth: 4, hoverOffset: 6 }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "68%", plugins: { legend: { position: "right", labels: { usePointStyle: true, pointStyle: "circle" } } } },
      });
    } else { sevChart.data.datasets[0].data = sev; sevChart.update("none"); }

    // Authentification
    const a = d.auth;
    const locked = a.accounts.filter((x) => x.locked);
    $("auth-checks").innerHTML =
      check(true, "Mots de passe hachés", a.method) +
      check(true, "Contrôle d'accès basé sur les rôles (RBAC)", "Vérifié côté serveur sur chaque route") +
      check(true, "Protection CSRF + cookies HttpOnly / SameSite=Strict", `Expiration après ${a.idle_timeout_min} min d'inactivité`) +
      check(true, "Verrouillage anti-force brute", a.lockout) +
      check(!locked.length, locked.length ? `${locked.length} compte(s) verrouillé(s)` : "Aucun compte verrouillé",
        locked.map((x) => esc(x.username)).join(", "), true);

    // MQTT
    const m = d.mqtt;
    $("mqtt-pill").innerHTML = m.connected ? `<span class="pill pill-green live">${m.simulation ? "Simulé" : "Connecté"}</span>` : `<span class="pill pill-red">Déconnecté</span>`;
    $("mqtt-info").innerHTML =
      check(m.connected, `Transport : <strong>${esc(m.name)}</strong>`, m.simulation ? "ESP32 virtuel en attendant le matériel" : "Broker Mosquitto") +
      check(m.tls, m.tls ? "Chiffrement TLS actif" : "TLS : actif uniquement avec le broker réel", m.simulation ? "Non applicable en simulation (in-process)" : "Port 8883", true) +
      check(m.signed, "Messages signés HMAC-SHA256 + nonce + horodatage", "Intégrité, authenticité, anti-rejeu") +
      `<div class="row g-2 mt-2 text-center">
        <div class="col-4"><div class="device-meta d-block"><div><span>Publiés</span><strong>${m.published}</strong></div></div></div>
        <div class="col-4"><div class="device-meta d-block"><div><span>Reçus</span><strong>${m.received}</strong></div></div></div>
        <div class="col-4"><div class="device-meta d-block"><div><span>Rejetés</span><strong style="color:${m.rejected ? "var(--red)" : "inherit"}">${m.rejected}</strong></div></div></div></div>
      <div class="text-3 mt-2" style="font-size:11.5px">Dernier message : ${relTime(m.last_message)}</div>`;

    // Protection
    $("protection-body").innerHTML = d.protection.map((x) => `<tr>
      <td><div style="font-weight:500">${esc(x.name)}</div>${x.simulated ? `<span class="text-3" style="font-size:11px">simulé</span>` : ""}</td>
      <td>${x.online ? `<span class="pill pill-green">OK</span>` : `<span class="pill pill-red">Perdu</span>`}</td>
      <td><span class="pill pill-violet no-dot"><i class="bi bi-key"></i> HMAC</span></td>
      <td class="text-2" style="font-size:12px">${esc(x.acl)}</td></tr>`).join("");

    // Alertes
    $("alert-count").textContent = d.alerts.length;
    $("alerts-body").innerHTML = d.alerts.length ? d.alerts.map((e) => `<tr class="sev-${e.severity}">
      <td class="text-2" style="white-space:nowrap">${fmtDate(e.ts)}</td><td>${pill(SEVERITY, e.severity)}</td>
      <td style="font-weight:500">${esc(e.action)}</td><td>${esc(e.username || "—")}</td>
      <td>${esc(DEVICE_NAMES[e.device_key] || "—")}</td><td class="mono text-3" style="font-size:12px">${esc(e.ip || "—")}</td>
      <td class="text-end"><button class="btn-x btn-sm-x" data-ack="${e.id}" title="Marquer comme traitée"><i class="bi bi-check2"></i></button></td></tr>`).join("")
      : `<tr><td colspan="7"><div class="empty"><i class="bi bi-shield-check" style="color:var(--green)"></i>Aucune alerte en attente</div></td></tr>`;

    $("attempts-body").innerHTML = d.attempts.length ? d.attempts.map((t) => `<tr class="${t.success ? "" : "sev-denied"}">
      <td class="text-2">${fmtDate(t.ts)}</td><td style="font-weight:500">${esc(t.username || "—")}</td>
      <td class="mono text-3" style="font-size:12px">${esc(t.ip)}</td>
      <td>${t.success ? `<span class="pill pill-green">Autorisée</span>` : `<span class="pill pill-red" title="${esc(t.reason)}">Refusée</span> <span class="text-3" style="font-size:11px">${esc(t.reason)}</span>`}</td></tr>`).join("")
      : `<tr><td colspan="4"><div class="empty">Aucune tentative</div></td></tr>`;

    $("commands-body").innerHTML = d.commands.length ? d.commands.map((c) => `<tr>
      <td class="text-2">${fmtTime(c.ts)}</td><td>${esc(c.username)}</td><td>${esc(DEVICE_NAMES[c.device_key] || c.device_key)}</td>
      <td>${esc(ACTIONS[c.action] || c.action)}</td><td>${pill(STATUS, c.status)}</td></tr>`).join("")
      : `<tr><td colspan="5"><div class="empty">Aucune commande</div></td></tr>`;

    // Liaisons simulées
    const links = $("sim-links");
    if (links) links.innerHTML = Object.entries(d.sim_links).map(([k, up]) =>
      `<button class="btn-x btn-sm-x ${up ? "" : "btn-danger-x"}" data-link="${k}" data-up="${!up}">
        <i class="bi ${up ? "bi-wifi" : "bi-wifi-off"}"></i> ${esc(DEVICE_NAMES[k])} : ${up ? "liaison OK" : "coupée"}</button>`).join("");
  }

  async function load() {
    try { render(await api("/api/security")); } catch (e) { toast(e.message, "error"); }
  }

  document.addEventListener("click", async (e) => {
    const ackBtn = e.target.closest("[data-ack]");
    const linkBtn = e.target.closest("[data-link]");
    try {
      if (ackBtn) { await api(`/api/alerts/${ackBtn.dataset.ack}/ack`, { method: "POST" }); load(); }
      if (linkBtn) {
        const up = linkBtn.dataset.up === "true";
        await api("/api/simulation/link", { method: "POST", body: { device: linkBtn.dataset.link, online: up } });
        toast(up ? "Liaison rétablie — le dispositif redeviendra « connecté » au prochain heartbeat."
                 : "Liaison coupée — le dispositif passera « hors ligne » après 30 s sans heartbeat.", "info", "Simulation");
        load();
      }
    } catch (err) { toast(err.message, "error"); }
  });
  $("ack-all").addEventListener("click", async (e) => {
    await SH.withLoading(e.currentTarget, async () => {
      const r = await api("/api/alerts/ack-all", { method: "POST" });
      toast(`${r.count} alerte(s) marquée(s) comme traitée(s).`, "success"); load();
    }).catch((err) => toast(err.message, "error"));
  });
  $("forge-btn")?.addEventListener("click", async (e) => {
    await SH.withLoading(e.currentTarget, async () => {
      await api("/api/simulation/forge", { method: "POST" });
      toast("Message falsifié injecté : vérifiez qu'il a été rejeté dans les alertes.", "warning", "Attaque simulée");
      setTimeout(load, 300);
    }).catch((err) => toast(err.message, "error"));
  });

  document.addEventListener("sh:refresh", load);
  load(); setInterval(load, 6000);
})();
