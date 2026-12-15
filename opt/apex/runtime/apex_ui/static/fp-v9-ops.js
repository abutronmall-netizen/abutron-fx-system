/* FP V9 operations view — display only, no order routes. */
(() => {
  "use strict";
  const prefix = location.pathname.startsWith("/apex") ? "/apex" : "";
  const root = document.getElementById("fpV9OpsRoot");
  if (!root) return;
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const money = (v) => {
    if (v == null || v === "" || !Number.isFinite(Number(v))) return "—";
    const n = Number(v);
    return (n >= 0 ? "+" : "") + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  const flag = (label, value) => {
    const s = el("span", "fpops-flag");
    if (value === true) s.textContent = label + ": yes";
    else if (value === false) s.textContent = label + ": no";
    else s.textContent = label + ": unavailable";
    return s;
  };
  function render(data) {
    root.replaceChildren();
    if (!data || data.available !== true) {
      root.append(el("p", "fpops-empty", "Operations snapshot unavailable" + (data?.reason_code ? " · " + data.reason_code : "") + "."));
      return;
    }
    const health = data.health || {};
    const strip = el("div", "fpops-health");
    const services = health.services || {};
    for (const [name, state] of Object.entries(services)) {
      const c = el("span", "chip-item", name.replace(/^abutron-/, "") + " · " + state);
      c.dataset.state = state === "active" ? "on" : (state === "failed" ? "off" : "on");
      strip.append(c);
    }
    const results = health.runner_last_result || {};
    for (const [name, state] of Object.entries(results)) {
      const short = name.replace("abutron-v9-production-fp-", "runner ");
      const c = el("span", "chip-item", short + " last: " + state);
      c.dataset.state = state === "success" ? "on" : "off";
      strip.append(c);
    }
    if (health.checked_at_sast) {
      strip.append(el("span", "chip-item", "Health check " + health.checked_at_sast));
    }
    root.append(strip);
    const filters = data.session_filters || {};
    const fx = filters.fx_late_block || {};
    const asia = filters.asia_filter || {};
    const filt = el("p", "fpops-filters",
      "v1.14 writer " + ((data.writer || {}).label || "—") +
      " · cap " + (data.cap ?? 12) +
      " · VP/CVD enforce " + (filters.vp_cvd_enforce ? "on" : "off") +
      " · FX late block " + (fx.enabled ? ((fx.start || "") + "–" + (fx.end || "") + " SAST") : "off") +
      " · Asia filter " + (asia.enabled ? ((asia.symbols || []).join(", ") + " " + (asia.start || "") + "–" + (asia.end || "") + " SAST") : "off") +
      " · watch-only " + ((filters.watch_only_symbols || ["XTIUSD"]).join(", "))
    );
    root.append(filt);
    const grid = el("div", "fpops-grid");
    for (const suffix of ["0512", "1622", "1636", "2582"]) {
      const a = (data.accounts || {})[suffix] || {};
      const card = el("article", "fpops-card");
      card.append(el("h3", "", a.label || ("FP DEMO " + suffix)));
      const meta = el("p", "fpops-meta");
      meta.append(
        flag("Connected", a.connected),
        flag("Switch requested", a.switch_requested),
        flag("Switch effective", a.switch_effective)
      );
      card.append(meta);
      const quotes = (a.broker_fresh_quotes != null)
        ? String(a.broker_fresh_quotes) + "/13 quotes" + (a.quotes_13_of_13 ? " · 13/13" : "")
        : "quotes unavailable";
      card.append(el("p", "fpops-meta",
        "Last run: " + (a.last_run_status || "—") +
        (a.last_run_at_sast ? " · " + a.last_run_at_sast : "") +
        (a.last_run_reason ? " · " + a.last_run_reason : "") +
        " · " + quotes +
        (a.inference_monitor ? (a.inference_certified ? " · V9 inference certified" : " · V9 inference incomplete") : " · research feed") +
        " · writer " + (a.writer_label || "—") + (a.writer_sha_prefix ? " " + a.writer_sha_prefix : "")
      ));
      const kpis = el("div", "fpops-kpis");
      const cap = a.cap ?? data.cap ?? 12;
      const items = [
        ["Trades since reset", (a.trades_since_reset == null ? "—" : a.trades_since_reset) + " / " + cap],
        ["Today realized P&L (SAST)", money(a.today_realized_pnl_usd)],
        ["Today closed trades", a.today_closed_trades == null ? "—" : String(a.today_closed_trades)],
        ["Floating P&L", money(a.floating_pnl_usd)]
      ];
      for (const [label, value] of items) {
        const box = el("div");
        box.append(el("span", "", label), el("strong", "", value));
        kpis.append(box);
      }
      card.append(kpis);
      const trades = Array.isArray(a.open_trades) ? a.open_trades : [];
      if (!trades.length) {
        card.append(el("p", "fpops-empty", "No open trades."));
      } else {
        const table = el("table", "fpops-table");
        table.innerHTML = "<thead><tr><th>Symbol</th><th>Side</th><th>Entry</th><th>SL</th><th>TP</th><th>Floating P&L</th></tr></thead>";
        const body = document.createElement("tbody");
        for (const t of trades) {
          const tr = document.createElement("tr");
          for (const val of [t.symbol, t.side, t.entry, t.sl, t.tp, money(t.floating_pnl_usd)]) {
            const td = document.createElement("td");
            td.textContent = val == null || val === "" ? "—" : String(val);
            tr.append(td);
          }
          body.append(tr);
        }
        table.append(body);
        card.append(table);
      }
      const blocks = a.gate_blocks || {};
      const box = el("div", "fpops-blocks");
      box.append(el("strong", "", "Recent gate blocks"));
      const line = el("p", "",
        (blocks.window || "recent window") + " · blocked " + (blocks.blocked_decisions ?? "—") +
        " · VP_LOCATION_BLOCK " + (blocks.vp_location_block ?? "—") +
        " · CVD_DIVERGENCE_BLOCK " + (blocks.cvd_divergence_block ?? "—")
      );
      box.append(line);
      const ul = el("ul");
      const reasons = blocks.by_reason || {};
      const keys = Object.keys(reasons);
      if (!keys.length) ul.append(el("li", "", "No blocked reasons in the recent window."));
      for (const key of keys.slice(0, 8)) {
        ul.append(el("li", "", key + " · " + reasons[key]));
      }
      box.append(ul);
      card.append(box);
      grid.append(card);
    }
    root.append(grid);
    root.append(el("p", "fpops-updated",
      "Snapshot " + (data.checked_at_sast || "—") + " · cap reset " + (data.reset_since_sast || data.reset_since_utc || "—") +
      " · times in Africa/Johannesburg (SAST) · research and runner state only, no order placement"
    ));
  }
  async function refresh() {
    try {
      const r = await fetch(prefix + "/api/fp-v9-ops", { credentials: "same-origin", cache: "no-store" });
      if (r.status === 401) { window.location.replace(prefix + "/login"); return; }
      if (!r.ok) throw new Error("HTTP " + r.status);
      render(await r.json());
    } catch (_) {
      render(null);
    }
  }
  document.getElementById("refreshNow")?.addEventListener("click", () => { void refresh(); });
  void refresh();
  window.setInterval(() => { void refresh(); }, 20000);
})();
