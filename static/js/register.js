/* Formulaires d'inscription : jauge de mot de passe et correspondance (confort uniquement :
   toutes les règles sont revérifiées par le serveur). */
(() => {
  document.querySelectorAll("form.js-signup").forEach((form) => {
    const pw = form.querySelector('[name="password"]'), pw2 = form.querySelector('[name="password2"]');
    const bars = form.querySelectorAll(".pw-meter > div"), match = form.querySelector(".pw-match");
    const colors = ["var(--red)", "var(--red)", "var(--amber)", "var(--amber)", "var(--green)"];
    const update = () => {
      const v = pw.value;
      const s = [v.length >= 10, /[A-Z]/.test(v), /[a-z]/.test(v), /\d/.test(v), /[^A-Za-z0-9]/.test(v)].filter(Boolean).length;
      bars.forEach((b, i) => { b.style.background = i < s ? colors[s - 1] : "var(--border)"; });
      if (match) {
        match.textContent = !pw2.value ? "" : pw.value === pw2.value ? "✓ Les mots de passe correspondent." : "✗ Les mots de passe diffèrent.";
        match.style.color = pw.value === pw2.value ? "var(--green)" : "var(--red)";
      }
    };
    pw?.addEventListener("input", update); pw2?.addEventListener("input", update);
    form.addEventListener("submit", () => {
      const btn = form.querySelector("button[type=submit], button:not([type])");
      if (btn) { btn.classList.add("loading"); btn.disabled = true; }
    });
  });
})();
