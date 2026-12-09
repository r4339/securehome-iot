/* Gestion des comptes : utilisateurs standards (admin) et administrateurs (super-admin). */
(() => {
  const { api, esc, fmtDate, toast } = SH;
  const $ = (id) => document.getElementById(id);
  const modal = new bootstrap.Modal($("user-modal"));
  const form = $("user-form");
  let users = [], houses = [];

  const STATUT = { actif: ["Actif", "pill-green"], en_attente: ["En attente", "pill-amber"], suspendu: ["Suspendu", "pill-gray"], refuse: ["Refusé", "pill-red"] };
  const pillS = (s) => { const [l, c] = STATUT[s] || [s, "pill-gray"]; return `<span class="pill ${c}">${l}</span>`; };
  const PERM_LABELS = {
    "dashboard:view": "Tableau de bord", "devices:view": "Voir les dispositifs", "devices:control:led": "Piloter la LED du salon",
    "devices:control:led2": "Piloter la LED de la chambre", "devices:control:door": "Ouvrir / fermer la porte",
    "devices:control:buzzer": "Piloter l'alarme", "logs:view": "Voir son historique", "account:self": "Ses propres informations",
    "system:refresh": "Actualiser", "security:view": "Centre de sécurité et alertes", "logs:view_all": "Tout le journal",
    "users:manage": "Gérer les utilisateurs de ses maisons", "notifications:view": "Historique des alertes e-mail",
    "alerts:receive": "Recevoir les alertes par e-mail", "houses:request": "Demander une autre maison",
    "admins:manage": "Gérer les administrateurs", "requests:review": "Vérifier les demandes (propriété)",
    "houses:manage": "Registre des maisons", "alerts:configure": "Configurer les règles d'alerte",
  };

  async function loadUsers() {
    try {
      const d = await api("/api/users");
      users = d.users; houses = d.houses;
      const pending = users.filter((u) => u.statut === "en_attente").length;
      $("pending-count").textContent = pending; $("pending-count").classList.toggle("d-none", !pending);
      const houseOpts = (sel) => houses.map((h) => `<option value="${h.maison_id}" ${h.maison_id === sel ? "selected" : ""}>${esc(h.libelle)}</option>`).join("");
      $("users-body").innerHTML = users.length ? users.map((u) => `<tr>
        <td><div class="d-flex align-items-center gap-3"><span class="avatar">${esc(u.prenom[0])}${esc(u.nom[0])}</span>
          <div><div style="font-weight:600">${esc(u.full_name)}</div><div class="text-3" style="font-size:12px">${esc(u.email)}
          ${u.email_verified ? `<i class="bi bi-patch-check-fill" style="color:var(--green)" title="E-mail vérifié"></i>` : `<span class="pill pill-amber no-dot" style="font-size:10px">e-mail non vérifié</span>`}</div></div></div></td>
        <td>${u.statut === "en_attente" ? (houses.length ? `<select class="select-x" style="padding:6px 30px 6px 10px;font-size:12.5px" data-house-for="${u.id}">${houseOpts(u.maison_id)}</select>` : "—") : esc(u.maison || "—")}</td>
        <td>${u.locked ? `<span class="pill pill-amber">Verrouillé</span>` : pillS(u.statut)}</td>
        <td class="text-2 hide-sm">${u.last_login ? fmtDate(u.last_login) : "Jamais"}</td>
        <td class="text-end" style="white-space:nowrap">
          ${u.statut === "en_attente" ? `<button class="btn-x btn-sm-x btn-primary-x" data-act="approve" data-id="${u.id}" ${u.email_verified ? "" : "disabled title=\"L'utilisateur doit d'abord vérifier son e-mail\""}><i class="bi bi-check2"></i> Valider</button>
            <button class="btn-x btn-sm-x" data-act="reject" data-id="${u.id}" title="Refuser"><i class="bi bi-x"></i></button>` : ""}
          ${u.statut === "actif" ? `<button class="btn-x btn-sm-x" data-act="suspend" data-id="${u.id}" title="Suspendre"><i class="bi bi-pause-circle"></i></button>` : ""}
          ${u.statut === "suspendu" ? `<button class="btn-x btn-sm-x" data-act="activate" data-id="${u.id}" title="Réactiver"><i class="bi bi-play-circle"></i></button>` : ""}
          ${u.locked ? `<button class="btn-x btn-sm-x" data-act="unlock" data-id="${u.id}" title="Déverrouiller"><i class="bi bi-unlock"></i></button>` : ""}
          <button class="btn-x btn-sm-x" data-act="reset" data-id="${u.id}" title="Réinitialiser le mot de passe"><i class="bi bi-key"></i></button>
          <button class="btn-x btn-sm-x btn-danger-x" data-act="delete" data-id="${u.id}" title="Supprimer"><i class="bi bi-trash"></i></button>
        </td></tr>`).join("")
        : `<tr><td colspan="5"><div class="empty"><i class="bi bi-people"></i>Aucun utilisateur.</div></td></tr>`;
      $("house-select").innerHTML = houseOpts(houses[0]?.maison_id);
      $("new-user").disabled = !houses.length;
      const roles = ["super_admin", "admin", "user"];
      $("perm-body").innerHTML = Object.keys(PERM_LABELS).map((perm) => `<tr><td style="font-size:12.5px">${esc(PERM_LABELS[perm])}<div class="mono text-3" style="font-size:10.5px">${perm}</div></td>
        ${roles.map((r) => `<td class="text-center">${d.permissions[r].includes(perm) ? `<i class="bi bi-check-circle-fill" style="color:var(--green)"></i>` : `<i class="bi bi-x-circle" style="color:var(--text-3)"></i>`}</td>`).join("")}</tr>`).join("");
    } catch (e) { toast(e.message, "error"); }
  }

  async function loadAdmins() {
    if (!$("admins-body")) return;
    try {
      const d = await api("/api/admin/admins");
      const v = (b, t) => `<span title="${t}"><i class="bi ${b ? "bi-check-circle-fill" : "bi-x-circle"}" style="color:${b ? "var(--green)" : "var(--red)"}"></i> ${t}</span>`;
      $("admins-body").innerHTML = d.items.map((a) => `<tr>
        <td><div style="font-weight:600">${esc(a.prenom)} ${esc(a.nom)} ${a.is_me ? `<span class="text-3" style="font-size:11px">(vous)</span>` : ""}</div>
          <div class="text-3" style="font-size:12px">${esc(a.email)} · <span class="mono">${esc(a.telephone)}</span></div>
          ${a.niveau === "super_admin" ? `<span class="pill pill-violet no-dot" style="font-size:10px">Super-administrateur</span>` : ""}</td>
        <td style="font-size:12px;white-space:nowrap">${v(a.email_verified, "e-mail")}<br>${v(a.telephone_verified, "téléphone")}</td>
        <td style="font-size:12.5px">${a.maisons.map((m) => `${esc(m.libelle)} <span class="text-3">(${m.type})</span>`).join("<br>") || `<span class="text-3">aucune</span>`}</td>
        <td>${a.locked ? `<span class="pill pill-amber">Verrouillé</span>` : pillS(a.statut)}</td>
        <td class="text-end" style="white-space:nowrap">${a.is_me ? "" : `
          ${a.statut === "actif" ? `<button class="btn-x btn-sm-x btn-danger-x" data-admin="${a.admin_id}" data-st="suspendu"><i class="bi bi-pause-circle"></i> Suspendre</button>` : ""}
          ${a.statut === "suspendu" ? `<button class="btn-x btn-sm-x" data-admin="${a.admin_id}" data-st="actif"><i class="bi bi-play-circle"></i> Réactiver</button>` : ""}
          ${a.locked ? `<button class="btn-x btn-sm-x" data-admin="${a.admin_id}" data-unlock="1"><i class="bi bi-unlock"></i></button>` : ""}`}</td></tr>`).join("");
    } catch (e) { toast(e.message, "error"); }
  }

  $("users-body").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-act]"); if (!b) return;
    const u = users.find((x) => String(x.id) === b.dataset.id); if (!u) return;
    try {
      switch (b.dataset.act) {
        case "approve": {
          const sel = document.querySelector(`[data-house-for="${u.id}"]`);
          await api(`/api/users/${u.id}`, { method: "PUT", body: { maison_id: parseInt(sel.value, 10), statut: "actif" } });
          toast(`${u.full_name} peut maintenant se connecter.`, "success"); break;
        }
        case "reject": if (!confirm(`Refuser l'inscription de ${u.email} ?`)) return;
          await api(`/api/users/${u.id}`, { method: "PUT", body: { statut: "refuse" } }); toast("Inscription refusée.", "success"); break;
        case "suspend": await api(`/api/users/${u.id}`, { method: "PUT", body: { statut: "suspendu" } }); toast("Compte suspendu (sessions invalidées).", "success"); break;
        case "activate": await api(`/api/users/${u.id}`, { method: "PUT", body: { statut: "actif" } }); toast("Compte réactivé.", "success"); break;
        case "unlock": await api(`/api/users/${u.id}`, { method: "PUT", body: { unlock: true } }); toast("Compte déverrouillé.", "success"); break;
        case "reset": {
          const pw = prompt(`Nouveau mot de passe pour ${u.email} (10 car., Aa1!) :`); if (!pw) return;
          await api(`/api/users/${u.id}`, { method: "PUT", body: { password: pw } }); toast("Mot de passe réinitialisé.", "success"); break;
        }
        case "delete": if (!confirm(`Supprimer définitivement le compte ${u.email} ?`)) return;
          await api(`/api/users/${u.id}`, { method: "DELETE" }); toast("Compte supprimé.", "success"); break;
      }
      loadUsers();
    } catch (err) { toast(err.message, "error"); }
  });

  $("admins-body")?.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-admin]"); if (!b) return;
    const body = b.dataset.unlock ? { unlock: true } : { statut: b.dataset.st };
    if (body.statut === "suspendu" && !confirm("Suspendre cet administrateur ? Ses sessions seront invalidées.")) return;
    try { await api(`/api/admin/admins/${b.dataset.admin}`, { method: "PUT", body }); toast("Compte administrateur mis à jour.", "success"); loadAdmins(); }
    catch (err) { toast(err.message, "error"); }
  });

  $("tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tab]"); if (!b) return;
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
    $("tab-users").classList.toggle("d-none", b.dataset.tab !== "users");
    $("tab-admins")?.classList.toggle("d-none", b.dataset.tab !== "admins");
    $("new-user").classList.toggle("d-none", b.dataset.tab !== "users");
    if (b.dataset.tab === "admins") loadAdmins();
  });

  $("new-user").addEventListener("click", () => { form.reset(); $("form-err").classList.add("d-none"); modal.show(); });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("save-user");
    try {
      await api("/api/users", { method: "POST", body: { prenom: form.prenom.value.trim(), nom: form.nom.value.trim(), email: form.email.value.trim(),
        maison_id: parseInt(form.maison_id.value, 10), password: form.password.value } });
      modal.hide(); toast("Utilisateur créé et actif.", "success"); loadUsers();
    } catch (err) { $("form-err").innerHTML = `<i class="bi bi-exclamation-octagon"></i><div>${esc(err.message)}</div>`; $("form-err").classList.remove("d-none"); }
    btn.classList.remove("loading"); btn.disabled = false;
  });

  document.addEventListener("sh:refresh", () => { loadUsers(); loadAdmins(); });
  loadUsers();
})();
