/* MULESHIELD AI - adds the CSRF token to every request that changes data.
   Loaded first on every page, so each fetch() call made by the page scripts is covered. */
(function () {
  var meta = document.querySelector('meta[name="csrf-token"]');
  var token = meta ? meta.getAttribute("content") : "";
  var nativeFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    var options = init || {};
    var method = (options.method || "GET").toUpperCase();
    if (token && method !== "GET" && method !== "HEAD") {
      var headers = new Headers(options.headers || {});
      headers.set("X-CSRF-Token", token);
      options.headers = headers;
    }
    return nativeFetch(input, options);
  };
})();
