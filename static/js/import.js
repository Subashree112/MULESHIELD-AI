/* MULESHIELD AI - CSV import panel on the Dataset page.
   Every message is written with textContent, so file contents are never run as code. */
(function () {
  "use strict";

  function $(id) { return document.getElementById(id); }

  function text(tag, value, className) {
    var node = document.createElement(tag);
    node.textContent = value === null || value === undefined ? "" : String(value);
    if (className) node.className = className;
    return node;
  }

  function showMessage(kind, message, details) {
    var box = $("import-result");
    box.textContent = "";
    var line = text("p", message, kind === "ok" ? "notice ok" : "notice error");
    box.appendChild(line);
    if (details && details.length) {
      var list = document.createElement("ul");
      list.className = "plain-list";
      details.slice(0, 20).forEach(function (item) {
        list.appendChild(text("li", "Line " + item.line + ": " + item.reason));
      });
      box.appendChild(list);
    }
  }

  function loadHistory() {
    fetch("/api/dataset/imports").then(function (r) { return r.json(); }).then(function (body) {
      var table = $("import-history");
      table.textContent = "";
      var head = document.createElement("tr");
      ["When", "Source", "File", "Accounts", "Transactions", "Rejected rows", "Status"].forEach(function (label) {
        head.appendChild(text("th", label));
      });
      table.appendChild(head);
      if (!body.imports.length) {
        var empty = document.createElement("tr");
        empty.appendChild(text("td", "No imports yet.", "muted"));
        table.appendChild(empty);
        return;
      }
      body.imports.forEach(function (row) {
        var tr = document.createElement("tr");
        tr.appendChild(text("td", row.created_at.replace("T", " ")));
        tr.appendChild(text("td", row.source === "csv" ? "CSV file" : "Generated"));
        tr.appendChild(text("td", row.file_name));
        tr.appendChild(text("td", row.account_count));
        tr.appendChild(text("td", row.transaction_count));
        tr.appendChild(text("td", row.rejected_rows));
        tr.appendChild(text("td", row.is_active ? "Active" : "Replaced"));
        table.appendChild(tr);
      });
    });
  }

  function submit(event) {
    event.preventDefault();
    var txFile = $("import-tx").files[0];
    if (!txFile) {
      showMessage("error", "Choose a transactions CSV file first.");
      return;
    }
    var accFile = $("import-accounts").files[0];
    var form = new FormData();
    form.append("transactions", txFile);
    if (accFile) form.append("accounts", accFile);
    var button = $("import-btn");
    button.disabled = true;
    showMessage("ok", "Importing and running detection. This can take a few seconds for large files.");
    fetch("/api/dataset/import", { method: "POST", body: form }).then(function (response) {
      return response.json().then(function (body) { return { ok: response.ok, body: body }; });
    }).then(function (result) {
      button.disabled = false;
      if (!result.ok) {
        showMessage("error", result.body.error || "The import failed.", result.body.rejected_examples);
        return;
      }
      var info = result.body.import;
      var message = "Imported " + info.transactions.toLocaleString("en-IN") + " transactions across " +
        info.accounts.toLocaleString("en-IN") + " accounts. " + info.rejected.toLocaleString("en-IN") +
        " row(s) rejected. Detection found " + result.body.run.findings + " finding(s).";
      if (info.default_account_type_used) {
        message += " Accounts not listed in an accounts file are treated as individual accounts.";
      }
      showMessage("ok", message, info.rejected_examples);
      loadHistory();
      if (typeof window.reloadDatasetSummary === "function") window.reloadDatasetSummary();
    }).catch(function () {
      button.disabled = false;
      showMessage("error", "The import could not be completed. Check that the server is running.");
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var form = $("import-form");
    if (form) form.addEventListener("submit", submit);
    if ($("import-history")) loadHistory();
  });
})();
