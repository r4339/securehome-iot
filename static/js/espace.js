/* Espace personnel : informations du compte, maisons, mot de passe, nouvelle demande. */
(() => {
  const { api, esc, fmtDate, toast } = SH;
  const $ = (id) => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const yes = (b, txt) => b ? `<span class="pill pill-green">${txt || "Vérifié"}</span>` : `<span class="pill pill-amber">Non vérifié</span>`;
  const REQ = { en_attente: ["En attente de vérifications", "pill-blue"], a_examiner: ["À examiner", "pill-violet"],
    approuvee: ["Approuvée", "pill-green"], rejetee: ["Refusée", "pill-red"], suspendue: ["Suspendue", "pill-amber"] };

  async function load() {
    try {
      const { user: u } = await api("/api/me");
      const row = (k, v) => `<div class="ctrl-row"><span class="text-3" style="width:130px">${k}</span><span class="flex-fill">${v}</span></div>`;
      $("me-box").innerHTML =
        row("Prénom", esc(u.prenom)) + row("Nom", esc(u.nom)) +
        row("E-mail", `${esc(u.email)} ${yes(u.email_verified)}`) +
        row("Téléphone", u.telephone ? `<span class="mono">${esc(u.telephone)}</span> ${u.role === "admin" ? yes(u.telephone_verified) : ""}` : `<span class="text-3">non renseigné</span>`) +
        row("Rôle", `<span class="pill ${u.role === "admin" ? "pill-violet" : "pill-blue"} no-dot">${esc(u.role_label)}</span>`) +
        (u.role === "admin" ? row("Alertes par e-mail", `<label class="check-x mb-0"><input type="checkbox" class="alert-toggle" data-canal="email" ${u.email_alertes ? "checked" : ""} ${u.email_verified ? "" : "disabled"}> recevoir les alertes importantes</label>`)
          + row("Alertes WhatsApp", `<label class="check-x mb-0"><input type="checkbox" class="alert-toggle" data-canal="whatsapp" ${u.whatsapp_alertes ? "checked" : ""} ${u.telephone_verified ? "" : "disabled"}> recevoir les alertes importantes</label>`) : "") +
        row("Compte créé", fmtDate(u.date_creation)) + row("Dernière connexion", fmtDate(u.last_login)) +
        `<div class="text-3 mt-2" style="font-size:11.5px">${u.permissions.length} permissions accordées par votre rôle, vérifiées par le serveur à chaque requête.</div>`;
      document.querySelectorAll(".alert-toggle").forEach((el) => el.addEventListener("change", async (e) => {
        try { await api("/api/me/whatsapp", { method: "PUT", body: { enabled: e.target.checked, canal: e.target.dataset.canal } }); toast("Préférence enregistrée.", "success"); }
        catch (err) { toast(err.message, "error"); e.target.checked = !e.target.checked; }
      }));
      $("houses-box").innerHTML = u.maisons.length ? u.maisons.map((m) => `
        <div class="ctrl-row"><i class="bi bi-house" style="color:var(--cyan);font-size:18px"></i>
          <div class="flex-fill"><div style="font-weight:600">${esc(m.libelle)}</div><div class="text-3" style="font-size:12px">${esc(m.adresse)}</div></div>
          ${u.role === "admin" ? `<span class="mono text-3" style="font-size:12px" title="Titre foncier (masqué)">${esc(m.titre_masque)}</span>` : ""}</div>`).join("")
        : `<div class="empty"><i class="bi bi-house-x"></i>Aucune maison accessible pour le moment.${u.role === "user" ? "<br>Un administrateur doit vous attribuer une maison." : ""}</div>`;
    } catch (e) { toast(e.message, "error"); }
    if ($("my-requests")) {
      try {
        const d = await api("/api/admin/overview");
        $("my-requests").innerHTML = d.my_requests.length ? `<div class="section-label">Mes demandes</div>` + d.my_requests.map((r) => {
          const [l, c] = REQ[r.statut] || [r.statut, "pill-gray"];
          return `<div class="ctrl-row"><span class="flex-fill">${esc(r.libelle || "Maison inconnue du registre")} · <span class="text-3">${r.type_demande}</span>
            ${r.motif ? `<div class="text-3" style="font-size:11.5px">${esc(r.motif)}</div>` : ""}</span><span class="pill ${c}">${l}</span></div>`;
        }).join("") : "";
      } catch { /* ignore */ }
    }
  }

  $("pw-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("/api/me/password", { method: "PUT", body: { current: f.current.value, new: f.password.value, confirm: f.password2.value } });
      toast("Mot de passe modifié.", "success"); f.reset();
    } catch (err) { toast(err.message, "error"); }
    f.querySelector("button").classList.remove("loading"); f.querySelector("button").disabled = false;
  });

  $("house-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button");
    await SH.withLoading(btn, async () => {
      // Envoi multipart (justificatif) : jeton CSRF dans l'en-tête
      const res = await fetch("/api/me/demandes", { method: "POST", body: new FormData(f), headers: { "X-CSRF-Token": csrf }, credentials: "same-origin" });
      const d = await res.json().catch(() => ({}));
      if (!res.ok || !d.ok) return toast(d.error || `Erreur ${res.status}`, "error");
      toast(d.statut === "a_examiner" ? "Demande transmise au vérificateur." : `Demande enregistrée (statut : ${d.statut}).`, d.statut === "rejetee" ? "warning" : "success");
      f.reset(); load();
    });
  });

  load();
})();
