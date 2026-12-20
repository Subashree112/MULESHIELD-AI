/* MULESHIELD AI - one investigation case. Changes go through the case API;
   the page reloads the case after each change, so the screen always matches the stored record. */
(function () {
  "use strict";
  var UI = window.MULESHIELD_UI;
  var $ = UI.$;
  var script = document.currentScript || document.querySelector("script[data-case-id]");
  var caseId = script ? script.getAttribute("data-case-id") : "";
  var current = null;

  var STATUS_BUTTON = {
    open: "Reopen as open", under_investigation: "Start investigation",
    escalated: "Escalate", closed: "Close case"
  };

  function statusLabel(s) { return (s || "").replace(/_/g, " "); }

  function send(method, url, body) {
    return fetch(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body)
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) throw new Error(data.error || "Request failed (" + response.status + ")");
        return data;
      });
    });
  }

  function renderFacts(c) {
    var list = $("case-facts");
    UI.clear(list);
    var rows = [
      ["Case ID", c.case_id],
      ["Status", statusLabel(c.status)],
      ["Severity", UI.LEVEL_LABEL[c.severity] || c.severity],
      ["Opened from", c.source_type + " " + c.source_id],
      ["Created", c.created_at],
      ["Last updated", c.updated_at],
      ["Closed", c.closed_at || "-"]
    ];
    rows.forEach(function (r) {
      list.appendChild(UI.el("dt", r[0]));
      list.appendChild(UI.el("dd", r[1]));
    });
  }

  function renderStatusActions(detail) {
    var box = $("status-actions");
    UI.clear(box);
    detail.allowed_statuses.forEach(function (s) {
      var button = UI.el("button", STATUS_BUTTON[s] || ("Move to " + statusLabel(s)), "btn btn-small");
      button.type = "button";
      button.addEventListener("click", function () { changeStatus(s); });
      box.appendChild(button);
    });
    if (!detail.allowed_statuses.length) box.appendChild(UI.el("p", "No status changes are available.", "muted"));
  }

  function changeStatus(status) {
    UI.setMessage($("status-msg"), "Updating status...", null);
    send("POST", "/api/cases/" + encodeURIComponent(caseId) + "/status", { status: status })
      .then(function () { UI.setMessage($("status-msg"), "Status updated.", "ok"); load(); })
      .catch(function (err) { UI.setMessage($("status-msg"), err.message, "error"); });
  }

  function renderRisk(detail) {
    var box = $("risk-box");
    UI.clear(box);
    var risk = detail.snapshot.risk || {};
    var head = UI.el("div", "", "score-head");
    if (risk.score !== null && risk.score !== undefined) {
      head.appendChild(UI.el("span", Number(risk.score).toFixed(1) + " / 100", "score-big"));
    }
    head.appendChild(UI.levelChip(risk.level || "none"));
    box.appendChild(head);
    var ul = UI.el("ul", "", "plain-list");
    (risk.explanation || []).forEach(function (line) { ul.appendChild(UI.el("li", line)); });
    box.appendChild(ul);
    if (detail.snapshot.dataset_generated_at) {
      box.appendChild(UI.el("p", "Dataset generated " + detail.snapshot.dataset_generated_at + ".", "muted"));
    }
  }

  function renderAccounts(detail) {
    var accounts = detail.snapshot.accounts || [];
    UI.renderTable($("accounts-table"), [
      { label: "Account", render: function (a) {
          var link = UI.el("a", a.account_id);
          link.href = "/investigation?account=" + encodeURIComponent(a.account_id);
          return link;
        } },
      { label: "Bank", key: "bank_name" },
      { label: "Risk", render: function (a) { return UI.levelChip(a.level); } },
      { label: "Score", numeric: true, render: function (a) { return a.score === null ? "-" : Number(a.score).toFixed(1); } }
    ], accounts, "No accounts are linked to this case.");
  }

  function renderEvidence(detail) {
    UI.renderTable($("evidence-table"), [
      { label: "Type", key: "link_type" },
      { label: "Reference", key: "ref_id" },
      { label: "Source", key: "source" },
      { label: "Explanation", key: "explanation" },
      { label: "Captured", key: "captured_at" }
    ], detail.links, "No evidence is attached yet.");
  }

  function renderTimeline(detail) {
    var txns = detail.links.filter(function (l) { return l.link_type === "transaction"; })
      .map(function (l) { return l.data; })
      .sort(function (a, b) { return (a.timestamp + a.transaction_id) < (b.timestamp + b.transaction_id) ? -1 : 1; });
    UI.renderTable($("timeline-table"), [
      { label: "Time", key: "timestamp" },
      { label: "From", key: "sender_account_id" },
      { label: "To", key: "receiver_account_id" },
      { label: "Amount", numeric: true, render: function (t) { return UI.money(t.amount); } },
      { label: "Status", key: "status" }
    ], txns, "No transactions are linked to this case.");
  }

  function renderNotes(detail) {
    var list = $("note-list");
    UI.clear(list);
    if (!detail.notes.length) {
      list.appendChild(UI.el("li", "No notes yet.", "muted"));
      return;
    }
    detail.notes.slice().reverse().forEach(function (n) {
      var li = UI.el("li");
      li.appendChild(UI.el("span", n.created_at.replace("T", " "), "note-meta"));
      li.appendChild(UI.el("span", n.message));
      list.appendChild(li);
    });
  }

  function renderActivity(detail) {
    UI.renderTable($("activity-table"), [
      { label: "Time", key: "created_at" },
      { label: "Event", render: function (e) { return e.event_type.replace(/_/g, " "); } },
      { label: "Detail", key: "message" }
    ], detail.events.slice().reverse(), "No activity recorded.");
  }

  function renderCaveats(detail) {
    var ul = $("caveat-list");
    UI.clear(ul);
    (detail.snapshot.caveats || []).forEach(function (text) { ul.appendChild(UI.el("li", text)); });
  }

  function render(detail) {
    current = detail;
    var c = detail.case;
    $("case-title").textContent = c.title;
    $("case-id-line").textContent = c.case_id;
    $("e-title").value = c.title;
    $("e-description").value = c.description || "";
    $("e-severity").value = c.severity;
    $("report-pdf").href = "/api/cases/" + encodeURIComponent(caseId) + "/report.pdf";
    $("report-json").href = "/api/cases/" + encodeURIComponent(caseId) + "/report.json";
    renderFacts(c);
    renderStatusActions(detail);
    renderRisk(detail);
    renderAccounts(detail);
    renderEvidence(detail);
    renderTimeline(detail);
    renderNotes(detail);
    renderActivity(detail);
    renderCaveats(detail);
  }

  function load() {
    return UI.request("/api/cases/" + encodeURIComponent(caseId)).then(function (detail) {
      $("empty-box").hidden = true;
      $("case-body").hidden = false;
      render(detail);
      return detail;
    }).catch(function (err) {
      $("case-body").hidden = true;
      var box = $("empty-box");
      box.hidden = false;
      UI.clear(box);
      box.appendChild(UI.el("section", "", "empty-state"));
      box.firstChild.appendChild(UI.el("p", "This case could not be opened: " + err.message));
      var link = UI.el("a", "Back to all cases \u2192");
      link.href = "/cases";
      box.firstChild.appendChild(link);
    });
  }

  function init() {
    $("edit-form").addEventListener("submit", function (event) {
      event.preventDefault();
      UI.setMessage($("edit-msg"), "Saving...", null);
      send("PATCH", "/api/cases/" + encodeURIComponent(caseId), {
        title: $("e-title").value.trim(),
        description: $("e-description").value.trim(),
        severity: $("e-severity").value
      }).then(function () { UI.setMessage($("edit-msg"), "Saved.", "ok"); load(); })
        .catch(function (err) { UI.setMessage($("edit-msg"), err.message, "error"); });
    });
    $("note-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var text = $("n-text").value.trim();
      if (!text) { UI.setMessage($("note-msg"), "Write a note first.", "error"); return; }
      send("POST", "/api/cases/" + encodeURIComponent(caseId) + "/notes", { note: text })
        .then(function () { $("n-text").value = ""; UI.setMessage($("note-msg"), "Note added.", "ok"); load(); })
        .catch(function (err) { UI.setMessage($("note-msg"), err.message, "error"); });
    });
    $("evidence-form").addEventListener("submit", function (event) {
      event.preventDefault();
      send("POST", "/api/cases/" + encodeURIComponent(caseId) + "/evidence", {
        link_type: $("v-type").value, ref_id: $("v-ref").value.trim()
      }).then(function () {
        $("v-ref").value = "";
        UI.setMessage($("evidence-msg"), "Evidence attached.", "ok");
        load();
      }).catch(function (err) { UI.setMessage($("evidence-msg"), err.message, "error"); });
    });
    load();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
