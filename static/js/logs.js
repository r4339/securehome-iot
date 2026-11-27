/* Journal : tableau filtrable, paginé, exportable. */
(() => {
  const { api, esc, fmtDate, pill, toast, DEVICE_NAMES, CATEGORY, RESULT } = SH;
  const form = document.getElementById("filters");
  const body = document.getElementById("logs-body");
  let page = 1, pages = 1, usersLoaded = false, debounce;

  function params() {
    const p = new URLSearchParams();
    new FormData(form).forEach((v, k) => { if (v) p.set(k, v); });
    return p;
  }

  async function load() {
    const p = params(); p.set("page", page); p.set("size", 25);
    try {
      const d = await api(`/api/logs?${p}`);
      pages = Math.max(1, Math.ceil(d.total / d.size));
      document.getElementById("total").textContent = d.total;
      document.getElementById("page-info").textContent = `Page ${d.page} / ${pages} · ${d.total} événement(s)`;
      document.getElementById("prev").disabled = page <= 1;
      document.getElementById("next").disabled = page >= pages;
      document.getElementById("export-btn").href = `/api/logs/export.csv?${params()}`;
      if (!usersLoaded) {
        const sel = form.user;
        d.users.forEach((u) => sel.insertAdjacentHTML("beforeend", `<option value="${esc(u)}">${esc(u)}</option>`));
        usersLoaded = true;
      }
      body.innerHTML = d.items.length ? d.items.map((e) => {
        const [cat, icon, tint] = CATEGORY[e.category] || [e.category, "bi-info", "tint-blue"];
        return `<tr class="sev-${e.severity}">
          <td class="text-2" style="white-space:nowrap">${fmtDate(e.ts)}</td>
          <td style="font-weight:500">${esc(e.username || "système")}</td>
          <td>${e.device_key ? esc(DEVICE_NAMES[e.device_key] || e.device_key) : `<span class="text-3">—</span>`}</td>
          <td><span class="d-inline-flex align-items-center gap-2"><span class="feed"><span class="ic ${tint}" style="width:26px;height:26px;font-size:12px;display:grid;place-items:center;border-radius:8px"><i class="bi ${icon}"></i></span></span>${esc(cat)}</span></td>
          <td>${esc(e.action)}</td>
          <td>${pill(RESULT, e.result)}${e.severity === "suspect" ? ` <span class="pill pill-amber no-dot" style="font-size:10px">suspect</span>` : ""}</td>
          <td class="mono text-3 hide-sm" style="font-size:12px">${esc(e.ip || "—")}</td></tr>`;
      }).join("") : `<tr><td colspan="7"><div class="empty"><i class="bi bi-funnel"></i>Aucun événement ne correspond aux filtres</div></td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }

  form.addEventListener("input", () => { clearTimeout(debounce); debounce = setTimeout(() => { page = 1; load(); }, 300); });
  form.addEventListener("reset", () => setTimeout(() => { page = 1; load(); }));
  form.addEventListener("submit", (e) => e.preventDefault());
  document.getElementById("prev").addEventListener("click", () => { if (page > 1) { page--; load(); } });
  document.getElementById("next").addEventListener("click", () => { if (page < pages) { page++; load(); } });
  document.addEventListener("sh:refresh", load);
  load(); setInterval(() => { if (page === 1) load(); }, 8000);
})();
