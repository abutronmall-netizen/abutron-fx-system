/* ABUTRON APEX — v1.14 operator status chip (display only). */
(() => {
  "use strict";
  const root = document.getElementById("fpV9OperatorChip");
  if (!root) return;
  const chip = (text, state) => {
    const el = document.createElement("span");
    el.className = "fpv9-chip-item";
    if (state) el.dataset.state = state;
    el.textContent = text;
    return el;
  };
  const fraction = (count, cap) => {
    if (count == null || cap == null) return "—";
    return String(count) + "/" + String(cap);
  };
  function render(data) {
    root.replaceChildren();
    if (!data || data.available !== true || data.schema !== "abutron.apex.operator.fp_v9_status_chip.v1") {
      const p = document.createElement("p");
      p.className = "fpv9-chip-missing";
      p.textContent = "Operator status unavailable.";
      root.appendChild(p);
      return;
    }
    const writer = data.writer || {};
    const label = writer.label && writer.label !== "unknown" ? writer.label : "writer";
    const prefix = writer.sha256_prefix ? " " + writer.sha256_prefix : "";
    root.appendChild(chip("Writer sha " + label + prefix, writer.label === "v1.14" ? "on" : "warn"));
    const cap = data.cap;
    const trades = data.trades_since_reset || {};
    const parts = ["0512", "1622", "1636", "2582"].map(s => s + " " + fraction(trades[s], cap));
    root.appendChild(chip("Cap " + (cap ?? "—") + " · trades since reset: " + parts.join(" · "), "on"));
    root.appendChild(chip("VP/CVD enforce " + (data.vp_cvd_enforce ? "on" : "off"), data.vp_cvd_enforce ? "on" : "warn"));
    const fx = data.fx_late_block || {};
    const fxHours = [fx.start, fx.end].filter(Boolean).join("–") || "19:00–24:00";
    root.appendChild(chip("FX late block " + fxHours + " SAST", fx.enabled ? "on" : "warn"));
    const asia = data.asia_filter || {};
    const asiaSym = Array.isArray(asia.symbols) && asia.symbols.length ? asia.symbols.join(", ") : "XAUUSD.r, EURUSD.r";
    const asiaHours = [asia.start, asia.end].filter(Boolean).join("–") || "00:00–06:00";
    root.appendChild(chip("Asia filter " + asiaSym + " " + asiaHours + " SAST", asia.enabled ? "on" : "warn"));
    const watch = Array.isArray(data.watch_only_symbols) && data.watch_only_symbols.length
      ? data.watch_only_symbols.join(", ") : "XTIUSD";
    root.appendChild(chip(watch + " watch-only", "on"));
  }
  async function refresh() {
    try {
      const response = await fetch("/apex/api/fp-v9-operator-chip", {
        credentials: "same-origin", cache: "no-store"
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      render(await response.json());
    } catch (_) {
      render(null);
    }
  }
  document.getElementById("refreshNow")?.addEventListener("click", () => { void refresh(); });
  void refresh();
  window.setInterval(() => { void refresh(); }, 20000);
})();
