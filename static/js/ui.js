/* MULESHIELD AI - small helpers shared by the investigation and case pages.
   Plain DOM code with no libraries. Text is always set with textContent,
   never as HTML, so data from the server cannot inject markup. */
(function () {
  "use strict";

  var LEVEL_LABEL = { low: "Low", medium: "Medium", high: "High", critical: "Critical", none: "Not scored" };

  function $(id) { return document.getElementById(id); }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function num(value) {
    if (value === null || value === undefined || value === "") return "-";
    return Number(value).toLocaleString("en-IN");
  }

  function money(value) {
    if (value === null || value === undefined || value === "") return "-";
    return "INR " + Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function pct(value) {
    if (value === null || value === undefined) return "n/a";
    return (100 * Number(value)).toFixed(1) + "%";
  }

  function levelChip(level) {
    var chip = el("span", LEVEL_LABEL[level] || level || "-", "chip level-" + (level || "none"));
    if (!LEVEL_LABEL[level]) chip.className = "chip";
    return chip;
  }

  function queryString(params) {
    var out = new URLSearchParams();
    Object.keys(params || {}).forEach(function (key) {
      var value = params[key];
      if (value !== null && value !== undefined && String(value) !== "") out.append(key, String(value));
    });
    return out.toString();
  }

  // Fetches JSON. Non-2xx responses reject with the server's error message.
  function request(url) {
    return fetch(url).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok) {
          var error = new Error(body.error || ("Request failed (" + response.status + ")"));
          error.status = response.status;
          throw error;
        }
        return body;
      });
    });
  }

  function setMessage(node, text, kind) {
    if (!node) return;
    node.textContent = text || "";
    node.className = kind ? "msg-" + kind : "muted";
  }

  // columns: [{ label, render(row) -> string or Node, numeric: bool }]
  function renderTable(table, columns, rows, emptyText, onRowClick) {
    clear(table);
    var head = el("thead");
    var headRow = el("tr");
    columns.forEach(function (col) {
      var th = el("th", col.label, col.numeric ? "num" : "");
      th.setAttribute("scope", "col");
      headRow.appendChild(th);
    });
    head.appendChild(headRow);
    table.appendChild(head);

    var body = el("tbody");
    if (!rows.length) {
      var emptyRow = el("tr");
      var cell = el("td", emptyText || "No rows to show.", "muted");
      cell.colSpan = columns.length;
      emptyRow.appendChild(cell);
      body.appendChild(emptyRow);
    }
    rows.forEach(function (row) {
      var tr = el("tr");
      if (onRowClick) {
        tr.className = "clickable";
        tr.tabIndex = 0;
        tr.addEventListener("click", function () { onRowClick(row); });
        tr.addEventListener("keydown", function (event) {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onRowClick(row); }
        });
      }
      columns.forEach(function (col) {
        var td = el("td", "", col.numeric ? "num" : "");
        var value = col.render ? col.render(row) : row[col.key];
        if (value instanceof Node) td.appendChild(value);
        else td.textContent = value === null || value === undefined ? "-" : String(value);
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
  }

  window.MULESHIELD_UI = {
    $: $, clear: clear, el: el, num: num, money: money, pct: pct,
    levelChip: levelChip, queryString: queryString, request: request,
    setMessage: setMessage, renderTable: renderTable, LEVEL_LABEL: LEVEL_LABEL
  };
})();
