/* Alertes WhatsApp : canal, règles anti-spam, historique avec statut. */
(() => {
  const { api, esc, fmtDate, toast, DEVICE_NAMES } = SH;
  const $ = (id) => document.getElementById(id);
  const STATUS = { envoyee: ["Envoyée", "pill-green"], en_attente: ["En attente", "pill-blue"], echouee: ["Échouée", "pill-red"], mode_test: ["Mode test", "pill-amber"] };
  const GRAV = { faible: ["Faible", "pill-gray"], moyen: ["Moyen", "pill-amber"], critique: ["Critique", "pill-red"] };
  const PROVIDERS = { dry_run: ["Mode test", "pill-amber"], twilio: ["Twilio", "pill-green"], meta: ["WhatsApp Cloud API", "pill-green"], disabled: ["Désactivé", "pill-red"] };
  const p = (map, k) => { const [l, c] = map[k] || [k, "pill-gray"]; return `<span class="pill ${c}">${l}</span>`; };
  let rules = [], canConfigure = false, rulesShown = false;

  // Les règles ne sont redessinées qu'au premier chargement (ou après enregistrement),
  // pour ne pas effacer une saisie en cours lors du rafraîchissement automatique.
  function renderRules(d) {
      $("rules-body").innerHTML = rules.map((r) => `<tr>
        <td style="font-weight:500">${esc(r.libelle)}</td><td>${p(GRAV, r.gravite)}</td>
        <td class="text-center"><input type="checkbox" class="form-check-input" data-rule="${r.alert_type}" data-f="whatsapp" ${r.whatsapp ? "checked" : ""} ${canConfigure ? "" : "disabled"}></td>
        <td><div class="d-flex align-items-center gap-2"><input class="input-x" style="width:90px;padding:6px 10px" type="number" min="1" max="1440" data-rule="${r.alert_type}" data-f="delai_min" value="${r.delai_min}" ${canConfigure ? "" : "disabled"}><span class="text-3">min</span></div></td></tr>`).join("");
      $("p-grav").value = d.params.gravite_minimale; $("p-cap").value = d.params.max_par_heure;
      $("p-grav").disabled = $("p-cap").disabled = !canConfigure;
      $("save-rules").classList.toggle("d-none", !canConfigure);
  }

  async function load(force = false) {
    try {
      const d = await api("/api/admin/notifications");
      rules = d.rules; canConfigure = d.can_configure;
      $("provider-pill").innerHTML = p(PROVIDERS, d.provider);
      $("channel-box").innerHTML = `
        <div class="ctrl-row"><span class="text-3" style="width:140px">E-mail</span><span>${d.channels.includes("email")
            ? (d.smtp_ready ? `<span class="pill pill-green">Gmail / SMTP actif</span>` : `<span class="pill pill-amber">Boîte de dev (SMTP non configuré)</span>`)
            : `<span class="pill pill-gray">Désactivé</span>`}</span></div>
        <div class="ctrl-row"><span class="text-3" style="width:140px">Mon adresse</span><span class="mono">${esc(d.me.email)}</span>
          <span>${d.me.email_alertes ? "alertes activées" : "désactivées"}</span></div>
        <div class="ctrl-row"><span class="text-3" style="width:140px">WhatsApp</span><span>${p(PROVIDERS, d.provider)}</span></div>
        ${d.provider === "dry_run" ? `<div class="alert-x info my-2"><i class="bi bi-cone-striped"></i><div>Mode test : les messages sont préparés et
          historisés mais <strong>non envoyés</strong>. Configurez Twilio ou l'API WhatsApp Cloud dans <span class="mono">.env</span> pour un envoi réel.
          ${d.provider_error ? `<br><span style="color:var(--amber)">${esc(d.provider_error)}</span>` : ""}</div></div>` : ""}
        <div class="ctrl-row"><span class="text-3" style="width:140px">Mon numéro</span><span class="mono">${esc(d.me.telephone)}</span>
          ${d.me.telephone_verified ? `<span class="pill pill-green">vérifié</span>` : `<span class="pill pill-amber">non vérifié</span>`}</div>
        <div class="ctrl-row"><span class="text-3" style="width:140px">Mes alertes</span><span>${d.me.whatsapp_alertes ? "activées" : "désactivées (Mon compte)"}</span></div>`;
      $("rules-note").textContent = canConfigure ? "" : "Lecture seule — modifiable par un super-administrateur";
      if (!rulesShown || force) { rulesShown = true; renderRules(d); }
      $("notif-body").innerHTML = d.items.length ? d.items.map((n) => `<tr>
        <td class="text-2" style="white-space:nowrap">${fmtDate(n.ts)}</td><td style="font-weight:500">${esc(n.libelle)}</td><td>${p(GRAV, n.gravite)}</td>
        <td>${esc(DEVICE_NAMES[n.device_key] || "—")}</td><td style="max-width:340px">${esc(n.description)}</td>
        <td class="mono text-3" style="font-size:12px"><i class="bi ${n.canal === "email" ? "bi-envelope" : "bi-whatsapp"}" title="${n.canal}"></i> ${esc(n.destinataire)}${canConfigure ? `<div style="font-family:var(--font)">${esc(n.admin_email)}</div>` : ""}</td>
        <td>${p(STATUS, n.statut)}${n.erreur ? `<div class="text-3" style="font-size:11px;max-width:200px" title="${esc(n.erreur)}">${esc(n.erreur.slice(0, 60))}</div>` : ""}</td></tr>`).join("")
        : `<tr><td colspan="7"><div class="empty"><i class="bi bi-bell-slash"></i>Aucune notification pour le moment.</div></td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }

  $("save-rules").addEventListener("click", async (e) => {
    const payload = rules.map((r) => ({
      alert_type: r.alert_type,
      whatsapp: document.querySelector(`[data-rule="${r.alert_type}"][data-f="whatsapp"]`).checked,
      delai_min: parseInt(document.querySelector(`[data-rule="${r.alert_type}"][data-f="delai_min"]`).value, 10),
    }));
    await SH.withLoading(e.currentTarget, async () => {
      try {
        await api("/api/admin/notifications/rules", { method: "PUT", body: { rules: payload, params: { gravite_minimale: $("p-grav").value, max_par_heure: $("p-cap").value } } });
        toast("Règles enregistrées.", "success"); load(true);
      } catch (err) { toast(err.message, "error"); }
    });
  });
  $("test-btn").addEventListener("click", async (e) => {
    await SH.withLoading(e.currentTarget, async () => {
      try { await api("/api/admin/notifications/test", { method: "POST" }); toast("Alerte de test mise en file d'envoi.", "success"); setTimeout(load, 2500); }
      catch (err) { toast(err.message, "error"); }
    });
  });
  document.addEventListener("sh:refresh", load);
  load(); setInterval(load, 8000);
})();
