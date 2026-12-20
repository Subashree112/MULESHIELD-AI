/* MULESHIELD AI - dashboard. Every number comes from /api/dashboard/summary. */
(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;
  var $ = UI.$;
  var LEVEL_COLOURS = { low: "#75A77C", medium: "#A6C9A5", high: "#E2E8E2", critical: "#527A5A" };
  var PATTERN_NAMES = { funnel: "Funnel", pass_through: "Rapid pass-through", circular_flow: "Circular flow" };

  function setStat(id, text) { $(id).textContent = text; }

  function showEmpty(message) {
    $("dashboard-body").hidden = true;
    var box = $("empty-box");
    box.hidden = false;
    UI.clear(box);
    var panel = UI.el("section", "", "empty-state");
    panel.appendChild(UI.el("p", message || "No dataset yet."));
    var link = UI.el("a", "Go to the dataset page to generate one \u2192");
    link.href = "/dataset";
    panel.appendChild(link);
    box.appendChild(panel);
  }

  function renderCards(data) {
    var c = data.cards;
    setStat("c-accounts", UI.num(c.total_accounts));
    setStat("c-transactions", UI.num(c.total_transactions));
    setStat("c-suspicious", UI.num(c.suspicious_accounts));
    setStat("c-high", UI.num(c.high_risk_accounts));
    setStat("c-critical", UI.num(c.critical_accounts));
    setStat("c-networks", UI.num(c.suspicious_networks));
    setStat("c-flagged-txn", UI.num(c.flagged_transactions));
    setStat("c-flagged-volume", UI.num(c.flagged_volume));
    setStat("c-volume", UI.num(c.total_volume));
    setStat("c-critical-alerts", UI.num(c.critical_alerts));
    setStat("c-open-cases", UI.num(c.open_cases));
    setStat("c-critical-open", UI.num(c.critical_open_cases));
  }

  function renderTrend(trend) {
    if (!trend || !trend.length) {
      UI.clear($("chart-trend"));
      $("chart-trend").appendChild(UI.el("p", "No dated findings in the current detection run.", "muted"));
      return;
    }
    plot("chart-trend", [
      { type: "bar", name: "Findings", x: trend.map(function (d) { return d.day; }),
        y: trend.map(function (d) { return d.findings; }), marker: { color: "#75A77C" } },
      { type: "scatter", mode: "lines+markers", name: "Accounts", x: trend.map(function (d) { return d.day; }),
        y: trend.map(function (d) { return d.accounts; }), line: { color: "#A6C9A5" } }
    ], { barmode: "group", margin: { t: 10, r: 10, b: 40, l: 40 } });
  }

  function renderRun(data) {
    if (!data.run) return;
    $("run-note").textContent = "Figures come from detection run " + data.run.run_id +
      " (saved " + data.run.created_at.replace("T", " ") + ").";
  }

  function renderEvaluation(ev) {
    if (!ev.available) {
      $("eval-note").textContent = ev.note || "No evaluation is available yet.";
      ["e-precision", "e-recall", "e-f1", "e-accuracy"].forEach(function (id) { $(id).textContent = "n/a"; });
      return;
    }
    $("eval-note").textContent = ev.note;
    if (!ev.precision && ev.precision !== 0) {
      ["e-precision", "e-recall", "e-f1", "e-accuracy"].forEach(function (id) { $(id).textContent = "n/a"; });
      return;
    }
    $("e-precision").textContent = UI.pct(ev.precision);
    $("e-recall").textContent = UI.pct(ev.recall);
    $("e-f1").textContent = ev.f1 === null ? "n/a" : Number(ev.f1).toFixed(3);
    $("e-accuracy").textContent = UI.pct(ev.accuracy);
  }

  function plot(id, traces, layout) {
    var node = $(id);
    UI.clear(node);
    if (typeof Plotly === "undefined") {
      node.appendChild(UI.el("p", "The chart library did not load.", "msg-error"));
      return;
    }
    Plotly.newPlot(node, traces, window.MULESHIELD_THEME.layout(layout),
      { responsive: true, displaylogo: false });
  }

  function renderRisk(distribution) {
    var levels = ["low", "medium", "high", "critical"];
    var total = levels.reduce(function (sum, l) { return sum + (distribution[l] || 0); }, 0);
    if (total === 0) {
      UI.clear($("chart-risk"));
      $("chart-risk").appendChild(UI.el("p", "No accounts are scored under the current data.", "muted"));
      return;
    }
    plot("chart-risk", [{
      type: "bar",
      x: levels.map(function (l) { return UI.LEVEL_LABEL[l]; }),
      y: levels.map(function (l) { return distribution[l] || 0; }),
      marker: { color: levels.map(function (l) { return LEVEL_COLOURS[l]; }) },
      hovertemplate: "%{x}: %{y} accounts<extra></extra>"
    }], { margin: { t: 20, r: 10, b: 40, l: 40 }, yaxis: { title: "Accounts", rangemode: "tozero" } });
  }

  function renderPatterns(patterns) {
    var keys = Object.keys(PATTERN_NAMES);
    var total = keys.reduce(function (sum, k) { return sum + (patterns[k] || 0); }, 0);
    if (total === 0) {
      UI.clear($("chart-patterns"));
      $("chart-patterns").appendChild(UI.el("p", "The rules reported no patterns under the current data.", "muted"));
      return;
    }
    plot("chart-patterns", [{
      type: "bar", orientation: "h",
      y: keys.map(function (k) { return PATTERN_NAMES[k]; }),
      x: keys.map(function (k) { return patterns[k] || 0; }),
      marker: { color: "#A6C9A5" },
      hovertemplate: "%{y}: %{x} findings<extra></extra>"
    }], { margin: { t: 20, r: 10, b: 40, l: 130 }, xaxis: { title: "Findings", rangemode: "tozero" } });
  }

  function renderBanks(banks) {
    UI.renderTable($("bank-table"), [
      { label: "Bank", key: "bank_name" },
      { label: "Accounts", key: "accounts", numeric: true, render: function (r) { return UI.num(r.accounts); } },
      { label: "Outgoing", key: "outgoing_count", numeric: true, render: function (r) { return UI.num(r.outgoing_count); } },
      { label: "Outgoing volume", key: "outgoing_volume", numeric: true, render: function (r) { return UI.money(r.outgoing_volume); } },
      { label: "Incoming", key: "incoming_count", numeric: true, render: function (r) { return UI.num(r.incoming_count); } }
    ], banks, "No banks in the dataset.");
  }

  function renderHealth() {
    fetch("/api/health").then(function (r) { return r.json(); }).then(function (d) {
      $("db-status").textContent = d.database === "connected" ? "Connected" : "Missing";
      $("schema-status").textContent = d.schema_version || "-";
      $("overall-status").textContent = d.status === "ok" ? "Ready" : "Check setup";
    }).catch(function () {
      $("overall-status").textContent = "Server unreachable";
    });
  }

  function load() {
    renderHealth();
    UI.request("/api/dashboard/summary").then(function (data) {
      if (!data.generated) { showEmpty(data.message); return; }
      renderCards(data);
      renderEvaluation(data.evaluation);
      renderRisk(data.risk_distribution);
      renderPatterns(data.patterns);
      renderBanks(data.bank_overview);
      renderTrend(data.trend);
      renderRun(data);
    }).catch(function (err) {
      showEmpty("The dashboard could not load: " + err.message);
    });
  }

  document.addEventListener("DOMContentLoaded", load);
})();
