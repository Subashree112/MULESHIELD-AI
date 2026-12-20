/* MULESHIELD AI - Risk Overview page.
   Every piece of text is written with textContent, never innerHTML. */

(function () {
  "use strict";

  var PAGE_SIZE = 25;
  var state = { offset: 0, total: 0, levelNames: [], config: null };

  function $(id) { return document.getElementById(id); }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function number(value) { return Number(value || 0).toLocaleString("en-IN"); }
  function inr(value) {
    return "INR " + Number(value || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function cell(tag, text, className) {
    var el = document.createElement(tag);
    el.textContent = text === null || text === undefined ? "" : String(text);
    if (className) el.className = className;
    return el;
  }
  function levelChip(level) {
    var label = level.charAt(0).toUpperCase() + level.slice(1);
    return cell("span", label, "chip level-" + level);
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
    ["f-bank", "f-status", "f-level", "f-pattern", "f-min", "f-search"].forEach(function (id) {
      var el = $(id);
      if (el.value !== "") params.set(el.getAttribute("name"), el.value);
    });
    return params;
  }

  function setMessage(text, isError) {
    var msg = $("filter-msg");
    msg.textContent = text;
    msg.className = isError ? "muted error-text" : "muted";
  }

  // ------------------------------------------------------------------
  // Summary and ranked list
  // ------------------------------------------------------------------
  function renderSummary(s) {
    $("s-scored").textContent = number(s.accounts_scored);
    $("s-critical").textContent = number(s.levels.critical);
    $("s-high").textContent = number(s.levels.high);
    $("s-medium").textContent = number(s.levels.medium);
    $("s-low").textContent = number(s.levels.low);
    $("s-merchants").textContent = number(s.merchant_profiles);
    $("s-highest").textContent = Number(s.highest_score).toFixed(1);
  }

  function renderList(body) {
    var table = $("risk-table");
    clear(table);
    var columns = ["Rank", "Account", "Bank", "Type", "Score", "Level", "Patterns", "Findings", "Transactions", "Flagged money", "Notes"];
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    columns.forEach(function (label) { headRow.appendChild(cell("th", label)); });
    head.appendChild(headRow);
    table.appendChild(head);

    var rows = document.createElement("tbody");
    if (!body.accounts.length) {
      var tr = document.createElement("tr");
      var td = cell("td", "No accounts match these filters.", "muted");
      td.colSpan = columns.length;
      tr.appendChild(td);
      rows.appendChild(tr);
    }
    body.accounts.forEach(function (a) {
      var tr = document.createElement("tr");
      tr.className = "clickable";
      tr.tabIndex = 0;
      tr.addEventListener("click", function () { showProfile(a.account_id); });
      tr.addEventListener("keydown", function (e) { if (e.key === "Enter") showProfile(a.account_id); });
      tr.appendChild(cell("td", a.rank, "num"));
      tr.appendChild(cell("td", a.account_id));
      tr.appendChild(cell("td", a.bank_name || "-"));
      tr.appendChild(cell("td", a.account_type));
      tr.appendChild(cell("td", Number(a.score).toFixed(1), "num"));
      var levelTd = document.createElement("td");
      levelTd.appendChild(levelChip(a.level));
      tr.appendChild(levelTd);
      tr.appendChild(cell("td", a.patterns.join(", ") || "none counted"));
      tr.appendChild(cell("td", number(a.finding_count), "num"));
      tr.appendChild(cell("td", number(a.transaction_count), "num"));
      tr.appendChild(cell("td", inr(a.flagged_volume), "num"));
      tr.appendChild(cell("td", a.adjustments.length ? "Capped" : (a.is_merchant_profile ? "Merchant profile" : "")));
      rows.appendChild(tr);
    });
    table.appendChild(rows);

    var from = body.count ? body.offset + 1 : 0;
    var to = Math.min(body.offset + body.limit, body.count);
    $("page-info").textContent = "Showing " + number(from) + " to " + number(to) + " of " + number(body.count);
    $("prev-btn").disabled = body.offset <= 0;
    $("next-btn").disabled = body.offset + body.limit >= body.count;
  }

  function load(resetOffset) {
    if (resetOffset) state.offset = 0;
    var params = currentQuery();
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String(state.offset));
    setMessage("Loading...", false);
    $("apply-btn").disabled = true;
    var summaryParams = currentQuery().toString();
    Promise.all([
      request("/api/risk/summary?" + summaryParams),
      request("/api/risk/accounts?" + params.toString())
    ]).then(function (results) {
      renderSummary(results[0].summary);
      state.total = results[1].count;
      renderList(results[1]);
      $("detail-panel").hidden = true;
      setMessage("", false);
    }).catch(function (err) {
      setMessage("Could not load risk scores: " + err.message, true);
    }).finally(function () {
      $("apply-btn").disabled = false;
    });
  }

  // ------------------------------------------------------------------
  // Profile detail
  // ------------------------------------------------------------------
  function addFact(list, label, value) {
    list.appendChild(cell("dt", label));
    list.appendChild(cell("dd", value));
  }

  function showProfile(accountId) {
    var query = currentQuery().toString();
    request("/api/risk/accounts/" + encodeURIComponent(accountId) + "?" + query).then(renderProfile)
      .catch(function (err) { setMessage("Could not load account: " + err.message, true); });
  }

  function renderProfile(p) {
    var panel = $("detail-panel");
    $("detail-title").textContent = "Risk profile: " + p.account_id;
    var box = $("detail-body");
    clear(box);

    var head = document.createElement("div");
    head.className = "score-head";
    head.appendChild(cell("span", Number(p.score).toFixed(1) + " / 100", "score-big"));
    head.appendChild(levelChip(p.level));
    if (p.rank) head.appendChild(cell("span", "Rank " + p.rank, "muted"));
    box.appendChild(head);

    var facts = document.createElement("dl");
    facts.className = "facts";
    addFact(facts, "Account type", p.account_type);
    addFact(facts, "Total money moved", inr(p.total_volume));
    addFact(facts, "Money in reported findings", inr(p.flagged_volume));
    addFact(facts, "Findings", p.finding_ids.join(", ") || "none");
    addFact(facts, "Held back by merchant guard", p.held_back_finding_ids.join(", ") || "none");
    addFact(facts, "Networks", p.network_ids.join(", ") || "none");
    box.appendChild(facts);

    var investigate = document.createElement("p");
    var link = document.createElement("a");
    link.href = "/investigation?account=" + encodeURIComponent(p.account_id);
    link.textContent = "Open the full investigation for this account \u2192";
    investigate.appendChild(link);
    box.appendChild(investigate);

    box.appendChild(cell("h3", "Why this score"));
    var why = document.createElement("ul");
    p.explanation.forEach(function (line) {
      var li = document.createElement("li");
      li.textContent = line;
      why.appendChild(li);
    });
    box.appendChild(why);

    box.appendChild(cell("h3", "Breakdown by component"));
    var table = document.createElement("table");
    table.className = "data-table";
    var head2 = document.createElement("thead");
    var hr = document.createElement("tr");
    ["Component", "Points", "Max", "Detail"].forEach(function (label) { hr.appendChild(cell("th", label)); });
    head2.appendChild(hr);
    table.appendChild(head2);
    var body = document.createElement("tbody");
    p.components.forEach(function (c) {
      var tr = document.createElement("tr");
      tr.appendChild(cell("td", c.label));
      tr.appendChild(cell("td", c.points.toFixed(1), "num"));
      tr.appendChild(cell("td", c.max_points, "num"));
      tr.appendChild(cell("td", c.detail));
      body.appendChild(tr);
    });
    table.appendChild(body);
    box.appendChild(table);

    if (p.adjustments.length) {
      box.appendChild(cell("h3", "Adjustments"));
      var adj = document.createElement("ul");
      p.adjustments.forEach(function (a) {
        var li = document.createElement("li");
        li.textContent = a.text + " (" + a.from + " to " + a.to + ")";
        adj.appendChild(li);
      });
      box.appendChild(adj);
    }

    if (p.counted_findings.length) {
      box.appendChild(cell("h3", "Findings that added points"));
      var ul = document.createElement("ul");
      p.counted_findings.forEach(function (c) {
        var li = document.createElement("li");
        li.textContent = c.finding_id + " (" + c.pattern_type + "): rule-match strength " +
          c.confidence.toFixed(2) + ", new transactions " + c.new_transaction_ids.join(", ");
        ul.appendChild(li);
      });
      box.appendChild(ul);
    }

    if (p.caveats.length) {
      box.appendChild(cell("h3", "What a person should check"));
      p.caveats.forEach(function (text) { box.appendChild(cell("p", text)); });
    }

    panel.hidden = false;
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ------------------------------------------------------------------
  // Method and loading
  // ------------------------------------------------------------------
  function renderMethod(cfg) {
    var box = $("config-body");
    clear(box);
    box.appendChild(cell("p", cfg.notice, "muted"));
    var list = document.createElement("ul");
    cfg.method.forEach(function (text) {
      var li = document.createElement("li");
      li.textContent = text;
      list.appendChild(li);
    });
    box.appendChild(list);

    var table = document.createElement("table");
    table.className = "data-table";
    var head = document.createElement("thead");
    var hr = document.createElement("tr");
    ["Component", "Max points"].forEach(function (label) { hr.appendChild(cell("th", label)); });
    head.appendChild(hr);
    table.appendChild(head);
    var body = document.createElement("tbody");
    Object.keys(cfg.parameters.weights).forEach(function (key) {
      var tr = document.createElement("tr");
      tr.appendChild(cell("td", key.replace(/_/g, " ")));
      tr.appendChild(cell("td", cfg.parameters.weights[key], "num"));
      body.appendChild(tr);
    });
    table.appendChild(body);
    box.appendChild(table);

    var mins = cfg.parameters.level_minimums;
    box.appendChild(cell("p", "Levels start at: Low " + mins.low + ", Medium " + mins.medium +
      ", High " + mins.high + ", Critical " + mins.critical + ". Critical needs " +
      cfg.parameters.critical_min_findings + " separate findings. Busy merchant profiles are capped at " +
      cfg.parameters.merchant_score_cap + "."));
    box.appendChild(cell("p", "Settings are in config.py (RISK)."));
  }

  function loadBanks() {
    request("/api/dataset/summary").then(function (summary) {
      (summary.bank_overview || []).forEach(function (bank) {
        var option = document.createElement("option");
        option.value = bank.bank_id;
        option.textContent = bank.bank_name;
        $("f-bank").appendChild(option);
      });
    }).catch(function () { /* optional */ });
  }

  document.addEventListener("DOMContentLoaded", function () {
    $("filter-form").addEventListener("submit", function (e) { e.preventDefault(); load(true); });
    $("reset-btn").addEventListener("click", function () {
      $("filter-form").reset();
      $("f-status").value = "completed";
      load(true);
    });
    $("prev-btn").addEventListener("click", function () {
      state.offset = Math.max(0, state.offset - PAGE_SIZE);
      load(false);
    });
    $("next-btn").addEventListener("click", function () {
      state.offset += PAGE_SIZE;
      load(false);
    });
    $("detail-close").addEventListener("click", function () { $("detail-panel").hidden = true; });
    loadBanks();
    request("/api/risk/config").then(function (cfg) { state.config = cfg; renderMethod(cfg); })
      .catch(function (err) { $("config-body").textContent = "Could not load the method: " + err.message; });
    load(true);
  });
})();
