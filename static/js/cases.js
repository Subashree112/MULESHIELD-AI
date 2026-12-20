/* MULESHIELD AI - case list, case dashboard and case creation. */
(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;
  var $ = UI.$;
  var LIMIT = 25;
  var state = { offset: 0 };

  function statusLabel(s) { return (s || "").replace(/_/g, " "); }

  function statusPill(status) {
    var pill = UI.el("span", statusLabel(status), "status-pill " + status);
    return pill;
  }

  function caseLink(id, title) {
    var a = UI.el("a", title || id);
    a.href = "/cases/" + encodeURIComponent(id);
    return a;
  }

  function renderSummary(s) {
    $("k-total").textContent = UI.num(s.total);
    $("k-open").textContent = UI.num(s.open);
    $("k-escalated").textContent = UI.num(s.escalated);
    $("k-closed").textContent = UI.num(s.closed);
    $("k-critical").textContent = UI.num(s.critical_open);
  }

  function renderActivity(items) {
    var list = $("activity-list");
    UI.clear(list);
    if (!items.length) {
      var empty = UI.el("li", "No case activity yet. Open a case to start the log.", "muted");
      list.appendChild(empty);
      return;
    }
    items.forEach(function (e) {
      var li = UI.el("li");
      li.appendChild(caseLink(e.case_id, e.title));
      li.appendChild(UI.el("span", e.created_at.replace("T", " ") + " \u00b7 " + e.event_type.replace(/_/g, " "), "note-meta"));
      li.appendChild(UI.el("span", e.message, "muted"));
      list.appendChild(li);
    });
  }

  function renderCases(body) {
    UI.renderTable($("case-table"), [
      { label: "Case", render: function (c) { return caseLink(c.case_id, c.case_id); } },
      { label: "Title", key: "title" },
      { label: "Severity", render: function (c) { return UI.levelChip(c.severity); } },
      { label: "Status", render: function (c) { return statusPill(c.status); } },
      { label: "Source", render: function (c) { return c.source_type + " " + c.source_id; } },
      { label: "Created", key: "created_at" },
      { label: "Updated", key: "updated_at" }
    ], body.cases, "No cases match these filters.");
    var from = body.count ? body.offset + 1 : 0;
    var to = Math.min(body.offset + body.limit, body.count);
    $("page-info").textContent = "Showing " + UI.num(from) + " to " + UI.num(to) + " of " + UI.num(body.count);
    $("prev-btn").disabled = body.offset <= 0;
    $("next-btn").disabled = body.offset + body.limit >= body.count;
  }

  function filterQuery(offset) {
    return UI.queryString({
      status: $("f-status").value, severity: $("f-severity").value,
      date_from: $("f-from").value, date_to: $("f-to").value,
      q: $("f-q").value.trim(), limit: LIMIT, offset: offset
    });
  }

  function loadCases(offset) {
    state.offset = offset || 0;
    UI.setMessage($("filter-msg"), "Loading cases...", null);
    return UI.request("/api/cases?" + filterQuery(state.offset)).then(function (body) {
      renderCases(body);
      UI.setMessage($("filter-msg"), "", null);
    }).catch(function (err) {
      UI.setMessage($("filter-msg"), "Could not load cases: " + err.message, "error");
    });
  }

  function loadSummary() {
    return UI.request("/api/cases/summary").then(function (s) {
      renderSummary(s);
      renderActivity(s.recent_activity);
    }).catch(function (err) {
      UI.setMessage($("create-msg"), "Could not load the case summary: " + err.message, "error");
    });
  }

  function createCase(event) {
    event.preventDefault();
    var body = {
      source_type: $("c-source-type").value,
      source_id: $("c-source-id").value.trim(),
      title: $("c-title").value.trim(),
      description: $("c-description").value.trim(),
      severity: $("c-severity").value
    };
    var box = $("create-msg");
    UI.setMessage(box, "Creating case...", null);
    fetch("/api/cases", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) throw new Error(data.error || "Request failed (" + response.status + ")");
        return data;
      });
    }).then(function (data) {
      UI.setMessage(box, "Case " + data.case.case_id + " created with " + data.links.length + " evidence item(s).", "ok");
      var link = UI.el("a", "Open case " + data.case.case_id + " \u2192", "msg-link");
      link.href = "/cases/" + encodeURIComponent(data.case.case_id);
      box.appendChild(document.createElement("br"));
      box.appendChild(link);
      (data.warnings || []).forEach(function (w) { box.appendChild(UI.el("p", w, "muted")); });
      $("create-form").reset();
      loadSummary();
      loadCases(0);
    }).catch(function (err) {
      UI.setMessage(box, "Case not created: " + err.message, "error");
    });
  }

  function showEmpty(message) {
    var box = $("empty-box");
    box.hidden = false;
    UI.clear(box);
    box.appendChild(UI.el("p", message, "muted"));
  }

  function init() {
    loadSummary();
    loadCases(0);
    $("create-form").addEventListener("submit", createCase);
    $("filter-form").addEventListener("submit", function (e) { e.preventDefault(); loadCases(0); });
    $("reset-btn").addEventListener("click", function () { $("filter-form").reset(); loadCases(0); });
    $("prev-btn").addEventListener("click", function () { loadCases(Math.max(0, state.offset - LIMIT)); });
    $("next-btn").addEventListener("click", function () { loadCases(state.offset + LIMIT); });
    UI.request("/api/dataset/summary").then(function (s) {
      if (!s.generated) showEmpty("No dataset yet. Generate one on the Dataset page before opening a case.");
    }).catch(function () { /* optional hint only */ });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
