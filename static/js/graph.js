/* MULESHIELD AI - Graph Overview page.
   All text is written with textContent, never innerHTML.
   The map is drawn by Plotly.js, which is bundled in static/js/vendor. */

(function () {
  "use strict";

  var GRAPH_DIV = "graph-plot";
  var NODE_TRACE_INDEX = 2; // traces are: edge lines (0), arrow midpoints (1), accounts (2)
  var state = { nodesById: {}, lastNodeId: null };

  function $(id) { return document.getElementById(id); }

  function money(value) {
    return "INR " + Number(value || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function number(value) { return Number(value || 0).toLocaleString("en-IN"); }
  function percent(value) { return (100 * Number(value || 0)).toFixed(1) + "%"; }

  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }

  function makeCell(tag, text, className) {
    var cell = document.createElement(tag);
    cell.textContent = text === null || text === undefined ? "" : String(text);
    if (className) cell.className = className;
    return cell;
  }

  function renderTable(table, columns, rows, emptyText) {
    clear(table);
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    columns.forEach(function (col) { headRow.appendChild(makeCell("th", col.label)); });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = document.createElement("tbody");
    if (!rows.length) {
      var row = document.createElement("tr");
      var cell = makeCell("td", emptyText || "No data.", "muted");
      cell.colSpan = columns.length;
      row.appendChild(cell);
      body.appendChild(row);
    }
    rows.forEach(function (item) {
      var tr = document.createElement("tr");
      columns.forEach(function (col) {
        var raw = item[col.key];
        tr.appendChild(makeCell("td", col.format ? col.format(raw) : raw, col.numeric ? "num" : ""));
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
  }

  function request(url) {
    return fetch(url).then(function (response) {
      return response.json().then(function (body) {
        if (!response.ok) throw new Error(body.error || ("Request failed with status " + response.status));
        return body;
      });
    });
  }

  // ------------------------------------------------------------------
  // Filters
  // ------------------------------------------------------------------
  function filterParams() {
    var params = new URLSearchParams();
    var fields = {
      bank_id: "f-bank", account_id: "f-account", hops: "f-hops", statuses: "f-status", min_risk: "f-risk",
      min_amount: "f-min", max_amount: "f-max", start_date: "f-start",
      end_date: "f-end", max_nodes: "f-max-nodes"
    };
    Object.keys(fields).forEach(function (key) {
      var value = $(fields[key]).value.trim();
      if (value !== "") params.set(key, value);
    });
    return params;
  }

  function setFilterMessage(text, cssClass) {
    var el = $("filter-msg");
    el.textContent = text;
    el.className = cssClass || "muted";
  }

  function loadBankOptions() {
    return request("/api/dataset/summary").then(function (summary) {
      if (!summary.generated) return;
      var select = $("f-bank");
      summary.bank_overview.forEach(function (bank) {
        var option = document.createElement("option");
        option.value = bank.bank_id;
        option.textContent = bank.bank_name;
        select.appendChild(option);
      });
    }).catch(function () { /* the bank list is optional */ });
  }

  // ------------------------------------------------------------------
  // Loading the graph
  // ------------------------------------------------------------------
  function loadGraph() {
    setFilterMessage("Loading...", "muted");
    var query = filterParams().toString();
    return request("/api/graph/data?" + query).then(function (payload) {
      setFilterMessage("Showing " + number(payload.statistics.accounts) + " accounts and " +
                       number(payload.statistics.transactions) + " transactions.", "msg-ok");
      renderStatistics(payload.statistics);
      payload.graph.min_risk = payload.min_risk;
      renderPlot(payload.graph);
      return payload;
    }).catch(function (err) {
      setFilterMessage("Could not load the graph: " + err.message, "msg-error");
    });
  }

  function renderStatistics(s) {
    $("s-accounts").textContent = number(s.accounts);
    $("s-transactions").textContent = number(s.transactions);
    $("s-volume").textContent = money(s.total_volume);
    $("s-density").textContent = Number(s.density).toFixed(4);
    $("s-degree").textContent = Number(s.average_degree).toFixed(2);
    $("s-components").textContent = number(s.weakly_connected_components);
    $("s-largest").textContent = number(s.largest_component_size);
    $("s-cross").textContent = percent(s.cross_bank_share);

    renderTable($("stats-table"), [
      { key: "measure", label: "Measure" },
      { key: "value", label: "Value", numeric: true }
    ], [
      { measure: "Accounts", value: number(s.accounts) },
      { measure: "Transactions", value: number(s.transactions) },
      { measure: "Total volume", value: money(s.total_volume) },
      { measure: "Density", value: Number(s.density).toFixed(4) },
      { measure: "Average degree (in + out per account)", value: Number(s.average_degree).toFixed(2) },
      { measure: "Weakly connected groups", value: number(s.weakly_connected_components) },
      { measure: "Largest group (accounts)", value: number(s.largest_component_size) },
      { measure: "Strongly connected groups", value: number(s.strongly_connected_components) },
      { measure: "Cross-bank transactions", value: number(s.cross_bank_transactions) },
      { measure: "Cross-bank volume", value: money(s.cross_bank_volume) },
      { measure: "Accounts paying or paid by several banks", value: number(s.accounts_with_multi_bank_counterparties) },
      { measure: "Banks involved", value: number(s.banks_involved) }
    ]);

    renderTable($("bankflow-table"), [
      { key: "from_bank", label: "From bank" },
      { key: "to_bank", label: "To bank" },
      { key: "transactions", label: "Count", numeric: true, format: number },
      { key: "volume", label: "Volume", numeric: true, format: money }
    ], s.bank_flows, "No transactions in this filter.");

    renderTable($("top-table"), [
      { key: "account_id", label: "Account" },
      { key: "bank_name", label: "Bank" },
      { key: "transaction_count", label: "Transactions", numeric: true, format: number },
      { key: "total_sent", label: "Sent", numeric: true, format: money },
      { key: "total_received", label: "Received", numeric: true, format: money }
    ], s.top_accounts, "No accounts in this filter.");
  }

  function renderPlot(graph) {
    state.nodesById = {};
    graph.nodes.forEach(function (node) { state.nodesById[node.account_id] = node; });

    var notice = graph.truncated
      ? "Showing the " + number(graph.shown_nodes) + " most active of " + number(graph.total_nodes) +
        " accounts. Narrow the filters to see more."
      : "";
    $("graph-notice").textContent = notice;

    var plot = document.getElementById(GRAPH_DIV);
    if (typeof Plotly === "undefined") {
      clear(plot);
      plot.appendChild(makeCell("p", "The chart library did not load. Check that static/js/vendor/plotly.min.js exists.", "msg-error"));
      return;
    }
    if (!graph.nodes.length) {
      clear(plot);
      plot.appendChild(makeCell("p", graph.min_risk
        ? "No accounts at " + graph.min_risk + " risk or above under these filters."
        : "No transactions match these filters.", "muted"));
      return;
    }

    var p = graph.plotly;
    var traces = [
      {
        type: "scatter", mode: "lines", x: p.edge.x, y: p.edge.y,
        line: { color: "rgba(226,232,226,0.38)", width: 1 },
        hoverinfo: "skip"
      },
      {
        type: "scatter", mode: "markers", x: p.edge_midpoints.x, y: p.edge_midpoints.y,
        text: p.edge_midpoints.text, hoverinfo: "text",
        marker: { size: 6, color: "rgba(0,0,0,0)" }
      },
      {
        type: "scatter", mode: "markers", x: p.nodes.x, y: p.nodes.y,
        text: p.nodes.text, customdata: p.nodes.customdata, hoverinfo: "text",
        marker: { size: p.nodes.size, color: p.nodes.color, symbol: p.nodes.symbol,
                  line: { color: p.nodes.line_color, width: p.nodes.line_width } }
      }
    ];
    var layout = window.MULESHIELD_THEME.layout({
      showlegend: false,
      hovermode: "closest",
      margin: { l: 10, r: 10, t: 10, b: 10 },
      xaxis: { visible: false },
      yaxis: { visible: false }
    });
    Plotly.react(GRAPH_DIV, traces, layout, { responsive: true, displaylogo: false });
    plot.removeAllListeners && plot.removeAllListeners("plotly_click");
    plot.on("plotly_click", function (event) {
      var point = event.points && event.points[0];
      if (!point || point.curveNumber !== NODE_TRACE_INDEX) return;
      showAccount(point.customdata);
    });
  }

  // ------------------------------------------------------------------
  // Account details
  // ------------------------------------------------------------------
  function showAccount(accountId) {
    var node = state.nodesById[accountId];
    if (!node) return;
    state.lastNodeId = accountId;
    var list = $("detail-list");
    clear(list);
    var rows = [
      ["Account", node.account_id],
      ["Bank", node.bank_name],
      ["Type", node.account_type],
      ["Transactions", number(node.transaction_count)],
      ["Sent", money(node.total_sent)],
      ["Received", money(node.total_received)],
      ["Net flow", money(node.net_flow)],
      ["Incoming / outgoing", node.in_degree + " / " + node.out_degree],
      ["Connected accounts", number(node.connection_count)],
      ["Banks on the other side", number(node.counterparty_bank_count)],
      ["Risk level", node.risk_level === "none" ? "Not scored" : node.risk_level]
    ];
    rows.forEach(function (pair) {
      list.appendChild(makeCell("dt", pair[0]));
      list.appendChild(makeCell("dd", pair[1]));
    });
    $("t-account").value = node.account_id;
    $("p-source").value = node.account_id;
    $("trace-selected").disabled = false;
    var link = $("open-investigation");
    link.href = "/investigation?account=" + encodeURIComponent(node.account_id);
    link.hidden = false;
  }

  // ------------------------------------------------------------------
  // Money tracing and routes
  // ------------------------------------------------------------------
  function renderRoutes(container, items, describe) {
    clear(container);
    if (!items.length) {
      container.appendChild(makeCell("p", "Nothing found with these settings.", "muted"));
      return;
    }
    items.forEach(function (item) {
      var block = document.createElement("div");
      block.className = "route";
      block.appendChild(makeCell("div", describe(item).title, "route-title"));
      block.appendChild(makeCell("div", describe(item).meta, "route-meta"));
      container.appendChild(block);
    });
  }

  function traceMoney(event) {
    if (event) event.preventDefault();
    var params = filterParams();
    params.set("account_id", $("t-account").value.trim());
    params.set("direction", $("t-direction").value);
    params.set("max_hops", $("t-hops").value || "3");
    var box = $("trace-result");
    return request("/api/graph/trace?" + params.toString()).then(function (body) {
      var title = body.reached_count + " accounts reached " +
        (body.direction === "out" ? "after the money left" : "before the money arrived");
      renderRoutes(box, body.reached, function (item) {
        return {
          title: item.account_id + " (" + item.hops + " step" + (item.hops > 1 ? "s" : "") + ")",
          meta: item.path.join(" to ") + " | up to " + money(item.limiting_amount) +
                " | " + item.bank_name
        };
      });
      box.insertBefore(makeCell("div", title, "route-title"), box.firstChild);
    }).catch(function (err) {
      clear(box);
      box.appendChild(makeCell("p", err.message, "msg-error"));
    });
  }

  function findRoutes(event) {
    if (event) event.preventDefault();
    var params = filterParams();
    params.set("source", $("p-source").value.trim());
    params.set("target", $("p-target").value.trim());
    params.set("max_hops", $("p-hops").value || "4");
    var box = $("path-result");
    return request("/api/graph/paths?" + params.toString()).then(function (body) {
      renderRoutes(box, body.routes, function (item) {
        return {
          title: item.path.join(" to ") + " (" + item.hops + " step" + (item.hops > 1 ? "s" : "") + ")",
          meta: "Up to " + money(item.limiting_amount) + " on the smallest step"
        };
      });
      box.insertBefore(makeCell("div", body.route_count + " route(s) found.", "route-title"), box.firstChild);
    }).catch(function (err) {
      clear(box);
      box.appendChild(makeCell("p", err.message, "msg-error"));
    });
  }

  // ------------------------------------------------------------------
  // Wiring
  // ------------------------------------------------------------------
  function bindEvents() {
    $("filter-form").addEventListener("submit", function (event) {
      event.preventDefault();
      loadGraph();
    });
    $("reset-btn").addEventListener("click", function () {
      $("filter-form").reset();
      $("f-max-nodes").value = "200";
      $("f-hops").value = "1";
      loadGraph();
    });
    $("trace-form").addEventListener("submit", traceMoney);
    $("path-form").addEventListener("submit", findRoutes);
    $("trace-selected").addEventListener("click", function () {
      if (state.lastNodeId) {
        $("t-direction").value = "out";
        traceMoney(null);
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    bindEvents();
    loadBankOptions().then(loadGraph);
  });
})();
