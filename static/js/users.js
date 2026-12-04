/* Gestion des utilisateurs (administrateur). */
(() => {
  const { api, esc, fmtDate, toast, username: me } = SH;
  const modal = new bootstrap.Modal(document.getElementById("user-modal"));
  const form = document.getElementById("user-form");
  const err = document.getElementById("form-err");
  let users = [];

  const PERM_LABELS = {
    "dashboard:view": "Consulter le tableau de bord", "devices:view": "Voir les dispositifs",
    "devices:control:led": "Piloter la LED du salon", "devices:control:led2": "Piloter la LED de la chambre", "devices:control:door": "Ouvrir / fermer la porte",
    "devices:control:buzzer": "Piloter l'alarme", "security:view": "Centre de sécurité",
    "logs:view": "Voir son historique", "logs:view_all": "Voir tout le journal",
    "users:manage": "Gérer les utilisateurs", "system:refresh": "Actualiser les données",
  };

  async function load() {
    try {
      const d = await api("/api/users");
      users = d.users;
      document.getElementById("user-count").textContent = users.length;
      document.getElementById("users-body").innerHTML = users.map((u) => `<tr>
        <td><div class="d-flex align-items-center gap-3"><span class="avatar">${esc(u.full_name[0] || "?")}</span>
          <div><div style="font-weight:600">${esc(u.full_name)} ${u.username === me ? `<span class="text-3" style="font-size:11px">(vous)</span>` : ""}</div>
          <div class="text-3 mono" style="font-size:12px">@${esc(u.username)}</div></div></div></td>
        <td><span class="pill ${u.role === "admin" ? "pill-violet" : "pill-blue"} no-dot">${esc(u.role_label)}</span></td>
        <td>${u.locked ? `<span class="pill pill-amber">Verrouillé</span>` : u.active ? `<span class="pill pill-green">Actif</span>` : `<span class="pill pill-gray">Désactivé</span>`}</td>
        <td class="text-2 hide-sm">${u.last_login ? fmtDate(u.last_login) : "Jamais"}</td>
        <td class="text-end" style="white-space:nowrap">
          ${u.locked ? `<button class="btn-x btn-sm-x" data-unlock="${u.id}" title="Déverrouiller"><i class="bi bi-unlock"></i></button>` : ""}
          <button class="btn-x btn-sm-x" data-edit="${u.id}" title="Modifier"><i class="bi bi-pencil"></i></button>
          ${u.username !== me ? `<button class="btn-x btn-sm-x" data-toggle="${u.id}" title="${u.active ? "Désactiver" : "Activer"}"><i class="bi ${u.active ? "bi-pause-circle" : "bi-play-circle"}"></i></button>
          <button class="btn-x btn-sm-x btn-danger-x" data-del="${u.id}" title="Supprimer"><i class="bi bi-trash"></i></button>` : ""}
        </td></tr>`).join("");

      const all = Object.keys(PERM_LABELS);
      document.getElementById("perm-body").innerHTML = all.map((p) => `<tr><td style="font-size:12.5px">${esc(PERM_LABELS[p])}<div class="mono text-3" style="font-size:10.5px">${p}</div></td>
        ${["admin", "user"].map((r) => `<td class="text-center">${d.permissions[r].includes(p) ? `<i class="bi bi-check-circle-fill" style="color:var(--green)"></i>` : `<i class="bi bi-x-circle" style="color:var(--text-3)"></i>`}</td>`).join("")}</tr>`).join("");
    } catch (e) { toast(e.message, "error"); }
  }

  function strength(pw) {
    return [pw.length >= 10, /[A-Z]/.test(pw), /[a-z]/.test(pw), /\d/.test(pw), /[^A-Za-z0-9]/.test(pw)].filter(Boolean).length;
  }
  form.password.addEventListener("input", () => {
    const s = strength(form.password.value);
    const colors = ["var(--red)", "var(--red)", "var(--amber)", "var(--amber)", "var(--green)"];
    document.querySelectorAll("#pw-meter > div").forEach((b, i) => b.style.background = i < s ? colors[s - 1] : "var(--border)");
  });

  function open(user) {
    form.reset(); err.classList.add("d-none");
    form.password.dispatchEvent(new Event("input"));
    form.uid.value = user?.id || "";
    form.username.value = user?.username || "";
    form.username.disabled = !!user;
    form.full_name.value = user?.full_name || "";
    form.role.value = user?.role || "user";
    document.getElementById("modal-title").textContent = user ? `Modifier @${user.username}` : "Nouvel utilisateur";
    document.getElementById("pw-label").textContent = user ? "Nouveau mot de passe (optionnel)" : "Mot de passe";
    modal.show();
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.classList.add("d-none");
    const id = form.uid.value;
    const payload = { full_name: form.full_name.value.trim(), role: form.role.value };
    if (form.password.value) payload.password = form.password.value;
    if (!id) payload.username = form.username.value.trim();
    await SH.withLoading(document.getElementById("save-user"), async () => {
      try {
        await api(id ? `/api/users/${id}` : "/api/users", { method: id ? "PUT" : "POST", body: payload });
        modal.hide(); toast(id ? "Compte mis à jour." : "Compte créé.", "success"); load();
      } catch (ex) { err.innerHTML = `<i class="bi bi-exclamation-octagon"></i><div>${esc(ex.message)}</div>`; err.classList.remove("d-none"); }
    });
  });

  document.getElementById("new-user").addEventListener("click", () => open(null));
  document.getElementById("users-body").addEventListener("click", async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const u = users.find((x) => String(x.id) === (b.dataset.edit || b.dataset.del || b.dataset.toggle || b.dataset.unlock));
    if (!u) return;
    try {
      if (b.dataset.edit) return open(u);
      if (b.dataset.unlock) { await api(`/api/users/${u.id}`, { method: "PUT", body: { unlock: true } }); toast("Compte déverrouillé.", "success"); }
      if (b.dataset.toggle) { await api(`/api/users/${u.id}`, { method: "PUT", body: { active: !u.active } }); toast(u.active ? "Compte désactivé (sessions invalidées)." : "Compte activé.", "success"); }
      if (b.dataset.del) {
        if (!confirm(`Supprimer définitivement le compte @${u.username} ?`)) return;
        await api(`/api/users/${u.id}`, { method: "DELETE" }); toast("Compte supprimé.", "success");
      }
      load();
    } catch (ex) { toast(ex.message, "error"); }
  });

  document.addEventListener("sh:refresh", load);
  load();
})();
