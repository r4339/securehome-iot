/* Tableau de bord : KPI, graphique environnemental, activité récente. */
(() => {
  const { api, esc, relTime, fmtTime, pill, DEVICE_NAMES, CATEGORY, SEVERITY } = SH;
  const $ = (id) => document.getElementById(id);
  let range = "1h";
  let chart;

  const DEVICE_ICONS = { led: "bi-lightbulb", led2: "bi-lightbulb", lcd: "bi-display", door: "bi-door-closed", dht11: "bi-thermometer-sun", pir: "bi-person-walking", buzzer: "bi-megaphone", servo: "bi-gear-wide-connected" };

  function stateText(d) {
    const s = d.state || {};
    switch (d.key) {
      case "led": case "led2": return s.power === "on" ? "Allumée" : "Éteinte";
      case "lcd": return s.line1 ? `${s.line1}` : "—";
      case "door": return s.door === "open" ? "Ouverte" : "Fermée";
      case "dht11": return s.temperature != null ? `${s.temperature} °C · ${s.humidity} %` : "—";
      case "pir": return s.motion ? "Mouvement !" : "Aucun mouvement";
      case "buzzer": return s.alarm === "on" ? "Alarme active" : (s.armed ? "Armé" : "Désarmé");
      case "servo": return `${s.angle ?? 0}° · ${s.position === "open" ? "ouvert" : "fermé"}`;
      default: return "—";
    }
  }

  async function loadDashboard() {
    try {
      const d = await api("/api/dashboard");
      $("k-total").textContent = d.devices_total;
      $("k-online").innerHTML = `${d.devices_online}<small>/ ${d.devices_total}</small>`;
      $("k-online-foot").textContent = d.devices_online === d.devices_total ? "Tous confirmés (heartbeat < 30 s)" : `${d.devices_total - d.devices_online} hors ligne ou non confirmé(s)`;

      const sec = d.security;
      const color = { secure: "var(--green)", warning: "var(--amber)", critical: "var(--red)" }[sec.level];
      $("k-sec").innerHTML = `<span style="color:${color}">${esc(sec.label)}</span>`;
      $("k-sec-foot").textContent = `Score ${sec.score}/100` + (sec.factors[0] ? ` · ${sec.factors[0]}` : "");
      $("k-sec-icon").className = `kpi-icon ${{ secure: "tint-green", warning: "tint-amber", critical: "tint-red" }[sec.level]}`;
      $("k-sec-icon").innerHTML = `<i class="bi ${sec.level === "secure" ? "bi-shield-check" : "bi-shield-exclamation"}"></i>`;

      const s = d.sensor;
      $("k-temp").innerHTML = s.temperature != null ? `${Number(s.temperature).toFixed(1)}<small>°C</small>` : `<span class="text-3" style="font-size:18px">Non confirmé</span>`;
      $("k-hum").innerHTML = s.humidity != null ? `${Number(s.humidity).toFixed(1)}<small>%</small>` : `<span class="text-3" style="font-size:18px">Non confirmé</span>`;
      $("k-alerts").innerHTML = `<span style="color:${sec.alerts ? "var(--red)" : "var(--text)"}">${sec.alerts}</span>`;

      // Dernière activité
      const la = d.last_activity;
      $("last-activity").innerHTML = la ? `
        <div class="p-3" style="border-radius:14px;background:linear-gradient(135deg,rgba(61,123,255,.12),rgba(139,92,246,.08));border:1px solid var(--border)">
          <div class="text-3" style="font-size:11px;text-transform:uppercase;letter-spacing:.1em">Dernier événement · ${relTime(la.ts)}</div>
          <div style="font-weight:600;margin:4px 0">${esc(la.action)}</div>
          <div class="d-flex gap-2 align-items-center flex-wrap"><span class="text-2" style="font-size:12px"><i class="bi bi-person"></i> ${esc(la.username || "système")}</span>
          ${la.device_key ? `<span class="text-2" style="font-size:12px"><i class="bi bi-cpu"></i> ${esc(DEVICE_NAMES[la.device_key] || la.device_key)}</span>` : ""}
          ${pill(SEVERITY, la.severity)}</div></div>` : `<div class="empty">Aucune activité</div>`;

      $("recent-feed").innerHTML = d.recent.slice(1).map((e) => {
        const [, icon, tint] = CATEGORY[e.category] || ["", "bi-info", "tint-blue"];
        return `<li><div class="ic ${tint}"><i class="bi ${icon}"></i></div><div class="flex-fill" style="min-width:0">
          <div class="t text-truncate">${esc(e.action)}</div><div class="s">${esc(e.username || "système")} · ${fmtTime(e.ts)}</div></div>
          <div>${pill(SEVERITY, e.severity)}</div></li>`;
      }).join("");

      // Bande d'état des dispositifs
      $("device-strip").innerHTML = d.devices.map((x) => `
        <div class="col-6 col-md-4 col-xl-2">
          <div class="p-3 h-100" style="border-radius:14px;background:rgba(6,10,24,.45);border:1px solid var(--border)">
            <div class="d-flex justify-content-between align-items-center mb-2">
              <i class="bi ${DEVICE_ICONS[x.key]}" style="font-size:20px;color:${x.online ? "var(--cyan)" : "var(--text-3)"}"></i>
              <span class="pill ${x.online ? "pill-green live" : "pill-red"}" style="font-size:10.5px">${x.online ? "En ligne" : "Hors ligne"}</span>
            </div>
            <div style="font-weight:600;font-size:13px">${esc(x.name)}</div>
            <div class="text-2" style="font-size:12px">${x.online ? esc(stateText(x)) : "État non confirmé"}</div>
          </div></div>`).join("");
    } catch (e) { SH.toast(e.message, "error"); }
  }

  function gradient(ctx, area, c1) {
    const g = ctx.createLinearGradient(0, area.top, 0, area.bottom);
    g.addColorStop(0, c1.replace("1)", "0.35)")); g.addColorStop(1, c1.replace("1)", "0)"));
    return g;
  }

  async function loadChart() {
    try {
      const d = await api(`/api/readings?range=${range}`);
      const labels = d.points.map((p) => fmtTime(p.ts).slice(0, range === "15m" ? 8 : 5));
      const temps = d.points.map((p) => p.temperature);
      const hums = d.points.map((p) => p.humidity);
      $("chart-note").innerHTML = `${d.points.length} mesures DHT11` + (d.simulated ? ` · <span style="color:var(--amber)">données simulées</span>` : "");
      if (!chart) {
        chart = new Chart($("env-chart"), {
          type: "line",
          data: { labels, datasets: [
            { label: "Température (°C)", data: temps, yAxisID: "y", borderColor: "rgba(245,184,65,1)", borderWidth: 2.2, tension: .4, pointRadius: 0, pointHoverRadius: 5, fill: true,
              backgroundColor: (c) => c.chart.chartArea ? gradient(c.chart.ctx, c.chart.chartArea, "rgba(245,184,65,1)") : "transparent" },
            { label: "Humidité (%)", data: hums, yAxisID: "y1", borderColor: "rgba(34,211,238,1)", borderWidth: 2.2, tension: .4, pointRadius: 0, pointHoverRadius: 5, fill: true,
              backgroundColor: (c) => c.chart.chartArea ? gradient(c.chart.ctx, c.chart.chartArea, "rgba(34,211,238,1)") : "transparent" },
          ] },
          options: {
            responsive: true, maintainAspectRatio: false, animation: { duration: 600 },
            interaction: { mode: "index", intersect: false },
            plugins: { legend: { position: "top", align: "end", labels: { usePointStyle: true, pointStyle: "circle", boxWidth: 8 } } },
            scales: {
              x: { grid: { display: false }, ticks: { maxTicksLimit: 8 } },
              y: { position: "left", title: { display: true, text: "°C" }, suggestedMin: 15, suggestedMax: 30 },
              y1: { position: "right", title: { display: true, text: "%" }, grid: { drawOnChartArea: false }, suggestedMin: 30, suggestedMax: 70 },
            },
          },
        });
      } else {
        chart.data.labels = labels;
        chart.data.datasets[0].data = temps;
        chart.data.datasets[1].data = hums;
        chart.update("none");
      }
    } catch (e) { /* toast déjà affiché par loadDashboard */ }
  }

  $("range-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    range = b.dataset.range;
    document.querySelectorAll("#range-tabs button").forEach((x) => x.classList.toggle("active", x === b));
    loadChart();
  });
  document.addEventListener("sh:refresh", () => { loadDashboard(); loadChart(); });

  loadDashboard(); loadChart();
  setInterval(loadDashboard, 5000);
  setInterval(loadChart, 10000);
})();
