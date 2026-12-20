/* MULESHIELD AI - Evaluation dashboard.
   Text is written with textContent. Charts use Plotly with data arrays only. */

(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;

  var ERR_PAGE = 50;
  var state = { report: null, thresholds: null, errOffset: 0, errTotal: 0 };

  function $(id) { return document.getElementById(id); }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function cell(tag, text, className) {
    var el = document.createElement(tag);
    el.textContent = text === null || text === undefined ? "" : String(text);
    if (className) el.className = className;
    return el;
  }
  function pct(value) { return value === null || value === undefined ? "n/a" : (value * 100).toFixed(1) + "%"; }
  function num(value) { return Number(value || 0).toLocaleString("en-IN"); }
  function request(url) {
    return fetch(url).then(function (response) {
      return response.json().then(function (body) {
        if (!response.ok) throw new Error(body.error || ("Request failed with status " + response.status));
        return body;
      });
    });
  }
  function plot(id, data, layout) {
    Plotly.newPlot(id, data, window.MULESHIELD_THEME.layout(Object.assign({ margin: { t: 30, r: 20, b: 50, l: 60 } }, layout || {})), { responsive: true, displaylogo: false });
  }
  function table(id, columns, rows) {
    var t = $(id);
    clear(t);
    var head = document.createElement("thead");
    var hr = document.createElement("tr");
    columns.forEach(function (c) { hr.appendChild(cell("th", c)); });
    head.appendChild(hr);
    t.appendChild(head);
    var body = document.createElement("tbody");
    if (!rows.length) {
      var tr0 = document.createElement("tr");
      var td = cell("td", "No rows.", "muted");
      td.colSpan = columns.length;
      tr0.appendChild(td);
      body.appendChild(tr0);
    }
    rows.forEach(function (r) {
      var tr = document.createElement("tr");
      r.forEach(function (v, i) {
        tr.appendChild(cell("td", v, typeof v === "number" ? "num" : ""));
      });
      body.appendChild(tr);
    });
    t.appendChild(body);
  }

  // ------------------------------------------------------------------
  function renderTiles(r) {
    var a = r.account_level;
    $("t-accounts").textContent = num(r.ground_truth.accounts);
    $("t-planted").textContent = num(r.ground_truth.suspicious_accounts);
    $("t-flagged").textContent = num(r.detection_output.accounts_flagged);
    $("t-precision").textContent = pct(a.precision);
    $("t-recall").textContent = pct(a.recall);
    $("t-f1").textContent = a.f1 === null ? "n/a" : a.f1.toFixed(3);
    $("t-accuracy").textContent = pct(a.accuracy);
    $("t-recall-obs").textContent = pct(a.recall_on_observable);
  }

  function renderConfusion(r) {
    var a = r.account_level;
    plot("chart-confusion", [{
      type: "heatmap",
      z: [[a.tp, a.fn], [a.fp, a.tn]],
      x: ["Flagged", "Not flagged"],
      y: ["Planted suspicious", "Planted normal"],
      text: [["TP " + a.tp, "FN " + a.fn], ["FP " + a.fp, "TN " + a.tn]],
      texttemplate: "%{text}",
      colorscale: window.MULESHIELD_THEME.scale,
      showscale: false
    }], { height: 300 });
  }

  function renderPR(r) {
    var curve = r.risk.cutoff_curve;
    plot("chart-pr", [{
      type: "scatter", mode: "lines+markers",
      x: curve.map(function (p) { return p.recall; }),
      y: curve.map(function (p) { return p.precision; }),
      text: curve.map(function (p) { return "cut-off " + p.cutoff; }),
      hovertemplate: "%{text}<br>recall %{x}<br>precision %{y}<extra></extra>",
      name: "risk cut-off"
    }], { height: 300, xaxis: { title: "Recall", range: [0, 1.05] }, yaxis: { title: "Precision", range: [0, 1.05] } });
  }

  function renderHist(r) {
    var edges = r.risk.score_edges;
    var labels = [];
    for (var i = 0; i < edges.length - 1; i++) labels.push(edges[i] + "-" + edges[i + 1]);
    plot("chart-hist", [
      { type: "bar", name: "Planted suspicious", x: labels, y: r.risk.histogram_suspicious, marker: { color: window.MULESHIELD_THEME.suspicious } },
      { type: "bar", name: "Planted normal", x: labels, y: r.risk.histogram_normal, marker: { color: window.MULESHIELD_THEME.normal } }
    ], { height: 300, barmode: "group", xaxis: { title: "Risk score" }, yaxis: { title: "Accounts" } });
  }

  function renderRoles(r) {
    var roles = r.by_role;
    var names = Object.keys(roles);
    var sus = names.filter(function (n) { return roles[n].recall !== null; });
    var norm = names.filter(function (n) { return roles[n].recall === null; });
    plot("chart-role", [
      { type: "bar", name: "Recall (planted suspicious)", x: sus, y: sus.map(function (n) { return roles[n].recall; }), marker: { color: window.MULESHIELD_THEME.suspicious } },
      { type: "bar", name: "False positive rate (normal)", x: norm, y: norm.map(function (n) { return roles[n].false_positive_rate; }), marker: { color: window.MULESHIELD_THEME.normal } }
    ], { height: 320, barmode: "group", yaxis: { title: "Share", range: [0, 1.05] } });
  }

  function renderRules(r) {
    var rows = Object.keys(r.by_rule).map(function (k) {
      var b = r.by_rule[k];
      return [b.title, b.truth_accounts, b.predicted_accounts, b.account_level.tp, b.account_level.fp,
        b.account_level.fn, pct(b.account_level.precision), pct(b.account_level.recall),
        pct(b.account_level.recall_on_observable), pct(b.transaction_level.precision), pct(b.transaction_level.recall)];
    });
    table("rule-table", ["Rule", "Truth accounts", "Flagged", "TP", "FP", "FN", "Account precision",
      "Account recall", "Recall (observable)", "Transaction precision", "Transaction recall"], rows);

    var n = r.networks;
    table("network-table", ["Truth groups", "Detected networks", "Correct detected", "Truth groups found",
      "Network precision", "Network recall", "Account precision", "Account recall"], [[
        n.truth_groups, n.detected_networks, n.correct_detected_networks, n.truth_groups_found,
        pct(n.network_precision), pct(n.network_recall), pct(n.account_level.precision), pct(n.account_level.recall)]]);

    var roleRows = Object.keys(r.by_role).map(function (k) {
      var x = r.by_role[k];
      return [k, x.scenario, x.suspicious ? "suspicious" : "normal", x.planted, x.flagged,
        x.without_transactions, pct(x.recall), pct(x.false_positive_rate)];
    });
    table("role-table", ["Planted role", "Scenario", "Class", "Planted", "Flagged", "No transactions",
      "Recall", "False positive rate"], roleRows);
  }

  function renderThresholds(t) {
    var select = $("sweep-select");
    clear(select);
    t.sweeps.forEach(function (s, i) {
      var opt = document.createElement("option");
      opt.value = String(i);
      opt.textContent = s.name;
      select.appendChild(opt);
    });
    select.onchange = function () { drawSweep(t.sweeps[Number(select.value)]); };
    if (t.sweeps.length) drawSweep(t.sweeps[0]);

    var rows = t.experiments.map(function (e) {
      return [e.name, e.findings_reported, e.account.tp, e.account.fp, e.account.fn,
        pct(e.account.precision), pct(e.account.recall), e.account.f1 === null ? "n/a" : e.account.f1.toFixed(3),
        pct(e.transaction.precision), pct(e.transaction.recall)];
    });
    table("experiments-table", ["Experiment", "Findings", "TP", "FP", "FN", "Account precision",
      "Account recall", "F1", "Transaction precision", "Transaction recall"], rows);
  }

  function drawSweep(sweep) {
    var xs = sweep.rows.map(function (x) { return String(x.overrides[sweep.path]); });
    plot("chart-sweep", [
      { type: "scatter", mode: "lines+markers", name: "Precision", x: xs, y: sweep.rows.map(function (x) { return x.account.precision; }), line: { color: window.MULESHIELD_THEME.suspicious } },
      { type: "scatter", mode: "lines+markers", name: "Recall", x: xs, y: sweep.rows.map(function (x) { return x.account.recall; }), line: { color: window.MULESHIELD_THEME.normal } }
    ], { height: 300, xaxis: { title: sweep.path }, yaxis: { title: "Value", range: [0, 1.05] } });
    table("sweep-table", ["Setting", "Findings", "TP", "FP", "FN", "Precision", "Recall", "F1"],
      sweep.rows.map(function (x) {
        return [x.name, x.findings_reported, x.account.tp, x.account.fp, x.account.fn,
          pct(x.account.precision), pct(x.account.recall), x.account.f1 === null ? "n/a" : x.account.f1.toFixed(3)];
      }));
  }

  // ------------------------------------------------------------------
  function loadErrors(reset) {
    if (reset) state.errOffset = 0;
    var params = new URLSearchParams();
    params.set("limit", String(ERR_PAGE));
    params.set("offset", String(state.errOffset));
    var kind = $("err-kind").value, type = $("err-type").value, rule = $("err-rule").value;
    if (kind) params.set("kind", kind);
    if (type) params.set("type", type);
    if (rule) params.set("rule", rule);
    request("/api/evaluation/errors?" + params.toString()).then(function (body) {
      state.errTotal = body.count;
      $("err-count").textContent = "Showing " + num(body.errors.length ? body.offset + 1 : 0) + " to " +
        num(body.offset + body.errors.length) + " of " + num(body.count) + " item(s).";
      table("errors-table", ["Scope", "Type", "Rule", "Account / transaction", "Planted pattern", "Score", "Explanation"],
        body.errors.map(function (e) {
          var id = e.account_id || e.transaction_id;
          return [e.account_id ? "account" : "transaction", e.kind.replace("_", " "), e.rule || "", id,
            e.pattern || (e.sender + " to " + e.receiver), e.score === undefined || e.score === "" ? "" : Number(e.score).toFixed(1),
            e.explanation];
        }));
      $("err-prev").disabled = state.errOffset <= 0;
      $("err-next").disabled = state.errOffset + ERR_PAGE >= state.errTotal;
    }).catch(function (err) { $("err-count").textContent = "Could not load errors: " + err.message; });
  }

  function loadLimitations(items) {
    var ul = $("limitations");
    clear(ul);
    items.forEach(function (text) {
      var li = document.createElement("li");
      li.textContent = text;
      ul.appendChild(li);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    $("err-apply").addEventListener("click", function () { loadErrors(true); });
    $("err-prev").addEventListener("click", function () { state.errOffset = Math.max(0, state.errOffset - ERR_PAGE); loadErrors(false); });
    $("err-next").addEventListener("click", function () { state.errOffset += ERR_PAGE; loadErrors(false); });

    request("/api/evaluation/status").then(function (status) {
      if (!status.labels_available) {
        $("page-msg").textContent = status.message;
        return null;
      }
      return loadEvaluation();
    }).catch(function (err) {
      $("page-msg").textContent = "Could not run the evaluation: " + err.message;
    });
  });

  function loadEvaluation() {
    return Promise.all([request("/api/evaluation/report"), request("/api/evaluation/thresholds"), request("/api/evaluation/config")])
      .then(function (results) {
        var r = results[0], t = results[1], c = results[2];
        state.report = r;
        $("page-msg").textContent = "Evaluated " + num(r.ground_truth.accounts) + " accounts and " +
          num(r.detection_output.transactions_analysed) + " completed transactions.";
        renderTiles(r);
        renderConfusion(r);
        renderPR(r);
        renderHist(r);
        renderRoles(r);
        renderRules(r);
        renderThresholds(t);
        loadLimitations(c.limitations);
        loadErrors(true);
      }).catch(function (err) {
        $("page-msg").textContent = "Could not run the evaluation: " + err.message;
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("save-eval-btn");
    if (!button) return;
    button.addEventListener("click", function () {
      var msg = document.getElementById("save-eval-msg");
      button.disabled = true;
      UI.setMessage(msg, "Saving evaluation run...", null);
      fetch("/api/evaluation/runs", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
        .then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
        .then(function (result) {
          button.disabled = false;
          if (!result.ok) { UI.setMessage(msg, result.body.error || "Could not save.", "error"); return; }
          var ev = result.body.evaluation;
          var text = ev && ev.labels_available
            ? "Saved evaluation run " + result.body.evaluation_run_id + "."
            : "Saved evaluation run " + result.body.evaluation_run_id + ". No ground-truth labels, so nothing was scored.";
          UI.setMessage(msg, text, "ok");
        })
        .catch(function () {
          button.disabled = false;
          UI.setMessage(msg, "The request failed. Check that the server is running.", "error");
        });
    });
  });
})();
