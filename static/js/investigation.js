/* MULESHIELD AI - investigation page.
   Lists suspicious networks, shows why each was flagged, and opens account details.
   All text comes from the API and is written with textContent. */
(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;
  var $ = UI.$;
  var state = { networks: [], network: null, account: null };

  function filters() {
    return {
      bank_id: $("f-bank").value,
      min_risk: $("f-risk").value,
      statuses: $("f-status").value,
      start_date: $("f-start").value,
      end_date: $("f-end").value
    };
  }

  function filterQuery(extra) {
    var params = filters();
    Object.keys(extra || {}).forEach(function (k) { params[k] = extra[k]; });
    return UI.queryString(params);
  }

  function setUrl(params) {
    try {
      var qs = UI.queryString(params);
      history.replaceState(null, "", window.location.pathname + (qs ? "?" + qs : ""));
    } catch (e) { /* history is optional */ }
  }

  function heading(text) { return UI.el("h3", text); }

  // Adds a scrollable table to parent. Long tables scroll inside the panel on phones.
  function tableIn(parent, columns, rows, emptyText) {
    var wrap = UI.el("div", "", "table-wrap");
    var table = UI.el("table", "", "data-table");
    wrap.appendChild(table);
    parent.appendChild(wrap);
    UI.renderTable(table, columns, rows, emptyText);
  }

  function factRow(list, label, value) {
    list.appendChild(UI.el("dt", label));
    var dd = UI.el("dd", value === null || value === undefined ? "-" : value);
    list.appendChild(dd);
  }

  function evidenceList(evidence) {
    var list = UI.el("ul", "", "plain-list");
    Object.keys(evidence || {}).forEach(function (key) {
      var value = evidence[key];
      if (Array.isArray(value)) value = value.join(", ");
      var label = key.replace(/_/g, " ");
      var text = (/amount|volume|kept/.test(key) && typeof value === "number") ? UI.money(value) : value;
      list.appendChild(UI.el("li", label + ": " + text));
    });
    return list;
  }

  function findingCard(f) {
    var card = UI.el("div", "", "panel");
    card.style.padding = "14px";
    card.appendChild(UI.el("p", f.pattern_title + " (" + f.finding_id + ")", "net-title"));
    card.appendChild(UI.el("p", f.summary, "statement"));
    card.appendChild(heading("Evidence the rule recorded"));
    card.appendChild(evidenceList(f.evidence));
    if (f.reason_codes && f.reason_codes.length) {
      card.appendChild(UI.el("p", "Reason codes: " + f.reason_codes.join(", "), "muted"));
    }
    card.appendChild(UI.el("p", "Rule confidence " + Number(f.confidence).toFixed(2) +
      " (a rule score, not a probability). " + f.uncertainty, "muted"));
    return card;
  }

  function accountLink(id, label) {
    var a = UI.el("a", label || id);
    a.href = "#";
    a.addEventListener("click", function (event) { event.preventDefault(); openAccount(id); });
    return a;
  }

  function caveats(list) {
    var ul = UI.el("ul", "", "caveat-list");
    (list || []).forEach(function (text) { ul.appendChild(UI.el("li", text)); });
    return ul;
  }

  // ------------------------------------------------------------------
  // Network list
  // ------------------------------------------------------------------
  function renderNetworkList(body) {
    var list = $("network-list");
    UI.clear(list);
    $("network-count").textContent = UI.num(body.count) + " network(s)";
    if (!body.networks.length) {
      var empty = UI.el("li", "", "empty-state");
      empty.appendChild(UI.el("p", body.min_risk
        ? "No networks have an account at " + body.min_risk + " risk or above under these filters."
        : "The rules found no suspicious networks under these filters."));
      list.appendChild(empty);
      return;
    }
    body.networks.forEach(function (n) {
      var li = UI.el("li");
      var button = UI.el("button", "", "net-item");
      button.type = "button";
      button.setAttribute("aria-pressed", state.network && state.network.network_id === n.network_id ? "true" : "false");
      button.appendChild(UI.el("span", n.network_id + " \u00b7 " + n.account_count + " accounts, " +
        n.bank_count + " banks", "net-title"));
      button.appendChild(UI.el("span", n.summary, "muted"));
      var meta = UI.el("span", "", "tag-row");
      meta.appendChild(UI.levelChip(n.highest_level));
      n.patterns.forEach(function (p) { meta.appendChild(UI.el("span", p.replace(/_/g, " "), "tag")); });
      button.appendChild(meta);
      button.addEventListener("click", function () { openNetwork(n.network_id); });
      li.appendChild(button);
      list.appendChild(li);
    });
  }

  function loadNetworks() {
    UI.setMessage($("filter-msg"), "Loading networks...", null);
    return UI.request("/api/investigation/networks?" + filterQuery()).then(function (body) {
      state.networks = body.networks;
      renderNetworkList(body);
      UI.setMessage($("filter-msg"), "", null);
      return body;
    }).catch(function (err) {
      UI.setMessage($("filter-msg"), "Could not load networks: " + err.message, "error");
    });
  }

  // ------------------------------------------------------------------
  // Network detail
  // ------------------------------------------------------------------
  function openNetwork(id) {
    state.network = { network_id: id };
    state.account = null;
    setUrl({ network: id });
    UI.request("/api/investigation/networks/" + encodeURIComponent(id) + "?" + filterQuery()).then(function (d) {
      renderNetwork(d);
      document.querySelectorAll(".net-item").forEach(function (b) {
        b.setAttribute("aria-pressed", b.textContent.indexOf(id) === 0 ? "true" : "false");
      });
    }).catch(function (err) {
      showDetailError(err.message);
    });
  }

  function renderNetwork(d) {
    var box = $("detail-body");
    UI.clear(box);
    box.appendChild(UI.el("h2", "Network " + d.network_id));
    box.appendChild(UI.el("p", d.summary, "statement"));
    box.appendChild(caseButton("network", d.network_id));

    box.appendChild(heading("Why this network was flagged"));
    box.appendChild(UI.el("p", d.why_flagged.statement, "muted"));
    var reasons = UI.el("ul", "", "plain-list");
    d.why_flagged.findings.forEach(function (text) { reasons.appendChild(UI.el("li", text)); });
    box.appendChild(reasons);
    if (d.why_flagged.reason_codes.length) {
      box.appendChild(UI.el("p", "Reason codes: " + d.why_flagged.reason_codes.join(", "), "muted"));
    }

    box.appendChild(heading("Connected accounts"));
    tableIn(box, [
      { label: "Account", render: function (a) { return accountLink(a.account_id); } },
      { label: "Bank", key: "bank_name" },
      { label: "Risk", render: function (a) { return UI.levelChip(a.level); } },
      { label: "Score", numeric: true, render: function (a) { return Number(a.score).toFixed(1); } },
      { label: "Sent in network", numeric: true, render: function (a) { return UI.money(a.sent_in_network); } },
      { label: "Received in network", numeric: true, render: function (a) { return UI.money(a.received_in_network); } }
    ], d.accounts, "No accounts.");

    box.appendChild(heading("Rule evidence"));
    if (!d.evidence.length) {
      box.appendChild(UI.el("p", "No findings are listed for this network.", "muted"));
    }
    d.evidence.forEach(function (f) { box.appendChild(findingCard(f)); });

    box.appendChild(heading("Money flow through the network (oldest first)"));
    tableIn(box, [
      { label: "Time", key: "timestamp" },
      { label: "From", render: function (t) { return accountLink(t.source); } },
      { label: "From bank", key: "source_bank" },
      { label: "To", render: function (t) { return accountLink(t.destination); } },
      { label: "To bank", key: "destination_bank" },
      { label: "Amount", numeric: true, render: function (t) { return UI.money(t.amount); } },
      { label: "Status", key: "status" }
    ], d.money_flow, "No transactions found for this network.");

    box.appendChild(heading("Caveats"));
    box.appendChild(caveats(d.caveats));
  }

  // ------------------------------------------------------------------
  // Account investigation
  // ------------------------------------------------------------------
  function openAccount(id) {
    var account = (id || "").trim().toUpperCase();
    if (!/^[A-Z0-9]{3,20}$/.test(account)) {
      UI.setMessage($("account-msg"), "Enter an account ID such as ACC00253.", "error");
      return;
    }
    UI.setMessage($("account-msg"), "", null);
    $("account-input").value = account;
    state.account = account;
    state.network = null;
    setUrl({ account: account });
    UI.request("/api/investigation/accounts/" + encodeURIComponent(account) + "?" + filterQuery()).then(renderAccount)
      .catch(function (err) { showDetailError(err.message); });
  }

  function renderAccount(d) {
    var box = $("detail-body");
    UI.clear(box);
    var p = d.profile;
    box.appendChild(UI.el("h2", "Account " + d.account.account_id));
    var head = UI.el("div", "", "score-head");
    head.appendChild(UI.el("span", Number(p.score).toFixed(1) + " / 100", "score-big"));
    head.appendChild(UI.levelChip(p.level));
    if (p.is_merchant_profile) head.appendChild(UI.el("span", "Busy business or merchant profile", "muted"));
    box.appendChild(head);
    box.appendChild(caseButton("account", d.account.account_id));
    box.appendChild(reviewPanel(d.account.account_id));

    var facts = UI.el("dl", "", "detail-list");
    factRow(facts, "Bank", d.account.bank_name);
    factRow(facts, "Account type", d.account.account_type);
    factRow(facts, "Transactions", UI.num(d.account.transaction_count));
    factRow(facts, "Total sent", UI.money(d.account.total_sent));
    factRow(facts, "Total received", UI.money(d.account.total_received));
    factRow(facts, "Money in rule findings", UI.money(p.flagged_volume));
    box.appendChild(facts);

    box.appendChild(heading("Why this score"));
    var why = UI.el("ul", "", "plain-list");
    p.explanation.forEach(function (line) { why.appendChild(UI.el("li", line)); });
    box.appendChild(why);

    if (p.components.length) {
      box.appendChild(heading("Score breakdown"));
      tableIn(box, [
        { label: "Component", key: "label" },
        { label: "Points", numeric: true, render: function (c) { return Number(c.points).toFixed(1); } },
        { label: "Max", numeric: true, key: "max_points" },
        { label: "Detail", key: "detail" }
      ], p.components, "No points counted.");
    }

    box.appendChild(heading("Networks"));
    if (!d.networks.length) {
      box.appendChild(UI.el("p", "This account is not part of a reported network.", "muted"));
    } else {
      var nets = UI.el("p");
      d.networks.forEach(function (n, i) {
        var link = UI.el("a", n.network_id);
        link.href = "#";
        link.addEventListener("click", function (event) { event.preventDefault(); openNetwork(n.network_id); });
        nets.appendChild(link);
        if (i < d.networks.length - 1) nets.appendChild(document.createTextNode(", "));
      });
      box.appendChild(nets);
    }

    box.appendChild(heading("Rule findings"));
    if (!d.findings.length) box.appendChild(UI.el("p", "No rule findings for this account.", "muted"));
    d.findings.forEach(function (f) { box.appendChild(findingCard(f)); });

    box.appendChild(heading("Counterparties"));
    tableIn(box, [
      { label: "Account", render: function (c) { return accountLink(c.account_id); } },
      { label: "Transactions", numeric: true, key: "count" },
      { label: "Sent to", numeric: true, render: function (c) { return UI.money(c.sent_to); } },
      { label: "Received from", numeric: true, render: function (c) { return UI.money(c.received_from); } }
    ], d.counterparties, "No counterparties under these filters.");

    box.appendChild(heading("Transactions"));
    if (d.transactions_truncated) {
      box.appendChild(UI.el("p", "Showing the first " + d.transactions.length + " of " +
        UI.num(d.transactions_total) + " transactions.", "muted"));
    }
    tableIn(box, [
      { label: "Time", key: "timestamp" },
      { label: "From", render: function (t) { return accountLink(t.sender_account_id); } },
      { label: "To", render: function (t) { return accountLink(t.receiver_account_id); } },
      { label: "Amount", numeric: true, render: function (t) { return UI.money(t.amount); } },
      { label: "Status", key: "status" },
      { label: "In a rule finding", render: function (t) { return t.flagged ? "Yes" : "No"; } }
    ], d.transactions, "No transactions for this account.");

    box.appendChild(heading("Caveats"));
    box.appendChild(caveats(d.caveats));
  }

  // Opens a case from the network or account on screen. The API copies the evidence.
  var REVIEW_OPTIONS = [["new", "New"], ["under_review", "Under review"],
                         ["cleared", "Cleared"], ["escalated", "Escalated"]];

  function reviewPanel(accountId) {
    var wrap = UI.el("div", "", "review-box");
    wrap.appendChild(UI.el("h3", "Analyst review"));
    var row = UI.el("div", "", "search-row");
    var select = document.createElement("select");
    select.setAttribute("aria-label", "Review status");
    REVIEW_OPTIONS.forEach(function (pair) {
      var option = document.createElement("option");
      option.value = pair[0];
      option.textContent = pair[1];
      select.appendChild(option);
    });
    var note = document.createElement("input");
    note.type = "text";
    note.maxLength = 1000;
    note.placeholder = "Note (optional)";
    note.setAttribute("aria-label", "Review note");
    var save = UI.el("button", "Save review", "btn btn-small");
    save.type = "button";
    var msg = UI.el("span", "", "muted");
    row.appendChild(select);
    row.appendChild(note);
    row.appendChild(save);
    wrap.appendChild(row);
    wrap.appendChild(msg);

    fetch("/api/risk/accounts/" + encodeURIComponent(accountId) + "/review")
      .then(function (r) { return r.json(); })
      .then(function (body) {
        select.value = body.status;
        note.value = body.note || "";
      })
      .catch(function () { UI.setMessage(msg, "Could not load the review status.", "error"); });

    save.addEventListener("click", function () {
      save.disabled = true;
      UI.setMessage(msg, "Saving...", null);
      fetch("/api/risk/accounts/" + encodeURIComponent(accountId) + "/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: select.value, note: note.value })
      }).then(function (response) {
        return response.json().then(function (body) { return { ok: response.ok, body: body }; });
      }).then(function (result) {
        save.disabled = false;
        if (!result.ok) { UI.setMessage(msg, result.body.error || "Could not save.", "error"); return; }
        UI.setMessage(msg, "Saved at " + result.body.updated_at.replace("T", " ") + ".", "ok");
      }).catch(function () {
        save.disabled = false;
        UI.setMessage(msg, "Could not save. Check that the server is running.", "error");
      });
    });
    return wrap;
  }

  function caseButton(sourceType, sourceId) {
    var wrap = UI.el("div", "", "action-row");
    var button = UI.el("button", "Open a case from this " + sourceType, "btn btn-small");
    button.type = "button";
    var msg = UI.el("span", "", "muted");
    button.addEventListener("click", function () {
      button.disabled = true;
      UI.setMessage(msg, "Creating case...", null);
      fetch("/api/cases", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_type: sourceType, source_id: sourceId })
      }).then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (data) {
          if (!response.ok) throw new Error(data.error || "Request failed (" + response.status + ")");
          return data;
        });
      }).then(function (data) {
        msg.textContent = "Case " + data.case.case_id + " created. ";
        msg.className = "msg-ok";
        var link = UI.el("a", "Open the case \u2192");
        link.href = "/cases/" + encodeURIComponent(data.case.case_id);
        msg.appendChild(link);
        (data.warnings || []).forEach(function (w) { msg.appendChild(document.createTextNode(" " + w)); });
      }).catch(function (err) {
        UI.setMessage(msg, "Case not created: " + err.message, "error");
        button.disabled = false;
      });
    });
    wrap.appendChild(button);
    wrap.appendChild(msg);
    return wrap;
  }

  function showDetailError(message) {
    var box = $("detail-body");
    UI.clear(box);
    box.appendChild(UI.el("p", "Could not load this view: " + message, "msg-error"));
  }

  // ------------------------------------------------------------------
  // Startup
  // ------------------------------------------------------------------
  function showEmpty(message) {
    $("investigation-body").hidden = true;
    var box = $("empty-box");
    box.hidden = false;
    UI.clear(box);
    var panel = UI.el("section", "", "empty-state");
    panel.appendChild(UI.el("p", message));
    var link = UI.el("a", "Go to the dataset page to generate one \u2192");
    link.href = "/dataset";
    panel.appendChild(link);
    box.appendChild(panel);
  }

  function loadBanks() {
    return UI.request("/api/dataset/summary").then(function (summary) {
      if (!summary.generated) return false;
      var select = $("f-bank");
      summary.bank_overview.forEach(function (bank) {
        var option = UI.el("option", bank.bank_name + " (" + bank.bank_id + ")");
        option.value = bank.bank_id;
        select.appendChild(option);
      });
      return true;
    });
  }

  function init() {
    var params = new URLSearchParams(window.location.search);
    loadBanks().then(function (generated) {
      if (!generated) {
        showEmpty("No dataset yet. Generate a synthetic dataset before opening investigations.");
        return;
      }
      loadNetworks().then(function () {
        if (params.get("account")) {
          openAccount(params.get("account"));
        } else if (params.get("network")) {
          openNetwork(params.get("network"));
        } else if (state.networks.length) {
          openNetwork(state.networks[0].network_id);
        }
      });
    }).catch(function (err) {
      showEmpty("The investigation page could not load: " + err.message);
    });

    $("filter-form").addEventListener("submit", function (event) {
      event.preventDefault();
      loadNetworks().then(function () {
        if (state.account) openAccount(state.account);
        else if (state.network) openNetwork(state.network.network_id);
      });
    });
    $("reset-btn").addEventListener("click", function () {
      $("filter-form").reset();
      loadNetworks();
    });
    $("account-form").addEventListener("submit", function (event) {
      event.preventDefault();
      openAccount($("account-input").value);
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
