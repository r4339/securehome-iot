/* =============================================================================
   Contenu modifiable sans toucher au code :

   1. Textes  : tout élément [data-edit="clé"] devient modifiable en mode édition (touche E).
                Les modifications sont enregistrées dans le navigateur (localStorage) ;
                plusieurs éléments avec la même clé restent synchronisés (ex. noms des étudiants).
   2. Statuts : [data-status] (todo / ok / ko ou done / prep / todo) change d'un clic en mode édition.
   3. Images  : <div class="slot" data-slot="clé" data-src="assets/…"> affiche :
                  a) l'image glissée-déposée dans la présentation (enregistrée dans le navigateur), sinon
                  b) le fichier data-src s'il existe dans le dossier assets/, sinon
                  c) un emplacement clairement identifié.
   ============================================================================= */
(() => {
  "use strict";
  const PREFIX = "securehome-pres:";
  const body = document.body;

  /* -------------------------------------------------- 1. Textes */
  const fields = [...document.querySelectorAll("[data-edit]")];
  fields.forEach((el) => {
    const saved = localStorage.getItem(PREFIX + "t:" + el.dataset.edit);
    if (saved !== null) el.innerHTML = saved;
    el.addEventListener("input", () => {
      localStorage.setItem(PREFIX + "t:" + el.dataset.edit, el.innerHTML);
      fields.forEach((o) => o !== el && o.dataset.edit === el.dataset.edit && (o.innerHTML = el.innerHTML));
    });
    // Coller en texte brut (évite d'importer des styles Word / web)
    el.addEventListener("paste", (e) => {
      e.preventDefault();
      document.execCommand("insertText", false, (e.clipboardData || window.clipboardData).getData("text"));
    });
  });

  /* -------------------------------------------------- 2. Statuts */
  const CYCLES = {
    test: [["todo", "À compléter"], ["ok", "Conforme"], ["ko", "Non conforme"]],
    impl: [["done", "Réalisé"], ["prep", "Préparé"], ["todo", "À implémenter"]],
  };
  function renderStatus(el, value) {
    const cycle = CYCLES[el.dataset.cycle || "test"];
    const item = cycle.find((c) => c[0] === value) || cycle[0];
    el.dataset.status = item[0];
    const label = el.querySelector(".st-label");
    if (label) label.textContent = item[1];
  }
  document.querySelectorAll("[data-status][data-key]").forEach((el) => {
    const key = el.dataset.key;
    const saved = key && localStorage.getItem(PREFIX + "s:" + key);
    renderStatus(el, saved || el.dataset.status);
    el.addEventListener("click", () => {
      if (!body.classList.contains("is-editing")) return;
      const cycle = CYCLES[el.dataset.cycle || "test"];
      const pos = cycle.findIndex((c) => c[0] === el.dataset.status);
      const value = cycle[(pos + 1) % cycle.length][0];
      renderStatus(el, value);
      if (key) localStorage.setItem(PREFIX + "s:" + key, value);
    });
  });

  /* -------------------------------------------------- Mode édition */
  function setEditing(on) {
    body.classList.toggle("is-editing", on);
    fields.forEach((el) => (on ? el.setAttribute("contenteditable", "true") : el.removeAttribute("contenteditable")));
    document.getElementById("btn-edit").classList.toggle("on", on);
    if (!on && document.activeElement && document.activeElement.isContentEditable) document.activeElement.blur();
  }
  document.getElementById("btn-edit").addEventListener("click", () => setEditing(!body.classList.contains("is-editing")));
  document.addEventListener("keydown", (e) => {
    if ((e.key === "e" || e.key === "E") && !e.target.isContentEditable && !e.ctrlKey && !e.metaKey)
      setEditing(!body.classList.contains("is-editing"));
  });
  document.getElementById("btn-reset").addEventListener("click", async () => {
    if (!confirm("Effacer les textes, statuts et images ajoutés dans le navigateur et revenir au contenu d'origine ?")) return;
    Object.keys(localStorage).filter((k) => k.startsWith(PREFIX)).forEach((k) => localStorage.removeItem(k));
    try { await idb("readwrite", (s) => s.clear()); } catch (_) { /* pas d'IndexedDB */ }
    location.reload();
  });

  /* -------------------------------------------------- 3. Images (IndexedDB) */
  const dbReady = new Promise((resolve, reject) => {
    if (!("indexedDB" in window)) return reject(new Error("IndexedDB indisponible"));
    const req = indexedDB.open("securehome-presentation", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("slots");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  async function idb(mode, fn) {
    const db = await dbReady;
    return new Promise((resolve, reject) => {
      const tx = db.transaction("slots", mode);
      const req = fn(tx.objectStore("slots"));
      tx.oncomplete = () => resolve(req && req.result);
      tx.onerror = () => reject(tx.error);
    });
  }
  const fileExists = (src) =>
    new Promise((resolve) => {
      if (!src) return resolve(false);
      const img = new Image();
      img.onload = () => resolve(true);
      img.onerror = () => resolve(false);
      img.src = src;
    });

  const ICON_IMG = '<svg class="icon"><use href="#i-image"/></svg>';
  async function renderSlot(slot) {
    const key = slot.dataset.slot;
    let url = null, source = null;
    try {
      const blob = await idb("readonly", (s) => s.get(key));
      if (blob) { url = URL.createObjectURL(blob); source = "drop"; }
    } catch (_) { /* ignore */ }
    if (!url && (await fileExists(slot.dataset.src))) { url = slot.dataset.src; source = "file"; }

    slot.classList.toggle("has-img", !!url);
    if (url) {
      slot.innerHTML = `<img src="${url}" alt="${slot.dataset.label || ""}">
        ${source === "drop" ? '<button class="slot-remove no-print" title="Retirer cette image">Retirer</button>' : ""}`;
      slot.querySelector(".slot-remove")?.addEventListener("click", async (e) => {
        e.stopPropagation();
        await idb("readwrite", (s) => s.delete(key));
        renderSlot(slot);
      });
    } else {
      slot.innerHTML = `<div class="slot-empty">
          <div class="slot-ico">${ICON_IMG}</div>
          <strong>${slot.dataset.label || "Emplacement image"}</strong>
          <span>Glissez une image ici <em class="no-print">· ou clic en mode édition</em></span>
          <code>${slot.dataset.src || ""}</code>
        </div>`;
    }
  }
  async function storeFile(slot, file) {
    if (!file || !file.type.startsWith("image/")) return;
    try { await idb("readwrite", (s) => s.put(file, slot.dataset.slot)); }
    catch (err) { alert("Impossible d'enregistrer l'image dans ce navigateur : copiez-la plutôt dans " + slot.dataset.src); }
    renderSlot(slot);
  }
  document.querySelectorAll(".slot").forEach((slot) => {
    renderSlot(slot);
    slot.addEventListener("dragover", (e) => { e.preventDefault(); slot.classList.add("drag"); });
    slot.addEventListener("dragleave", () => slot.classList.remove("drag"));
    slot.addEventListener("drop", (e) => {
      e.preventDefault();
      slot.classList.remove("drag");
      storeFile(slot, e.dataTransfer.files[0]);
    });
    slot.addEventListener("click", () => {
      if (!body.classList.contains("is-editing")) return;
      const input = Object.assign(document.createElement("input"), { type: "file", accept: "image/*" });
      input.onchange = () => storeFile(slot, input.files[0]);
      input.click();
    });
  });
})();
