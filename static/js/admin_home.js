/* Accueil de l'espace administration. */
(() => {
  const { api, esc, toast } = SH;
  const $ = (id) => document.getElementById(id);
  const PROVIDERS = { dry_run: "Mode test (aucun envoi réel)", twilio: "Twilio WhatsApp", meta: "WhatsApp Cloud API", disabled: "Désactivé" };

  async function load() {
    try {
      const d = await api("/api/admin/overview");
      $("k-users").textContent = d.pending_users;
      $("k-alerts").innerHTML = `<span style="color:${d.alerts_24h ? "var(--red)" : "inherit"}">${d.alerts_24h}</span>`;
      const n = d.notifications_24h;
      $("k-notifs").textContent = Object.values(n).reduce((a, b) => a + b, 0);
      $("k-provider").textContent = PROVIDERS[d.whatsapp_provider] + (n.echouee ? ` · ${n.echouee} échec(s)` : "");
      if ($("k-requests")) $("k-requests").textContent = d.requests_to_review;
      $("houses").innerHTML = d.houses.length ? d.houses.map((h) => `
        <div class="ctrl-row"><i class="bi bi-house-check" style="color:var(--green);font-size:20px"></i>
          <div class="flex-fill"><div style="font-weight:600">${esc(h.libelle)}</div><div class="text-3" style="font-size:12px">${esc(h.adresse)}</div></div>
          <span class="mono text-3" style="font-size:12px">${esc(h.titre_masque)}</span>
          <span class="pill ${h.type === "proprietaire" ? "pill-violet" : "pill-blue"} no-dot">${h.type === "proprietaire" ? "Propriétaire" : "Gestionnaire"}</span></div>`).join("")
        : `<div class="empty"><i class="bi bi-house-x"></i>Aucune maison autorisée. Faites une demande depuis « Mon compte ».</div>`;
    } catch (e) { toast(e.message, "error"); }
  }
  document.addEventListener("sh:refresh", load);
  load(); setInterval(load, 15000);
})();
