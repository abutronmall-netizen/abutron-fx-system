/* Research OS operator dashboard. Read-only: GET /api/ros only. No forms, no actions, no orders.
   All text is inserted with textContent (no innerHTML). */
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="apex-prefix"]');
  var prefix = (meta && meta.getAttribute("content")) || "";
  var BROKER = { fp_markets: "FP Markets", ic_markets: "IC Markets" };
  var TFS = ["H4", "H1", "M15", "M5"];
  var ARROW = { UP: "\u25B2", DOWN: "\u25BC", FLAT: "\u25AC", NO_DATA: "\u2013" };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function num(x) { return x === null || x === undefined ? "\u2013" : String(x); }
  function pct(x) { return x === null || x === undefined ? "n/a" : (Math.round(x * 1000) / 10) + "%"; }
  function rr(x) { return x === null || x === undefined ? "n/a" : (x > 0 ? "+" : "") + (Math.round(x * 100) / 100) + "R"; }
  function age(iso) {
    var s = Math.round((Date.now() - Date.parse(iso)) / 1000);
    if (!isFinite(s)) return "unknown";
    if (s < 90) return s + " s ago";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 172800) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " d ago";
  }
  function hhmm(iso) {
    var d = new Date(iso); if (isNaN(d)) return "\u2013";
    return d.toISOString().slice(5, 16).replace("T", " ") + "Z";
  }
  function table(heads, rows) {
    var t = el("table"), th = el("thead"), hr = el("tr");
    heads.forEach(function (h) { hr.appendChild(el("th", null, h)); });
    th.appendChild(hr); t.appendChild(th);
    var tb = el("tbody"); rows.forEach(function (r) { tb.appendChild(r); }); t.appendChild(tb);
    var w = el("div", "rd-scroll"); w.appendChild(t); return w;
  }
  function row(cells) {
    var tr = el("tr");
    cells.forEach(function (c) {
      var td = el("td", c.cls || null, c.text);
      if (c.title) td.title = c.title;
      tr.appendChild(td);
    });
    return tr;
  }
  function card(big, small, cls) { var c = el("div", "rd-card"); c.appendChild(el("b", cls || null, big)); c.appendChild(el("span", null, small)); return c; }

  function planCell(p) {
    if (!p) return { text: "\u2013" };
    if (p.status === "PLAN" || p.status === "WATCH") {
      return { text: (p.direction === "BUY" ? "\u25B2 Buy" : "\u25BC Sell") + (p.status === "WATCH" ? " (watch)" : ""),
               cls: p.direction === "BUY" ? "up" : "down", title: (p.reasons || []).join(", ") };
    }
    return { text: p.status === "STALE" ? "stale data" : p.status === "NO_DATA" ? "no data" : "no trade",
             cls: p.status === "NO_TRADE" ? "flat" : "warn", title: (p.reasons || []).join(", ") };
  }
  function sizeText(p) {
    if (!p || !p.sizing || !p.sizing.length || !p.entry) return "\u2013";
    return p.sizing.map(function (z) {
      var l = z.label || z.account || "?";
      return l + ": " + (z.lots > 0 ? z.lots + " lot" : "< min lot" + (z.min_lot_risk_pct ? " (" + z.min_lot_risk_pct + "%)" : ""));
    }).join(" \u00B7 ");
  }

  function headerSection(main, d) {
    var r = d.research || {};
    main.appendChild(el("h2", null, "Research OS \u00B7 market trend & trade plans"));
    main.appendChild(el("p", "rd-meta", "Scan " + age(r.generated_at) + " (" + r.generated_at + ") \u00B7 " + (r.provider || "") + " model \u00B7 mode " + (r.mode || "") +
      " \u00B7 plans sized at " + (r.risk_per_plan_pct || 0.5) + "% risk for display \u00B7 Research OS is the only research source for the demo accounts"));
    var cards = el("div", "rd-cards");
    (r.brokers || []).forEach(function (b) {
      var h = b.health || {}, c = h.counts || {};
      var plans = (b.symbols || []).filter(function (s) { return s.plan && s.plan.status === "PLAN"; }).length;
      var watch = (b.symbols || []).filter(function (s) { return s.plan && s.plan.status === "WATCH"; }).length;
      cards.appendChild(card((BROKER[b.broker] || b.broker) + " \u00B7 " + b.status,
        (c.OK || 0) + " ok / " + (c.STALE || 0) + " stale / " + (c.MISSING || 0) + " missing \u00B7 feed " + (b.feed_age_s === null || b.feed_age_s === undefined ? "n/a" : b.feed_age_s + " s") +
        " \u00B7 " + plans + " plans, " + watch + " watch", b.status === "OK" ? "ok" : "bad"));
    });
    var tb = ((r.track_record || {}).brokers) || {};
    Object.keys(tb).forEach(function (k) {
      var x = tb[k];
      cards.appendChild(card(rr(x.sum_r), (BROKER[k] || k) + " scorecard \u00B7 " + x.resolved + " graded \u00B7 win " + pct(x.win_rate),
        x.sum_r > 0 ? "up" : x.sum_r < 0 ? "down" : null));
    });
    main.appendChild(cards);
  }

  function plansSection(main, d) {
    var r = d.research || {};
    (r.brokers || []).forEach(function (m) {
      main.appendChild(el("h3", null, "Plans \u00B7 " + (BROKER[m.broker] || m.broker)));
      var healthBy = {};
      ((m.health || {}).symbols || []).forEach(function (x) { healthBy[x.symbol] = x; });
      var heads = ["Symbol"].concat(TFS).concat(["Bias", "Conf.", "Plan", "Entry zone", "Stop", "Target (3R)", "Size by account", "Data"]);
      var rows = (m.symbols || []).map(function (s) {
        var p = s.plan || null, cells = [{ text: s.symbol, cls: "sym" }];
        TFS.forEach(function (tf) {
          var t = (s.trend || {})[tf] || "NO_DATA";
          cells.push({ text: ARROW[t] || t, cls: t === "UP" ? "up" : t === "DOWN" ? "down" : "flat", title: tf + " " + t });
        });
        cells.push({ text: s.signal === "BUY_BIAS" ? "Buy bias" : s.signal === "SELL_BIAS" ? "Sell bias" : "Neutral",
                     cls: s.signal === "BUY_BIAS" ? "up" : s.signal === "SELL_BIAS" ? "down" : "flat" });
        cells.push({ text: Math.round((s.confidence || 0) * 100) + "%" });
        cells.push(planCell(p));
        var live = p && (p.status === "PLAN" || p.status === "WATCH");
        cells.push({ text: live && p.entry_zone ? num(p.entry_zone.pullback) + " \u2013 " + num(p.entry_zone.market) : "\u2013" });
        cells.push({ text: live ? num(p.stop) : "\u2013" });
        cells.push({ text: live ? num(p.target) : "\u2013" });
        cells.push({ text: sizeText(p), cls: "wrap" });
        var hs = healthBy[s.symbol] || {}, bad = hs.status && hs.status !== "OK";
        cells.push({ text: hs.status || (s.quote_fresh ? "OK" : "STALE"), cls: bad ? "bad" : "ok" });
        return row(cells);
      });
      main.appendChild(table(heads, rows));
    });
    // cross-broker agreement
    var fp = null, ic = null;
    (r.brokers || []).forEach(function (m) { if (m.broker === "fp_markets") fp = m; if (m.broker === "ic_markets") ic = m; });
    if (fp && ic) {
      var icBy = {}; (ic.symbols || []).forEach(function (s) { icBy[s.symbol] = s; });
      var rows2 = (fp.symbols || []).map(function (s) {
        var o = icBy[s.symbol] || {}, a = planCell(s.plan), b = planCell(o.plan);
        var same = s.plan && o.plan && s.plan.direction === o.plan.direction && s.plan.direction !== "NONE";
        var diff = s.plan && o.plan && s.plan.direction !== o.plan.direction && s.plan.direction !== "NONE" && o.plan.direction !== "NONE";
        return row([{ text: s.symbol, cls: "sym" }, a, b, { text: same ? "same" : diff ? "conflict" : "\u2013", cls: same ? "ok" : diff ? "bad" : "flat" }]);
      });
      main.appendChild(el("h3", null, "FP vs IC plans, same symbol"));
      main.appendChild(table(["Symbol", "FP Markets", "IC Markets", "Agree"], rows2));
    }
  }

  function scorecardSection(main, d) {
    var t = (d.research || {}).track_record;
    main.appendChild(el("h2", null, "Scorecard \u00B7 graded on real bars"));
    if (!t) { main.appendChild(el("p", "rd-meta", "No track record yet.")); return; }
    var rows = Object.keys(t.brokers || {}).map(function (b) {
      var x = t.brokers[b];
      return row([{ text: BROKER[b] || b, cls: "sym" }, { text: x.actionable_episodes }, { text: x.resolved }, { text: x.open },
        { text: x.tp + " / " + x.sl + " / " + x.expired }, { text: pct(x.win_rate) }, { text: rr(x.avg_r) },
        { text: rr(x.sum_r), cls: x.sum_r > 0 ? "up" : x.sum_r < 0 ? "down" : "" }, { text: x.profit_factor }, { text: x.enough_data ? "enough data" : "building" }]);
    });
    main.appendChild(table(["Broker", "Plans", "Graded", "Open", "TP / SL / exp", "Win rate", "Avg R", "Total R", "Profit factor", "Stats"], rows));
    main.appendChild(el("p", "rd-meta", "Since " + t.since + " \u00B7 " + t.scans + " scans \u00B7 " + t.scoring));
    // per-symbol
    var syms = {};
    Object.keys(t.brokers || {}).forEach(function (b) {
      var ps = t.brokers[b].per_symbol || {};
      Object.keys(ps).forEach(function (s) { syms[s] = syms[s] || {}; syms[s][b] = ps[s]; });
    });
    var rows3 = Object.keys(syms).sort().map(function (s) {
      var f = syms[s].fp_markets || {}, i = syms[s].ic_markets || {};
      return row([{ text: s, cls: "sym" }, { text: f.n === undefined ? "\u2013" : f.n }, { text: rr(f.sum_r), cls: f.sum_r > 0 ? "up" : f.sum_r < 0 ? "down" : "" },
        { text: i.n === undefined ? "\u2013" : i.n }, { text: rr(i.sum_r), cls: i.sum_r > 0 ? "up" : i.sum_r < 0 ? "down" : "" }]);
    });
    main.appendChild(el("h3", null, "By symbol"));
    main.appendChild(table(["Symbol", "FP graded", "FP total R", "IC graded", "IC total R"], rows3));
    // recent graded
    var g = ((d.activity || {}).graded_recent) || [];
    main.appendChild(el("h3", null, "Latest graded plans" + (d.activity ? " (" + (d.activity.graded_total || 0) + " graded in total)" : "")));
    if (!g.length) { main.appendChild(el("p", "rd-meta", "Activity feed not available yet.")); return; }
    var rows4 = g.slice(0, 40).map(function (o) {
      return row([{ text: hhmm(o.resolved_at) }, { text: BROKER[o.broker] || o.broker }, { text: o.symbol, cls: "sym" },
        { text: o.direction, cls: o.direction === "BUY" ? "up" : "down" }, { text: o.result, cls: o.result === "TP" ? "up" : o.result === "SL" ? "down" : "flat" },
        { text: rr(o.r), cls: o.r > 0 ? "up" : o.r < 0 ? "down" : "" }, { text: pct(o.confidence) }, { text: num(o.entry) }, { text: num(o.stop) }, { text: num(o.target) }, { text: hhmm(o.scan_at) }]);
    });
    main.appendChild(table(["Resolved", "Broker", "Symbol", "Side", "Result", "R", "Conf.", "Entry", "Stop", "Target", "Planned"], rows4));
  }

  function activitySection(main, d) {
    main.appendChild(el("h2", null, "Decisions & orders by account (last 24 h)"));
    var a = d.activity;
    if (!a) { main.appendChild(el("p", "rd-meta", "Activity feed not available right now.")); return; }
    main.appendChild(el("p", "rd-meta", "Feed updated " + age(a.generated_at) + ". SENT = order sent to the demo account by its runner. WOULD_SEND = shadow only. HOLD = Research OS plan not acted on (reason shown). Old-engine entries are paused on all six demos."));
    var rows = (a.accounts || []).map(function (x) {
      var c = x.counts_24h || {};
      var top = (x.hold_reasons_24h || []).slice(0, 3).map(function (h) { return h.reason + " \u00D7" + h.n; }).join("; ");
      return row([{ text: x.label, cls: "sym" }, { text: BROKER[x.broker] || x.broker }, { text: x.status === "OK" ? "ok" : x.status, cls: x.status === "OK" ? "ok" : "bad" },
        { text: x.last_ros_decision_at ? age(x.last_ros_decision_at) : "\u2013" }, { text: c.SENT || 0, cls: c.SENT ? "up" : "flat" },
        { text: c.WOULD_SEND || 0 }, { text: c.HOLD || 0 }, { text: top || "\u2013", cls: "wrap" }, { text: x.old_engine_entries_paused_24h === undefined ? "\u2013" : x.old_engine_entries_paused_24h }]);
    });
    main.appendChild(table(["Account", "Broker", "Log", "Last decision", "SENT", "WOULD_SEND", "HOLD", "Top hold reasons", "Old-engine holds"], rows));
    var all = [];
    (a.accounts || []).forEach(function (x) { (x.orders_24h || []).forEach(function (o) { o.account = x.label; all.push(o); }); });
    all.sort(function (p, q) { return (q.ts || "").localeCompare(p.ts || ""); });
    main.appendChild(el("h3", null, "Research OS orders / would-send events"));
    if (!all.length) main.appendChild(el("p", "rd-meta", "None in the last 24 h."));
    else main.appendChild(table(["Time", "Account", "Symbol", "Side", "Decision", "Price", "Stop", "Target", "Conf.", "Reason"],
      all.slice(0, 40).map(function (o) {
        return row([{ text: hhmm(o.ts) }, { text: o.account, cls: "sym" }, { text: o.symbol }, { text: o.side, cls: o.side === "BUY" ? "up" : "down" },
          { text: o.decision, cls: o.decision === "SENT" ? "up" : "flat" }, { text: num(o.price) }, { text: num(o.stop) }, { text: num(o.target) },
          { text: o.confidence === null || o.confidence === undefined ? "\u2013" : Math.round(o.confidence * 100) + "%" }, { text: o.reason || "\u2013", cls: "wrap" }]);
      })));
    var holds = [];
    (a.accounts || []).forEach(function (x) { (x.recent_holds || []).forEach(function (o) { o.account = x.label; holds.push(o); }); });
    holds.sort(function (p, q) { return (q.ts || "").localeCompare(p.ts || ""); });
    main.appendChild(el("h3", null, "Recent holds (why a plan was not traded)"));
    if (holds.length) main.appendChild(table(["Time", "Account", "Symbol", "Side", "Reason", "Conf."],
      holds.slice(0, 30).map(function (o) {
        return row([{ text: hhmm(o.ts) }, { text: o.account, cls: "sym" }, { text: o.symbol }, { text: o.side, cls: o.side === "BUY" ? "up" : "down" },
          { text: o.reason || "\u2013", cls: "wrap" }, { text: o.confidence === null || o.confidence === undefined ? "\u2013" : Math.round(o.confidence * 100) + "%" }]);
      })));
    else main.appendChild(el("p", "rd-meta", "None."));
  }

  function runnersSection(main, d) {
    var c = (d.research || {}).comparison;
    if (!c) return;
    main.appendChild(el("h2", null, "Account results vs Research OS"));
    var rows = (c.runners || []).map(function (r) {
      var rs = r.runner_shadow_r || {}, ac = r.actual_closed || {};
      return row([{ text: r.label, cls: "sym" }, { text: r.runner_signals }, { text: r.agree }, { text: r.conflict }, { text: r.agreement_pct + "%" },
        { text: (ac.opened_7d !== undefined ? ac.opened_7d + " opened (7d) \u00B7 " : "") + ac.trades + " closed \u00B7 $" + ac.pnl_usd + (ac.r_sum !== null && ac.r_sum !== undefined ? " \u00B7 " + rr(ac.r_sum) : "") }]);
    });
    main.appendChild(table(["Account", "Signals", "Agree", "Conflict", "Agreement", "Actual trades"], rows));
    main.appendChild(el("p", "rd-meta", c.note));
  }

  function render(d) {
    var main = document.getElementById("rdMain");
    main.textContent = "";
    if (!d.research) { main.appendChild(el("p", "bad", "Research OS data is not available right now.")); return; }
    headerSection(main, d);
    plansSection(main, d);
    scorecardSection(main, d);
    activitySection(main, d);
    runnersSection(main, d);
    main.appendChild(el("p", "rd-meta", d.research.disclaimer || ""));
  }

  function load() {
    fetch(prefix + "/api/ros", { credentials: "same-origin", cache: "no-store" })
      .then(function (r) {
        if (r.status === 401) { location.href = prefix + "/login"; throw new Error("auth"); }
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(render)
      .catch(function (e) {
        if (e && e.message === "auth") return;
        var main = document.getElementById("rdMain"); main.textContent = "";
        main.appendChild(el("p", "bad", "Could not load Research OS data (" + (e && e.message) + ")."));
      });
  }

  var out = document.getElementById("rdLogout");
  if (out) out.addEventListener("click", function () {
    fetch(prefix + "/api/auth/csrf", { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        return fetch(prefix + "/api/auth/logout", { method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": d.csrf || "" }, body: JSON.stringify({ csrf: d.csrf || "" }) });
      })
      .then(function () { location.href = prefix + "/login"; });
  });
  fetch(prefix + "/api/auth/me", { credentials: "same-origin", cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (d) { var u = document.getElementById("rdUser"); if (u && d.user) u.textContent = d.user; })
    .catch(function () {});

  load();
  setInterval(load, 60 * 1000);
})();
