/* MULESHIELD AI - shared front-end helpers. Checks the health endpoint for the status line. */

(function () {
  "use strict";

  function setText(id, text, cssClass) {
    var el = document.getElementById(id);
    if (!el) return;
    el.textContent = text;
    el.className = cssClass || "";
  }

  function checkHealth() {
    fetch("/api/health")
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        var connected = data.database === "connected";
        setText("db-status", connected ? "Connected" : "Missing",
                connected ? "ok" : "error");
        setText("schema-status", data.schema_version || "-");
        setText("overall-status", data.status === "ok" ? "Ready" : "Check setup",
                data.status === "ok" ? "ok" : "error");
      })
      .catch(function () {
        setText("db-status", "Server unreachable", "error");
        setText("overall-status", "Check setup", "error");
      });
  }

  document.addEventListener("DOMContentLoaded", checkHealth);
})();
