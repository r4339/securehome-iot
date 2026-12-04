/* Page de connexion : validation côté client (confort) — la vraie validation est côté serveur. */
(() => {
  const form = document.getElementById("login-form");
  const err = document.getElementById("form-error");
  const pw = document.getElementById("password");

  document.getElementById("toggle-pw").addEventListener("click", (e) => {
    const show = pw.type === "password";
    pw.type = show ? "text" : "password";
    e.currentTarget.innerHTML = `<i class="bi ${show ? "bi-eye-slash" : "bi-eye"}"></i>`;
  });

  form.addEventListener("submit", (e) => {
    const u = form.email.value.trim();
    if (!u || !pw.value) {
      e.preventDefault();
      err.textContent = "Veuillez renseigner l'adresse e-mail et le mot de passe.";
      err.classList.remove("d-none");
      form.classList.remove("shake"); void form.offsetWidth; form.classList.add("shake");
      return;
    }
    const btn = document.getElementById("login-btn");
    btn.classList.add("loading");
    btn.innerHTML = "Vérification…";
  });
})();
