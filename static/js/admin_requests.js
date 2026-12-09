/* Examen des demandes d'administration et registre des maisons (super-administrateur). */
(() => {
  const { api, esc, fmtDate, toast } = SH;
  const $ = (id) => document.getElementById(id);
  const modal = new bootstrap.Modal($("req-modal"));
  const REQ = { en_attente: ["Vérifications en cours", "pill-blue"], a_examiner: ["À examiner", "pill-violet"],
    approuvee: ["Approuvée", "pill-green"], rejetee: ["Refusée", "pill-red"], suspendue: ["Suspendue", "pill-amber"] };
  const HOUSE = { verifiee: ["Vérifiée", "pill-green"], non_verifiee: ["Non vérifiée", "pill-gray"], suspendue: ["Suspendue", "pill-red"] };
  const pill = (map, k) => { const [l, c] = map[k] || [k, "pill-gray"]; return `<span class="pill ${c}">${l}</span>`; };
  const ok = (b) => `<i class="bi ${b ? "bi-check-circle-fill" : "bi-x-circle"}" style="color:${b ? "var(--green)" : "var(--red)"}"></i>`;
  let filter = "", current = null;

  async function loadRequests() {
    try {
      const d = await api(`/api/admin/demandes${filter ? `?statut=${filter}` : ""}`);
      $("req-body").innerHTML = d.items.length ? d.items.map((r) => `<tr>
        <td><div style="font-weight:600">${esc(r.demandeur.prenom)} ${esc(r.demandeur.nom)}</div><div class="text-3" style="font-size:12px">${esc(r.demandeur.email)}</div></td>
        <td>${r.maison ? esc(r.maison.libelle) : `<span style="color:var(--red)">Inconnue du registre</span>`}</td>
        <td class="mono text-3" style="font-size:12px">${esc(r.titre_foncier)}</td>
        <td>${r.type_demande === "proprietaire" ? "Propriétaire" : "Gestionnaire"}</td>
        <td style="white-space:nowrap" title="E-mail · Justificatif">${ok(r.demandeur.email_verified)} ${ok(!!r.document)}</td>
        <td>${pill(REQ, r.statut)}</td>
        <td class="text-end"><button class="btn-x btn-sm-x" data-open="${r.demande_id}"><i class="bi bi-search"></i> Examiner</button></td></tr>`).join("")
        : `<tr><td colspan="7"><div class="empty"><i class="bi bi-inbox"></i>Aucune demande.</div></td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }

  async function openRequest(id) {
    try {
      const { item: r } = await api(`/api/admin/demandes/${id}`);
      current = r;
      $("req-id").textContent = `n°${r.demande_id}`;
      const c = r.controles;
      const line = (b, label, warn) => `<div class="check-row"><i class="bi ${b ? "bi-check-circle-fill ok" : warn ? "bi-exclamation-circle-fill warn" : "bi-x-circle-fill bad"}"></i><div>${label}</div></div>`;
      $("req-detail").innerHTML = `
        <div class="row g-3">
          <div class="col-md-6"><div class="section-label">Demandeur</div>
            <div style="font-weight:600">${esc(r.demandeur.prenom)} ${esc(r.demandeur.nom)}</div>
            <div class="text-2">${esc(r.demandeur.email)}</div><div class="mono text-2">${esc(r.demandeur.telephone)}</div>
            <div class="text-3" style="font-size:12px">Compte : ${esc(r.demandeur.statut)} · demande du ${fmtDate(r.date_creation)}</div></div>
          <div class="col-md-6"><div class="section-label">Maison demandée</div>
            ${r.maison ? `<div style="font-weight:600">${esc(r.maison.libelle)}</div><div class="text-2">${esc(r.maison.adresse)}</div>
              <div class="text-3" style="font-size:12px">Propriétaire vérifié actuel : ${esc(r.maison.proprietaire || "aucun")}</div>` : `<div style="color:var(--red)">Titre absent du registre</div>`}
            <div class="mt-1">Titre foncier : <span class="mono" style="color:var(--cyan)">${esc(r.titre_foncier)}</span></div>
            <div>Qualité déclarée : <strong>${r.type_demande === "proprietaire" ? "Propriétaire" : "Gestionnaire autorisé"}</strong></div></div>
        </div>
        <div class="section-label mt-3">Contrôles</div>
        ${line(r.demandeur.email_verified, "Adresse e-mail vérifiée (lien)")}
        ${line(r.demandeur.telephone_verified, r.demandeur.telephone_verified ? "Numéro de téléphone confirmé par appel" : "Numéro de téléphone à confirmer par appel avant approbation", !r.demandeur.telephone_verified)}
        ${line(c.maison_au_registre, "Titre foncier présent au registre des maisons")}
        ${r.type_demande === "proprietaire"
          ? line(!c.proprietaire_deja_verifie, c.proprietaire_deja_verifie ? "La maison a déjà un autre propriétaire vérifié : incohérence à lever (transfert ?)" : "Pas de conflit avec un propriétaire existant", true)
          : line(false, r.maison?.proprietaire ? `Mandat de gestion : vérifier qu'il est signé par le propriétaire vérifié (${esc(r.maison.proprietaire)})` : "Aucun propriétaire vérifié : le mandat doit émaner du propriétaire légal", true)}
        ${line(!!r.document, "Justificatif fourni")}
        ${r.motif ? `<div class="alert-x info mt-2"><i class="bi bi-chat-left-text"></i><div>${esc(r.motif)}${r.examinee_par ? ` <span class="text-3">— ${esc(r.examinee_par)}</span>` : ""}</div></div>` : ""}
        ${r.document ? `<div class="section-label mt-3">Justificatif : ${esc(r.document.nom)}</div>
          <a class="btn-x btn-sm-x mb-2" href="/admin/demandes/${r.demande_id}/document" target="_blank" rel="noopener"><i class="bi bi-box-arrow-up-right"></i> Ouvrir dans un nouvel onglet</a>
          ${r.document.type.startsWith("image/") ? `<img src="/admin/demandes/${r.demande_id}/document" alt="Justificatif" style="max-width:100%;border-radius:10px;border:1px solid var(--border)">` : ""}` : ""}`;
      const closed = ["approuvee", "rejetee"].includes(r.statut);
      $("req-actions").classList.toggle("d-none", closed);
      $("doc-ok").checked = false; $("phone-ok").checked = false; $("transfer-ok").checked = false; $("motif").value = "";
      $("transfer-wrap").classList.toggle("d-none", !(r.type_demande === "proprietaire" && c.proprietaire_deja_verifie));
      modal.show();
    } catch (e) { toast(e.message, "error"); }
  }

  $("req-actions").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-decision]"); if (!b || !current) return;
    const decision = b.dataset.decision;
    await SH.withLoading(b, async () => {
      try {
        const r = await api(`/api/admin/demandes/${current.demande_id}/decision`, { method: "POST", body: {
          decision, motif: $("motif").value, document_verifie: $("doc-ok").checked, telephone_confirme: $("phone-ok").checked, transfert_propriete: $("transfer-ok").checked } });
        toast(`Demande ${REQ[r.statut][0].toLowerCase()}.`, "success"); modal.hide(); loadRequests(); loadHouses();
      } catch (err) { toast(err.message, "error"); }
    });
  });

  async function loadHouses() {
    try {
      const d = await api("/api/admin/maisons");
      $("house-body").innerHTML = d.items.map((h) => `<tr>
        <td><div style="font-weight:600">${esc(h.libelle)}</div><div class="text-3" style="font-size:12px">${esc(h.adresse)}</div></td>
        <td class="mono text-3" style="font-size:12px">${esc(h.titre_masque)}</td><td>${esc(h.proprietaire || "—")}</td>
        <td>${h.nb_admins}</td><td>${h.nb_users}</td><td>${h.nb_devices ? `<span class="pill pill-green no-dot"><i class="bi bi-cpu"></i> ESP32</span>` : "—"}</td>
        <td>${pill(HOUSE, h.statut_verification)}</td>
        <td class="text-end" style="white-space:nowrap">${!h.nb_devices && h.statut_verification === "verifiee"
          ? `<button class="btn-x btn-sm-x" data-esp="${h.maison_id}" title="Rattacher l'ESP32 à cette maison"><i class="bi bi-cpu"></i> Rattacher l'ESP32</button> ` : ""}${h.statut_verification === "suspendue"
          ? `<button class="btn-x btn-sm-x" data-house="${h.maison_id}" data-st="${h.proprietaire ? "verifiee" : "non_verifiee"}">Réactiver</button>`
          : `<button class="btn-x btn-sm-x btn-danger-x" data-house="${h.maison_id}" data-st="suspendue">Suspendre</button>`}</td></tr>`).join("");
    } catch (e) { toast(e.message, "error"); }
  }

  $("house-body").addEventListener("click", async (e) => {
    const esp = e.target.closest("[data-esp]");
    if (esp) {
      if (!confirm("Rattacher l'ESP32 et tous ses dispositifs à cette maison ? La maison actuelle n'y aura plus accès.")) return;
      try { await api(`/api/admin/maisons/${esp.dataset.esp}`, { method: "PUT", body: { esp32: true } }); toast("ESP32 rattaché à la maison.", "success"); loadHouses(); }
      catch (err) { toast(err.message, "error"); }
      return;
    }
    const b = e.target.closest("[data-house]"); if (!b) return;
    if (b.dataset.st === "suspendue" && !confirm("Suspendre cette maison ? Ses administrateurs et utilisateurs perdront l'accès.")) return;
    try { await api(`/api/admin/maisons/${b.dataset.house}`, { method: "PUT", body: { statut: b.dataset.st } }); toast("Statut mis à jour.", "success"); loadHouses(); }
    catch (err) { toast(err.message, "error"); }
  });
  $("house-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("/api/admin/maisons", { method: "POST", body: { libelle: f.libelle.value, adresse: f.adresse.value, titre_foncier: f.titre_foncier.value } });
      toast("Maison ajoutée au registre.", "success"); f.reset(); loadHouses();
    } catch (err) { toast(err.message, "error"); }
  });
  $("req-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    filter = b.dataset.s; document.querySelectorAll("#req-tabs button").forEach((x) => x.classList.toggle("active", x === b)); loadRequests();
  });
  $("req-body").addEventListener("click", (e) => { const b = e.target.closest("[data-open]"); if (b) openRequest(b.dataset.open); });
  document.addEventListener("sh:refresh", () => { loadRequests(); loadHouses(); });
  loadRequests(); loadHouses();
})();
