/* MULESHIELD AI - transaction timeline. Rows come from /api/timeline. */
(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;
  var $ = UI.$;
  var LIMIT = 50;
  var state = { offset: 0, count: 0 };

  var HIGHLIGHT_LABEL = {
    rapid_pass_through: "Rapid pass-through",
    circular_flow: "Circular flow",
    funnel: "Funnel"
  };

  function query(offset) {
    return UI.queryString({
      account_id: $("f-account").value.trim(),
      network_id: $("f-network").value,
      pattern: $("f-pattern").value,
      min_risk: $("f-risk").value,
      bank_id: $("f-bank").value,
      start_date: $("f-start").value,
      end_date: $("f-end").value,
      limit: LIMIT,
      offset: offset
    });
  }

  function accountLink(id) {
    var a = UI.el("a", id);
    a.href = "/investigation?account=" + encodeURIComponent(id);
    return a;
  }

  function highlightTags(item) {
    var wrap = UI.el("span", "", "tag-row");
    item.highlights.forEach(function (h) {
      wrap.appendChild(UI.el("span", HIGHLIGHT_LABEL[h] || h, "tag tag-highlight"));
    });
    if (!item.highlights.length) wrap.appendChild(UI.el("span", "Reported pattern", "muted"));
    return wrap;
  }

  function renderRows(body) {
    UI.renderTable($("timeline-table"), [
      { label: "Time", key: "timestamp" },
      { label: "Source", render: function (t) { return accountLink(t.source); } },
      { label: "Source bank", key: "source_bank" },
      { label: "Destination", render: function (t) { return accountLink(t.destination); } },
      { label: "Destination bank", key: "destination_bank" },
      { label: "Amount", numeric: true, render: function (t) { return UI.money(t.amount); } },
      { label: "Status", key: "status" },
      { label: "Risk", render: function (t) { return UI.levelChip(t.risk_level); } },
      { label: "Evidence", render: highlightTags },
      { label: "Network", render: function (t) { return t.network_ids.join(", ") || "-"; } }
    ], body.items, "No suspicious transactions match these filters.");

    var from = body.count ? body.offset + 1 : 0;
    var to = Math.min(body.offset + body.limit, body.count);
    $("count-info").textContent = UI.num(body.count) + " transaction(s)";
    $("page-info").textContent = "Showing " + UI.num(from) + " to " + UI.num(to) + " of " + UI.num(body.count);
    $("prev-btn").disabled = body.offset <= 0;
    $("next-btn").disabled = body.offset + body.limit >= body.count;
    $("timeline-note").textContent = body.note;
  }

  function load(offset) {
    state.offset = offset || 0;
    UI.setMessage($("filter-msg"), "Loading...", null);
    return UI.request("/api/timeline?" + query(state.offset)).then(function (body) {
      state.count = body.count;
      renderRows(body);
      UI.setMessage($("filter-msg"), "", null);
    }).catch(function (err) {
      UI.setMessage($("filter-msg"), "Could not load the timeline: " + err.message, "error");
    });
  }

  function loadNetworkOptions() {
    var select = $("f-network");
    var keep = select.value;
    return UI.request("/api/investigation/networks?" + UI.queryString({
      bank_id: $("f-bank").value, min_risk: $("f-risk").value,
      start_date: $("f-start").value, end_date: $("f-end").value
    })).then(function (body) {
      while (select.options.length > 1) select.remove(1);
      body.networks.forEach(function (n) {
        var option = UI.el("option", n.network_id + " \u00b7 " + n.account_count + " accounts");
        option.value = n.network_id;
        select.appendChild(option);
      });
      select.value = keep;
    }).catch(function () { /* the network list is optional */ });
  }

  function loadBanks() {
    return UI.request("/api/dataset/summary").then(function (summary) {
      if (!summary.generated) return false;
      summary.bank_overview.forEach(function (bank) {
        var option = UI.el("option", bank.bank_name + " (" + bank.bank_id + ")");
        option.value = bank.bank_id;
        $("f-bank").appendChild(option);
      });
      return true;
    });
  }

  function showEmpty(message) {
    $("timeline-body").hidden = true;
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

  function init() {
    var params = new URLSearchParams(window.location.search);
    if (params.get("account")) $("f-account").value = params.get("account");
    if (params.get("network")) $("f-network").dataset.pending = params.get("network");

    loadBanks().then(function (generated) {
      if (!generated) {
        showEmpty("No dataset yet. Generate a synthetic dataset to see the timeline.");
        return;
      }
      return loadNetworkOptions().then(function () {
        if ($("f-network").dataset.pending) {
          $("f-network").value = $("f-network").dataset.pending;
        }
        return load(0);
      });
    }).catch(function (err) {
      showEmpty("The timeline could not load: " + err.message);
    });

    $("filter-form").addEventListener("submit", function (event) {
      event.preventDefault();
      loadNetworkOptions().then(function () { load(0); });
    });
    $("reset-btn").addEventListener("click", function () {
      $("filter-form").reset();
      loadNetworkOptions().then(function () { load(0); });
    });
    $("prev-btn").addEventListener("click", function () { load(Math.max(0, state.offset - LIMIT)); });
    $("next-btn").addEventListener("click", function () { load(state.offset + LIMIT); });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
