/* MULESHIELD AI - shared chart theme (grey and green palette).
   Loaded before page scripts. Gives Plotly charts readable text on the dark background. */
(function () {
  "use strict";
  var PALETTE = {
    charcoal: "#202522", slate: "#343B36", forest: "#527A5A", sage: "#75A77C",
    mint: "#A6C9A5", softGrey: "#E2E8E2", text: "#F5F7F5", muted: "#AEB8AF"
  };
  window.MULESHIELD_THEME = {
    palette: PALETTE,
    colourway: [PALETTE.mint, PALETTE.sage, PALETTE.forest, PALETTE.softGrey, PALETTE.muted],
    // Suspicious and normal groups are always drawn in these two colours.
    suspicious: PALETTE.mint,
    normal: PALETTE.forest,
    // Layout defaults that every chart should use.
    layout: function (extra) {
      var base = {
        paper_bgcolor: "rgba(0,0,0,0)",
        plot_bgcolor: "rgba(0,0,0,0)",
        font: { family: "Segoe UI, system-ui, Arial, sans-serif", color: PALETTE.text, size: 12 },
        colorway: [PALETTE.mint, PALETTE.sage, PALETTE.forest, PALETTE.softGrey, PALETTE.muted],
        xaxis: { gridcolor: "rgba(226,232,226,0.10)", zerolinecolor: "rgba(226,232,226,0.18)", linecolor: "rgba(226,232,226,0.22)", tickfont: { color: PALETTE.muted } },
        yaxis: { gridcolor: "rgba(226,232,226,0.10)", zerolinecolor: "rgba(226,232,226,0.18)", linecolor: "rgba(226,232,226,0.22)", tickfont: { color: PALETTE.muted } },
        legend: { font: { color: PALETTE.softGrey } },
        hoverlabel: { bgcolor: PALETTE.slate, bordercolor: PALETTE.sage, font: { color: PALETTE.text } }
      };
      return mergeDeep(base, extra || {});
    },
    // Green sequential scale for heatmaps: dark to light.
    scale: [[0, PALETTE.slate], [0.5, PALETTE.forest], [1, PALETTE.mint]]
  };

  function mergeDeep(a, b) {
    var out = Object.assign({}, a);
    Object.keys(b || {}).forEach(function (k) {
      if (b[k] && typeof b[k] === "object" && !Array.isArray(b[k]) && a[k] && typeof a[k] === "object") {
        out[k] = mergeDeep(a[k], b[k]);
      } else {
        out[k] = b[k];
      }
    });
    return out;
  }
})();
