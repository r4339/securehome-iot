/* =============================================================================
   Moteur de présentation (aucune dépendance externe : fonctionne hors ligne).

   Chaque <section class="slide"> déclare :
     data-section="Nom de la section"   → regroupement (barre de progression, menu)
     data-title="Titre court"           → menu et indicateur
   Dans une diapositive :
     data-anim="up|down|left|right|zoom|blur|wipe" style="--i:n"  → apparition à l'entrée
     data-step="n"                                                 → apparition au n-ième « suivant »

   Clavier : → ↓ Espace PageSuivante = suivant · ← ↑ PagePrécédente = précédent
             Début / Fin · F = plein écran · M ou Échap = menu · E = mode édition · P = PDF · N = notes orales
   Notes orales : <aside class="notes" data-duree="50 s">…</aside> dans une diapositive (jamais affichées sur la diapositive).
   ============================================================================= */
(() => {
  "use strict";
  const W = 1600, H = 900;
  const stage = document.getElementById("stage");
  const slides = [...stage.querySelectorAll(":scope > .slide")];
  const total = slides.length;
  const $ = (sel) => document.querySelector(sel);
  let index = 0;

  /* -------------------------------------------------- Mise à l'échelle (responsive) */
  function fit() {
    const s = Math.min(window.innerWidth / W, window.innerHeight / H);
    stage.style.setProperty("--scale", s.toFixed(4));
  }
  window.addEventListener("resize", fit);
  fit();

  /* -------------------------------------------------- Sections */
  const sections = [];
  slides.forEach((s, i) => {
    const name = s.dataset.section || "—";
    let sec = sections.find((x) => x.name === name);
    if (!sec) sections.push((sec = { name, slides: [] }));
    sec.slides.push(i);
  });

  /* -------------------------------------------------- Pied de page automatique (utile en PDF) */
  slides.forEach((s, i) => {
    if (s.hasAttribute("data-nofoot")) return;
    const foot = document.createElement("div");
    foot.className = "slide-foot";
    foot.innerHTML = `<span><b>SecureHome</b> · Sécurisation des dispositifs IoT</span>
                      <span class="pg">${String(i + 1).padStart(2, "0")} / ${total}</span>`;
    s.appendChild(foot);
  });

  /* -------------------------------------------------- Étapes (apparitions au clic) */
  const stepsOf = (s) =>
    [...new Set([...s.querySelectorAll("[data-step]")].map((e) => +e.dataset.step))].sort((a, b) => a - b);
  function setStep(s, n) {
    s.dataset.stepNow = n;
    s.querySelectorAll("[data-step]").forEach((e) => e.classList.toggle("is-shown", +e.dataset.step <= n));
  }

  /* -------------------------------------------------- Navigation */
  function go(i, { dir = i >= index ? 1 : -1, allSteps = false } = {}) {
    i = Math.max(0, Math.min(total - 1, i));
    const prev = slides[index], next = slides[i];
    if (prev !== next) {
      prev.style.setProperty("--dir", dir);
      prev.classList.remove("is-active");
      prev.classList.add("is-leaving");
      setTimeout(() => prev.classList.remove("is-leaving"), 900);
      next.style.setProperty("--dir", dir);
      next.classList.remove("is-leaving");
      void next.offsetWidth; // relance les animations d'entrée
    }
    next.classList.add("is-active");
    setStep(next, allSteps ? Math.max(0, ...stepsOf(next)) : 0);
    index = i;
    update();
  }
  function next() {
    const s = slides[index], now = +(s.dataset.stepNow || 0);
    const n = stepsOf(s).find((x) => x > now);
    if (n !== undefined) setStep(s, n);
    else if (index < total - 1) go(index + 1, { dir: 1 });
    update();
  }
  function prev() {
    const s = slides[index], now = +(s.dataset.stepNow || 0);
    if (now > 0) {
      const before = stepsOf(s).filter((x) => x < now);
      setStep(s, before.length ? before[before.length - 1] : 0);
    } else if (index > 0) go(index - 1, { dir: -1, allSteps: true });
    update();
  }

  /* -------------------------------------------------- Barre de progression + indicateurs */
  const progress = $("#progress");
  progress.innerHTML = sections
    .map((sec, k) => `<div class="seg" style="--n:${sec.slides.length}" data-sec="${k}" title="${sec.name}">
                        <i></i><span>${sec.name}</span></div>`)
    .join("");
  progress.addEventListener("click", (e) => {
    const seg = e.target.closest(".seg");
    if (seg) go(sections[+seg.dataset.sec].slides[0]);
  });

  function update() {
    const s = slides[index];
    sections.forEach((sec, k) => {
      const first = sec.slides[0], len = sec.slides.length;
      const p = Math.max(0, Math.min(1, (index - first + 1) / len));
      progress.children[k].style.setProperty("--p", p);
    });
    $("#count").textContent = `${String(index + 1).padStart(2, "0")} / ${total}`;
    $("#where-sec").textContent = s.dataset.section || "";
    $("#where-title").textContent = s.dataset.title || "";
    document.body.classList.toggle("on-dark", s.classList.contains("dark"));
    document.querySelectorAll(".menu-sec button").forEach((b) => b.classList.toggle("current", +b.dataset.go === index));
    const notes = s.querySelector(".notes");
    $("#notes-body").innerHTML = notes ? notes.innerHTML : "<em>Pas de notes pour cette diapositive.</em>";
    $("#notes-time").textContent = notes && notes.dataset.duree ? `≈ ${notes.dataset.duree}` : "";
    if (location.hash !== `#${index + 1}`) history.replaceState(null, "", `#${index + 1}`);
  }

  /* -------------------------------------------------- Menu des sections */
  const menu = $("#menu");
  $("#menu-sections").innerHTML = sections
    .map((sec, k) => `<div class="menu-sec"><h4>${String(k + 1).padStart(2, "0")} · ${sec.name}</h4>
        ${sec.slides.map((i) => `<button data-go="${i}"><span>${String(i + 1).padStart(2, "0")}</span>${slides[i].dataset.title || ""}</button>`).join("")}
      </div>`)
    .join("");
  menu.addEventListener("click", (e) => {
    const b = e.target.closest("[data-go]");
    if (b) { go(+b.dataset.go); toggleMenu(false); }
    else if (e.target === menu) toggleMenu(false);
  });
  function toggleMenu(force) {
    const open = force ?? !menu.classList.contains("open");
    menu.classList.toggle("open", open);
    $("#btn-menu").classList.toggle("on", open);
  }

  /* -------------------------------------------------- Plein écran */
  function toggleFullscreen() {
    if (!document.fullscreenElement) document.documentElement.requestFullscreen?.();
    else document.exitFullscreen?.();
  }
  document.addEventListener("fullscreenchange", () => $("#btn-fs").classList.toggle("on", !!document.fullscreenElement));

  /* -------------------------------------------------- Boutons */
  $("#btn-prev").addEventListener("click", prev);
  $("#btn-next").addEventListener("click", next);
  $("#btn-menu").addEventListener("click", () => toggleMenu());
  $("#btn-fs").addEventListener("click", toggleFullscreen);
  $("#btn-print").addEventListener("click", () => window.print());
  const toggleNotes = () => { document.body.classList.toggle("show-notes"); $("#btn-notes").classList.toggle("on", document.body.classList.contains("show-notes")); };
  $("#btn-notes").addEventListener("click", toggleNotes);

  /* -------------------------------------------------- Clavier */
  document.addEventListener("keydown", (e) => {
    const t = e.target;
    if (t.isContentEditable || /INPUT|TEXTAREA|SELECT/.test(t.tagName)) {
      if (e.key === "Escape") t.blur();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(k)) { e.preventDefault(); next(); }
    else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(k)) { e.preventDefault(); prev(); }
    else if (k === "Home") go(0);
    else if (k === "End") go(total - 1, { allSteps: true });
    else if (k === "f" || k === "F") toggleFullscreen();
    else if (k === "m" || k === "M") toggleMenu();
    else if (k === "Escape") toggleMenu(false);
    else if (k === "p" || k === "P") window.print();
    else if (k === "n" || k === "N") toggleNotes();
    else if (/^[1-9]$/.test(k) && menu.classList.contains("open")) { go(+k - 1); toggleMenu(false); }
  });

  /* -------------------------------------------------- Tactile (balayage) */
  let x0 = null, y0 = null;
  stage.addEventListener("touchstart", (e) => { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; }, { passive: true });
  stage.addEventListener("touchend", (e) => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) (dx < 0 ? next : prev)();
    x0 = null;
  });

  /* -------------------------------------------------- Masquage automatique des contrôles */
  let idle;
  const wake = () => {
    document.body.classList.remove("hud-idle");
    clearTimeout(idle);
    idle = setTimeout(() => document.body.classList.add("hud-idle"), 2600);
  };
  ["mousemove", "mousedown", "keydown", "touchstart"].forEach((ev) => document.addEventListener(ev, wake, { passive: true }));
  wake();

  /* -------------------------------------------------- Impression : tout afficher */
  window.addEventListener("beforeprint", () => slides.forEach((s) => setStep(s, Math.max(0, ...stepsOf(s)))));
  window.addEventListener("afterprint", () => slides.forEach((s, i) => i !== index && setStep(s, 0)));

  /* -------------------------------------------------- Démarrage (lien direct : index.html#5) */
  const start = parseInt(location.hash.slice(1), 10);
  index = Number.isInteger(start) && start >= 1 && start <= total ? start - 1 : 0;
  slides[index].classList.add("is-active");
  setStep(slides[index], 0);
  update();

  window.Deck = { go, next, prev, get index() { return index; } };
})();
