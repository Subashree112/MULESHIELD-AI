/* MULESHIELD AI - synthetic dataset page.
   Tables are built with textContent, never innerHTML, so no data is run as code. */

(function () {
  "use strict";

  var PAGE_SIZE = 25;
  var state = {
    txnOffset: 0, txnTotal: 0, txnAccount: "",
    accOffset: 0, accTotal: 0, accBank: "",
    generated: false
  };

  function $(id) { return document.getElementById(id); }

  function money(value) {
    return "INR " + Number(value || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  }

  function number(value) {
    return Number(value || 0).toLocaleString("en-IN");
  }

  function makeCell(tag, text, className) {
    var cell = document.createElement(tag);
    cell.textContent = text === null || text === undefined ? "" : String(text);
    if (className) cell.className = className;
    return cell;
  }

  // columns: [{key, label, format?, numeric?}]
  function renderTable(table, columns, rows, emptyText) {
    while (table.firstChild) table.removeChild(table.firstChild);
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    columns.forEach(function (col) { headRow.appendChild(makeCell("th", col.label)); });
    head.appendChild(headRow);
    table.appendChild(head);

    var body = document.createElement("tbody");
    if (!rows.length) {
      var emptyRow = document.createElement("tr");
      var emptyCell = makeCell("td", emptyText || "No rows to show.", "muted");
      emptyCell.colSpan = columns.length;
      emptyRow.appendChild(emptyCell);
      body.appendChild(emptyRow);
    }
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      columns.forEach(function (col) {
        var raw = row[col.key];
        var text = col.format ? col.format(raw) : raw;
        tr.appendChild(makeCell("td", text, col.numeric ? "num" : ""));
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
  }

  function request(url, options) {
    return fetch(url, options).then(function (response) {
      return response.json().then(function (body) {
        if (!response.ok) {
          throw new Error(body.error || ("Request failed with status " + response.status));
        }
        return body;
      });
    });
  }

  function setMessage(text, cssClass) {
    var el = $("generate-msg");
    el.textContent = text;
    el.className = cssClass || "muted";
  }

  function renderSummary(summary) {
    state.generated = summary.generated;
    if (!summary.generated) {
      setMessage(summary.message, "muted");
      ["stat-accounts", "stat-transactions", "stat-banks", "stat-volume",
       "stat-range", "stat-completed"].forEach(function (id) { $(id).textContent = "-"; });
      renderTable($("bank-table"), [], [], "No dataset yet.");
      renderTable($("status-table"), [], [], "No dataset yet.");
      renderTable($("scenario-table"), [], [], "No dataset yet.");
      return;
    }
    var c = summary.counts;
    $("stat-accounts").textContent = number(c.accounts);
    $("stat-transactions").textContent = number(c.transactions);
    $("stat-banks").textContent = number(c.banks);
    $("stat-volume").textContent = money(summary.total_volume);
    $("stat-range").textContent = summary.date_range.first
      ? summary.date_range.first.slice(0, 10) + " to " + summary.date_range.last.slice(0, 10)
      : "-";
    var completed = summary.status_counts.completed || 0;
    var totalTxn = c.transactions || 1;
    $("stat-completed").textContent = (100 * completed / totalTxn).toFixed(1) + "%";

    renderTable($("bank-table"), [
      { key: "bank_name", label: "Bank" },
      { key: "accounts", label: "Accounts", numeric: true, format: number },
      { key: "outgoing_count", label: "Sent", numeric: true, format: number },
      { key: "outgoing_volume", label: "Sent volume", numeric: true, format: money },
      { key: "incoming_count", label: "Received", numeric: true, format: number }
    ], summary.bank_overview);

    var statusRows = Object.keys(summary.status_counts).map(function (key) {
      return { status: key, count: summary.status_counts[key] };
    });
    renderTable($("status-table"), [
      { key: "status", label: "Status" },
      { key: "count", label: "Transactions", numeric: true, format: number }
    ], statusRows);

    var scenarioRows = Object.keys(summary.scenario_counts).map(function (key) {
      return { scenario: key, accounts: summary.scenario_counts[key] };
    });
    renderTable($("scenario-table"), [
      { key: "scenario", label: "Scenario" },
      { key: "accounts", label: "Accounts", numeric: true, format: number }
    ], scenarioRows);
    $("label-total").textContent = "Accounts labelled suspicious by the generator: " +
      number(summary.suspicious_labelled_accounts) + " of " + number(c.accounts) + ".";

    var banks = summary.bank_overview.map(function (b) {
      var option = document.createElement("option");
      option.value = b.bank_id;
      option.textContent = b.bank_name;
      return option;
    });
    var select = $("acc-bank");
    var keep = state.accBank;
    while (select.options.length > 1) select.remove(1);
    banks.forEach(function (option) { select.appendChild(option); });
    select.value = keep;
  }

  function loadSummary() {
    return request("/api/dataset/summary").then(function (summary) {
      renderSummary(summary);
      if (summary.generated) {
        setMessage("Dataset ready. Seed " + summary.settings.seed + ", " +
                   number(summary.counts.accounts) + " accounts.", "msg-ok");
        return Promise.all([loadTransactions(), loadAccounts()]);
      }
    }).catch(function (err) {
      setMessage("Could not load the dataset: " + err.message, "msg-error");
    });
  }

  function loadTransactions() {
    var url = "/api/dataset/transactions?limit=" + PAGE_SIZE + "&offset=" + state.txnOffset;
    if (state.txnAccount) url += "&account_id=" + encodeURIComponent(state.txnAccount);
    return request(url).then(function (data) {
      state.txnTotal = data.total;
      renderTable($("txn-table"), [
        { key: "transaction_id", label: "Transaction" },
        { key: "timestamp", label: "Time" },
        { key: "sender_account_id", label: "From account" },
        { key: "sender_bank_id", label: "From bank" },
        { key: "receiver_account_id", label: "To account" },
        { key: "receiver_bank_id", label: "To bank" },
        { key: "amount", label: "Amount", numeric: true, format: money },
        { key: "channel", label: "Channel" },
        { key: "status", label: "Status" }
      ], data.rows, "No transactions match this filter.");
      updatePager("txn", data.total);
    });
  }

  function loadAccounts() {
    var url = "/api/dataset/accounts?limit=" + PAGE_SIZE + "&offset=" + state.accOffset;
    if (state.accBank) url += "&bank_id=" + encodeURIComponent(state.accBank);
    return request(url).then(function (data) {
      state.accTotal = data.total;
      renderTable($("acc-table"), [
        { key: "account_id", label: "Account" },
        { key: "customer_id", label: "Customer" },
        { key: "bank_id", label: "Bank" },
        { key: "account_type", label: "Type" },
        { key: "opened_on", label: "Opened" }
      ], data.rows, "No accounts match this filter.");
      updatePager("acc", data.total);
    });
  }

  function updatePager(prefix, total) {
    var offset = state[prefix + "Offset"];
    var from = total === 0 ? 0 : offset + 1;
    var to = Math.min(offset + PAGE_SIZE, total);
    $(prefix + "-page").textContent = from + "-" + to + " of " + number(total);
    $(prefix + "-prev").disabled = offset === 0;
    $(prefix + "-next").disabled = offset + PAGE_SIZE >= total;
  }

  function generate() {
    var button = $("generate-btn");
    button.disabled = true;
    setMessage("Generating... this takes a moment.", "muted");
    request("/api/dataset/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ size: $("size-select").value })
    }).then(function () {
      state.txnOffset = 0;
      state.accOffset = 0;
      state.accBank = "";
      return loadSummary();
    }).catch(function (err) {
      setMessage("Generation failed: " + err.message, "msg-error");
    }).then(function () {
      button.disabled = false;
    });
  }

  function bindEvents() {
    $("generate-btn").addEventListener("click", generate);

    $("txn-prev").addEventListener("click", function () {
      state.txnOffset = Math.max(0, state.txnOffset - PAGE_SIZE);
      loadTransactions();
    });
    $("txn-next").addEventListener("click", function () {
      state.txnOffset += PAGE_SIZE;
      loadTransactions();
    });
    $("txn-apply").addEventListener("click", function () {
      state.txnAccount = $("txn-account").value.trim().toUpperCase();
      state.txnOffset = 0;
      loadTransactions();
    });

    $("acc-prev").addEventListener("click", function () {
      state.accOffset = Math.max(0, state.accOffset - PAGE_SIZE);
      loadAccounts();
    });
    $("acc-next").addEventListener("click", function () {
      state.accOffset += PAGE_SIZE;
      loadAccounts();
    });
    $("acc-bank").addEventListener("change", function () {
      state.accBank = this.value;
      state.accOffset = 0;
      loadAccounts();
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    bindEvents();
    loadSummary();
  });
})();
