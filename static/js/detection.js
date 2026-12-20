/* MULESHIELD AI - Detection Results page.
   Every piece of text is written with textContent, never innerHTML. */

(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;

  var state = { findings: [], networks: [], reasonText: {}, patternTitles: {} };

  function $(id) { return document.getElementById(id); }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }

  function money(value) {
    return "INR " + Number(value || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function number(value) { return Number(value || 0).toLocaleString("en-IN"); }
  function confidence(value) { return Number(value || 0).toFixed(2); }

  function cell(tag, text, className) {
    var el = document.createElement(tag);
    el.textContent = text === null || text === undefined ? "" : String(text);
    if (className) el.className = className;
    return el;
  }

  function request(url) {
    return fetch(url).then(function (response) {
      return response.json().then(function (body) {
        if (!response.ok) throw new Error(body.error || ("Request failed with status " + response.status));
        return body;
      });
    });
  }

  function currentQuery() {
    var params = new URLSearchParams();
    ["f-bank", "f-status", "f-pattern", "f-conf"].forEach(function (id) {
      var el = $(id);
      var name = el.getAttribute("name");
      if (el.value !== "") params.set(name, el.value);
    });
    if ($("f-held").checked) params.set("include_held_back", "true");
    return params;
  }

  function setMessage(text, isError) {
    var msg = $("filter-msg");
    msg.textContent = text;
    msg.className = isError ? "muted error-text" : "muted";
  }

  // ------------------------------------------------------------------
  // Findings table and detail panel
  // ------------------------------------------------------------------
  function renderFindings() {
    var table = $("findings-table");
    clear(table);
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    ["ID", "Pattern", "Primary account", "Accounts involved", "Banks", "Transactions", "Confidence", "Status"]
      .forEach(function (label) { headRow.appendChild(cell("th", label)); });
    head.appendChild(headRow);
    table.appendChild(head);

    var body = document.createElement("tbody");
    if (!state.findings.length) {
      var empty = document.createElement("tr");
      var td = cell("td", "No findings for these filters.", "muted");
      td.colSpan = 8;
      empty.appendChild(td);
      body.appendChild(empty);
    }
    state.findings.forEach(function (f) {
      var tr = document.createElement("tr");
      tr.className = "clickable" + (f.suppressed ? " held" : "");
      tr.tabIndex = 0;
      tr.addEventListener("click", function () { showDetail(f); });
      tr.addEventListener("keydown", function (e) { if (e.key === "Enter") showDetail(f); });
      tr.appendChild(cell("td", f.finding_id));
      tr.appendChild(cell("td", f.pattern_title));
      tr.appendChild(cell("td", f.primary_account));
      tr.appendChild(cell("td", number(f.account_ids.length), "num"));
      tr.appendChild(cell("td", f.bank_ids.join(", ")));
      tr.appendChild(cell("td", number(f.transaction_ids.length), "num"));
      tr.appendChild(cell("td", confidence(f.confidence), "num"));
      tr.appendChild(cell("td", f.suppressed ? "Held back" : "Reported"));
      body.appendChild(tr);
    });
    table.appendChild(body);
  }

  function addRow(list, label, value) {
    var dt = cell("dt", label);
    var dd = cell("dd", value);
    list.appendChild(dt);
    list.appendChild(dd);
  }

  function showDetail(f) {
    var panel = $("detail-panel");
    $("detail-title").textContent = f.finding_id + " - " + f.pattern_title + " on " + f.primary_account;
    var box = $("detail-body");
    clear(box);

    box.appendChild(cell("p", f.summary));
    if (f.suppressed && f.suppression_reason) {
      box.appendChild(cell("p", "Held back: " + f.suppression_reason, "warning"));
    }

    var facts = document.createElement("dl");
    facts.className = "facts";
    addRow(facts, "Confidence", confidence(f.confidence) + " (rule-match strength, not a probability)");
    addRow(facts, "Accounts involved", f.account_ids.join(", "));
    addRow(facts, "Accounts flagged by this rule", f.flagged_accounts.join(", "));
    addRow(facts, "Banks", f.bank_ids.join(", "));
    addRow(facts, "Transactions", f.transaction_ids.join(", "));
    box.appendChild(facts);

    box.appendChild(cell("h3", "Reason codes"));
    var reasons = document.createElement("ul");
    f.reason_codes.forEach(function (code) {
      var li = document.createElement("li");
      li.textContent = code + ": " + (state.reasonText[code] || "");
      reasons.appendChild(li);
    });
    box.appendChild(reasons);

    box.appendChild(cell("h3", "Evidence"));
    var evidence = document.createElement("dl");
    evidence.className = "facts";
    Object.keys(f.evidence).forEach(function (key) {
      var value = f.evidence[key];
      if (key.indexOf("total") !== -1 || key.indexOf("volume") !== -1 || key.indexOf("amount") !== -1) {
        value = money(value);
      }
      addRow(evidence, key.replace(/_/g, " "), value === null ? "not available" : String(value));
    });
    box.appendChild(evidence);

    box.appendChild(cell("h3", "What a person should check"));
    box.appendChild(cell("p", f.uncertainty));

    panel.hidden = false;
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ------------------------------------------------------------------
  // Networks, summary and thresholds
  // ------------------------------------------------------------------
  function renderNetworks() {
    var table = $("networks-table");
    clear(table);
    var columns = ["Network", "Involved accounts", "Flagged accounts", "Banks", "Patterns", "Volume", "Confidence"];
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    columns.forEach(function (label) { headRow.appendChild(cell("th", label)); });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = document.createElement("tbody");
    if (!state.networks.length) {
      var tr = document.createElement("tr");
      var td = cell("td", "No networks for these filters.", "muted");
      td.colSpan = columns.length;
      tr.appendChild(td);
      body.appendChild(tr);
    }
    state.networks.forEach(function (n) {
      var tr = document.createElement("tr");
      tr.appendChild(cell("td", n.network_id));
      tr.appendChild(cell("td", number(n.involved_accounts.length), "num"));
      tr.appendChild(cell("td", number(n.flagged_accounts.length), "num"));
      tr.appendChild(cell("td", n.bank_ids.join(", ")));
      tr.appendChild(cell("td", n.patterns.join(", ")));
      tr.appendChild(cell("td", money(n.total_volume), "num"));
      tr.appendChild(cell("td", confidence(n.confidence), "num"));
      body.appendChild(tr);
    });
    table.appendChild(body);
  }

  function renderSummary(s) {
    $("s-accounts").textContent = number(s.accounts_analysed);
    $("s-transactions").textContent = number(s.transactions_analysed);
    $("s-reported").textContent = number(s.findings_reported);
    $("s-held").textContent = number(s.findings_held_back);
    $("s-flagged").textContent = number(s.flagged_accounts);
    $("s-networks").textContent = number(s.networks);
  }

  function flatten(prefix, value, rows) {
    if (value !== null && typeof value === "object" && !Array.isArray(value)) {
      Object.keys(value).forEach(function (key) {
        flatten(prefix ? prefix + " / " + key : key, value[key], rows);
      });
    } else {
      rows.push({ name: prefix, value: Array.isArray(value) ? value.join(", ") : String(value) });
    }
    return rows;
  }

  function renderConfig(cfg) {
    var box = $("config-body");
    clear(box);
    var titles = cfg.pattern_titles;
    box.appendChild(cell("p", "Patterns: " + Object.keys(titles).map(function (k) { return titles[k]; }).join(", ") + ". Thresholds below are set in config.py (DETECTION)."));
    var table = document.createElement("table");
    table.className = "data-table";
    var head = document.createElement("thead");
    var hr = document.createElement("tr");
    hr.appendChild(cell("th", "Setting"));
    hr.appendChild(cell("th", "Value"));
    head.appendChild(hr);
    table.appendChild(head);
    var body = document.createElement("tbody");
    flatten("", cfg.parameters, []).forEach(function (row) {
      var tr = document.createElement("tr");
      tr.appendChild(cell("td", row.name));
      tr.appendChild(cell("td", row.value, "num"));
      body.appendChild(tr);
    });
    table.appendChild(body);
    box.appendChild(table);
    box.appendChild(cell("p", cfg.notice, "muted"));
  }

  // ------------------------------------------------------------------
  // Loading
  // ------------------------------------------------------------------
  function run(event) {
    if (event) event.preventDefault();
    var query = currentQuery().toString();
    setMessage("Running detection...", false);
    $("apply-btn").disabled = true;
    Promise.all([
      request("/api/detection/run?" + query),
      request("/api/detection/findings?" + query),
      request("/api/detection/networks?" + query)
    ]).then(function (results) {
      renderSummary(results[0]);
      state.findings = results[1].findings;
      state.networks = results[2].networks;
      renderFindings();
      renderNetworks();
      $("detail-panel").hidden = true;
      setMessage("Showing " + number(results[1].count) + " finding(s) and " + number(results[2].count) + " network(s).", false);
    }).catch(function (err) {
      setMessage("Could not run detection: " + err.message, true);
    }).finally(function () {
      $("apply-btn").disabled = false;
    });
  }

  function loadBanks() {
    request("/api/dataset/summary").then(function (summary) {
      var select = $("f-bank");
      (summary.bank_overview || []).forEach(function (bank) {
        var option = document.createElement("option");
        option.value = bank.bank_id;
        option.textContent = bank.bank_name;
        select.appendChild(option);
      });
    }).catch(function () { /* the bank list is optional */ });
  }

  function loadConfig() {
    request("/api/detection/config").then(function (cfg) {
      state.reasonText = cfg.reason_codes;
      state.patternTitles = cfg.pattern_titles;
      renderConfig(cfg);
    }).catch(function (err) {
      $("config-body").textContent = "Could not load thresholds: " + err.message;
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    $("filter-form").addEventListener("submit", run);
    $("reset-btn").addEventListener("click", function () {
      $("filter-form").reset();
      $("f-status").value = "completed";
      run(null);
    });
    $("detail-close").addEventListener("click", function () { $("detail-panel").hidden = true; });
    loadBanks();
    loadConfig();
    run(null);
  });

  function postAction(url, button, message, done) {
    button.disabled = true;
    UI.setMessage(message, "Working...", null);
    fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
      .then(function (response) {
        return response.json().then(function (body) { return { ok: response.ok, body: body }; });
      })
      .then(function (result) {
        button.disabled = false;
        done(result);
      })
      .catch(function () {
        button.disabled = false;
        UI.setMessage(message, "The request failed. Check that the server is running.", "error");
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var saveButton = document.getElementById("save-run-btn");
    if (!saveButton) return;
    saveButton.addEventListener("click", function () {
      postAction("/api/detection/runs", saveButton, document.getElementById("save-run-msg"), function (result) {
        var msg = document.getElementById("save-run-msg");
        if (!result.ok) { UI.setMessage(msg, result.body.error || "Could not save the run.", "error"); return; }
        var run = result.body.run;
        UI.setMessage(msg, "Saved detection run " + run.run_id + ": " + run.flagged_accounts +
          " flagged accounts, " + run.network_count + " networks.", "ok");
      });
    });
  });
})();
