/* Abutron Research OS panel. Read-only: fetches /research-os/market-trend.json and renders tables.
   No forms, no actions, no orders. Mode comes from data-ros-mode on the script tag: apex | admin | client. */
(function () {
  "use strict";
  var me = document.currentScript;
  var mode = (me && me.getAttribute("data-ros-mode")) || "client";
  var SRC = "/account/research-os/market-trend.json"; /* signed-in sessions only */
  var TFS = ["H4", "H1", "M15", "M5"];
  var BROKER = { ic_markets: "IC Markets" };
  var TRADED = { BTCUSD: true };
  /* 12 Dec 2026: client portal shows the same full panel as admin (columns, feed line). */
  var full = true;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function ageText(iso) {
    var s = Math.round((Date.now() - Date.parse(iso)) / 1000);
    if (!isFinite(s)) return "unknown";
    if (s < 90) return s + " s ago";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 172800) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " d ago";
  }
  function dateText(iso) {
    var d = new Date(iso);
    if (!isFinite(d.getTime())) return "the first scan";
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Johannesburg" });
  }
  function ageS(s) { if (s === null || s === undefined) return "n/a"; return s < 90 ? s + " s" : s < 5400 ? Math.round(s / 60) + " min" : Math.round(s / 3600) + " h"; }
  function price(x) {
    if (x === null || x === undefined || !isFinite(Number(x))) return "\u2013";
    var v = Number(x), a = Math.abs(v);
    var dp = a >= 100 ? 2 : a >= 10 ? 3 : 5;
    return v.toLocaleString("en-US", { minimumFractionDigits: dp === 5 ? 5 : 2, maximumFractionDigits: dp });
  }
  function int(x) { return x === null || x === undefined ? "\u2013" : Number(x).toLocaleString("en-US"); }
  function pct(x) { return x === null || x === undefined ? "n/a" : Number(x).toFixed(0) + "%"; }
  function rr(x) { return x === null || x === undefined ? "n/a" : (x > 0 ? "+" : x < 0 ? "\u2212" : "") + Math.abs(Number(x)).toFixed(1) + " R"; }
  function chip(text, kind, title) { var c = el("span", "ros-chip ros-chip-" + kind, text); if (title) c.title = title; return c; }
  function cell(content, cls, title) {
    var td = el("td", cls || null);
    if (content && content.nodeType) td.appendChild(content); else td.textContent = content === undefined || content === null ? "\u2013" : String(content);
    if (title) td.title = title;
    return td;
  }
  function table(headers, rows) {
    var t = el("table", "ros-table");
    var hr = el("tr");
    headers.forEach(function (h) { hr.appendChild(el("th", h.n ? "ros-n" : null, h.t)); });
    var th = el("thead"); th.appendChild(hr); t.appendChild(th);
    var tb = el("tbody");
    rows.forEach(function (r) { tb.appendChild(r); });
    t.appendChild(tb);
    var w = el("div", "ros-scroll"); w.appendChild(t);
    return w;
  }
  function row(cells) { var tr = el("tr"); cells.forEach(function (c) { tr.appendChild(c); }); return tr; }
  function H(t, n) { return { t: t, n: !!n }; }

  /* Weekend close for FX, metals, indices and oil: Friday 22:00 UTC until Sunday 22:00 UTC. Crypto trades all week. */
  function lastWeekendStart(now) {
    var d = new Date(now), day = d.getUTCDay(), h = d.getUTCHours();
    var back = (day - 5 + 7) % 7;
    var f = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - back, 22, 0, 0);
    if (back === 0 && h < 22) f -= 7 * <num>;
    return f;
  }
  function weekendClosed(now) {
    var d = new Date(now), day = d.getUTCDay(), h = d.getUTCHours();
    return (day === 5 && h >= 22) || day === 6 || (day === 0 && h < 22);
  }
  /* live | closed | stale | scan state of one symbol */
  function feedState(s, hs) {
    var stale = hs ? hs.status !== "OK" : !s.quote_fresh;
    if (!stale) return "live";
    if (s.asset_class !== "crypto" && weekendClosed(Date.now())) {
      var lb = hs && hs.last_bar_utc && hs.last_bar_utc.M5 ? Date.parse(hs.last_bar_utc.M5) : null;
      var ws = lastWeekendStart(Date.now());
      if (lb === null || (lb <= ws && lb >= ws - 6 * <num>)) return "closed";
    }
    return "stale";
  }
  function trendChip(d) {
    if (d === "UP") return chip("\u25B2 Up", "up");
    if (d === "DOWN") return chip("\u25BC Down", "down");
    if (d === "FLAT") return chip("\u25AC Flat", "flat");
    return chip("\u2013", "flat");
  }
  function planCell(p, state) {
    if (p && (p.status === "PLAN" || p.status === "WATCH") && state !== "closed") {
      var buy = p.direction === "BUY";
      return chip((buy ? "\u25B2 Buy" : "\u25BC Sell") + (p.status === "WATCH" ? " (watch)" : ""), buy ? "up" : "down");
    }
    if (state === "closed" || state === "stale") return "\u2013";
    return chip("No trade", "flat");
  }
  function statusChip(sym, state) {
    if (state === "closed") return chip("Market closed", "closed", "Markets other than crypto are closed at the weekend.");
    if (state === "stale") return chip("Stale data", "bad", "No fresh prices for this symbol while its market should be open.");
    if (TRADED[sym]) return chip("Live trading", "live", "Traded automatically on IC Markets demo accounts when a plan clears the confidence and risk checks.");
    return chip("Scan only", "scan", "Scanned for trends and plans; no orders are placed on this market.");
  }
  function sizeText(p) {
    if (!p || !p.sizing || !p.sizing.length || !p.entry) return "\u2013";
    return p.sizing.map(function (z) {
      return z.account + ": " + (z.lots > 0 ? z.lots + " lot" : "below min lot");
    }).join(" \u00B7 ");
  }
  function runnerText(s) {
    return (s.runners || []).map(function (r) { return r.runner + ": " + (r.signal || r.decision || "\u2013"); }).join(" \u00B7 ") || "\u2013";
  }

  /* 12 Dec 2026: "Bots now" shows real open positions per bot per market (bots_now from the live generator);
     the bot's last signal is kept as a smaller secondary line. Falls back to the old signal text if bots_now is absent. */
  function botsNowCell(s) {
    var bn = s.bots_now;
    if (!bn || !bn.length) return runnerText(s);
    var wrap = el("span", "ros-bots");
    var parts = [];
    bn.forEach(function (x) {
      if (x.buy === null || x.buy === undefined) {
        var m = /^runner-count:(\d+)$/.exec(x.source || "");
        if (m && Number(m[1]) > 0) parts.push(x.runner + ": " + m[1] + " open (account total)");
        return;
      }
      if (x.buy > 0) parts.push(x.runner + ": " + x.buy + " BUY");
      if (x.sell > 0) parts.push(x.runner + ": " + x.sell + " SELL");
    });
    wrap.appendChild(document.createTextNode(parts.length ? parts.join(" \u00B7 ") : "\u2013"));
    var sig = (s.runners || []).filter(function (r) { return r.signal; }).map(function (r) { return r.runner.replace(/^IC /, "") + " " + r.signal; });
    if (sig.length) wrap.appendChild(el("small", "ros-lastsig", "last signal: " + sig.join(" \u00B7 ")));
    return wrap;
  }

  function brokerSection(box, m) {
    var name = BROKER[m.broker];
    var h = m.health || {};
    var healthBy = {};
    (h.symbols || []).forEach(function (x) { healthBy[x.symbol] = x; });
    var counts = { live: 0, closed: 0, stale: 0 };
    var states = {};
    (m.symbols || []).forEach(function (s) { var st = feedState(s, healthBy[s.symbol]); states[s.symbol] = st; counts[st]++; });
    box.appendChild(el("h3", "ros-sub", name + (full ? " \u00B7 feed " + String(m.status).toLowerCase() + " \u00B7 " + ageS(m.feed_age_s) + " old" : "")));
    var line = el("p", "ros-summary");
    line.appendChild(chip(counts.live + " live", "up"));
    line.appendChild(chip(counts.closed + " market closed", "closed"));
    line.appendChild(chip(counts.stale + " stale", counts.stale ? "bad" : "flat"));
    box.appendChild(line);
    var heads = [H("Market")].concat(TFS.map(function (t) { return H(t); })).concat([H("Status"), H("Confidence", true), H("Plan"), H("Entry zone", true), H("Stop", true), H("Target", true)]);
    if (full) heads = heads.concat([H("Lot size"), H("Bots now")]);
    var rows = (m.symbols || []).map(function (s) {
      var p = s.plan || null, st = states[s.symbol];
      var live = p && (p.status === "PLAN" || p.status === "WATCH") && st !== "closed";
      var cells = [cell(s.symbol, "ros-sym")];
      TFS.forEach(function (tf) { cells.push(cell(trendChip((s.trend || {})[tf] || "NO_DATA"))); });
      cells.push(cell(statusChip(s.symbol, st)));
      cells.push(cell(st === "closed" ? "\u2013" : Math.round((s.confidence || 0) * 100) + "%", "ros-n"));
      cells.push(cell(planCell(p, st)));
      cells.push(cell(live && p.entry_zone ? price(p.entry_zone.pullback) + " \u2013 " + price(p.entry_zone.market) : "\u2013", "ros-n", "Pullback price to market price"));
      cells.push(cell(live ? price(p.stop) : "\u2013", "ros-n"));
      cells.push(cell(live ? price(p.target) : "\u2013", "ros-n", "3R target"));
      if (full) { cells.push(cell(live ? sizeText(p) : "\u2013")); cells.push(cell(botsNowCell(s), "ros-botsnow")); }
      return row(cells);
    });
    box.appendChild(table(heads, rows));
  }

  function trackSection(box, data) {
    var t = data.track_record;
    if (!t) return;
    var keys = Object.keys(t.brokers || {}).filter(function (b) { return BROKER[b]; });
    if (!keys.length) return;
    box.appendChild(el("h3", "ros-sub", "Track record"));
    var rows = keys.map(function (b) {
      var x = t.brokers[b];
      var wr = x.win_rate === null || x.win_rate === undefined ? null : x.win_rate * 100;
      return row([cell(BROKER[b], "ros-sym"), cell(int(x.actionable_episodes), "ros-n"), cell(int(x.resolved), "ros-n"), cell(int(x.open), "ros-n"),
                  cell(int(x.tp) + " / " + int(x.sl) + " / " + int(x.expired), "ros-n"), cell(pct(wr), "ros-n"),
                  cell(rr(x.sum_r), "ros-n " + (x.sum_r > 0 ? "ros-up" : x.sum_r < 0 ? "ros-down" : "")),
                  cell(x.enough_data ? "Enough data" : "Building" + (x.est_days_to_enough ? " (~" + x.est_days_to_enough + " d)" : ""))]);
    });
    box.appendChild(table([H("Broker"), H("Plans", true), H("Resolved", true), H("Open", true), H("Wins / losses / expired", true), H("Win rate", true), H("Total result", true), H("Sample")], rows));
    box.appendChild(el("p", "ros-foot", "Scored automatically on real market bars since " + dateText(t.since) + ": 3R target, stop loss counted first."));
  }

  function compareSection(box, data) {
    var c = data.comparison;
    if (!c) return;
    var runners = (c.runners || []).filter(function (r) { return BROKER[r.broker]; });
    if (!runners.length) return;
    box.appendChild(el("h3", "ros-sub", "Research OS vs the trading bots"));
    var rows = runners.map(function (r) {
      var rs = r.runner_shadow_r || {};
      var ac = r.actual_closed || {};
      return row([cell(r.runner, "ros-sym"), cell(int(r.runner_signals), "ros-n"), cell(int(r.agree), "ros-n"), cell(int(r.conflict), "ros-n"), cell(int(r.research_neutral), "ros-n"),
                  cell(pct(r.agreement_pct), "ros-n"), cell(int(rs.resolved) + " (" + rr(rs.sum_r) + ")", "ros-n"),
                  cell(r.research_r_on_agreed ? int(r.research_r_on_agreed.resolved) + " (" + rr(r.research_r_on_agreed.sum_r) + ")" : "n/a", "ros-n"),
                  cell((ac.opened_7d !== undefined ? int(ac.opened_7d) + " opened (7 d) \u00B7 " : "") + int(ac.trades) + " closed \u00B7 " + (ac.pnl_usd < 0 ? "\u2212$" : "$") + Math.abs(Number(ac.pnl_usd)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }), "ros-n")]);
    });
    box.appendChild(table([H("Bot"), H("Signals", true), H("Agree", true), H("Conflict", true), H("Research neutral", true), H("Agreement", true), H("Bot result", true), H("Research on agreed", true), H("Actual trades", true)], rows));
    box.appendChild(el("p", "ros-foot", "Agree means the bot and Research OS pointed the same way on the same market."));
  }

  function render(box, data) {
    box.textContent = "";
    var markets = (data.markets || []).filter(function (m) { return BROKER[m.broker]; });
    var head = el("div", "ros-head");
    head.appendChild(el("h2", "ros-title", "Research OS \u00B7 market trends & trade plans"));
    head.appendChild(chip("Live trading: BTCUSD", "live", "BTCUSD is traded automatically on IC Markets demo accounts."));
    head.appendChild(chip("All other markets: scan only", "scan"));
    box.appendChild(head);
    lastData = data;
    box.appendChild(el("p", "ros-meta", ""));
    updateMeta(box);
    markets.forEach(function (m) { brokerSection(box, m); });
    /* 12 Dec 2026: client portal shows only the main Research OS panel. */
    if (mode !== "client") {
      trackSection(box, data);
      if (full || (data.comparison && data.comparison.by_broker)) compareSection(box, data);
    }
    var n = markets.length ? (markets[0].symbols || []).length : 0;
    box.appendChild(el("p", "ros-foot", "Research OS watches " + n + " markets. Only BTCUSD is traded automatically (IC Markets demo accounts); every other market is scan only. Not financial advice."));
  }

  function load(box) {
    fetch(SRC, { cache: "no-store", credentials: "same-origin" })
      .then(function (r) { if (r.status === 401 || r.status === 403) { var e = new Error("AUTH"); e.auth = true; throw e; } if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (d) { render(box, d); if (mode === "client") placeInTrading(box, document.getElementById("apex-view-trading")); })
      .catch(function (e) { box.textContent = ""; box.appendChild(el("p", "ros-meta", e && e.auth ? "Sign in to see live Research OS data." : "Research OS data is not available right now.")); });
  }

  /* Client: directly below the on/off trading switches block (.trade-controls) in the Trading view. */
  function placeInTrading(box, host) {
    if (!host) return;
    var controls = host.querySelector(".trade-controls");
    if (controls && controls.parentNode === host) {
      if (controls.nextElementSibling !== box) controls.insertAdjacentElement("afterend", box);
    } else if (box.parentNode !== host) {
      host.appendChild(box);
    }
  }

  /* Live age: "LIVE" chip only while the data is under 30 s old; otherwise the real age. */
  var lastData = null;
  function updateMeta(box) {
    var meta = box.querySelector(".ros-meta");
    if (!meta || !lastData) return;
    var s = Math.round((Date.now() - Date.parse(lastData.generated_at)) / 1000);
    meta.textContent = "";
    if (isFinite(s) && s >= 0 && s < 30) {
      var c = chip("\u25CF LIVE", "live", "Research OS data is less than 30 seconds old.");
      meta.appendChild(c);
      meta.appendChild(document.createTextNode(" "));
    }
    meta.appendChild(document.createTextNode("Updated " + ageText(lastData.generated_at) + " \u00B7 Lot size follows account equity: 0.01 lot under $200, up to 0.10 lot at $10,000 and above."));
  }

  function start() {
    var box = document.getElementById("research-os-panel");
    if (!box) {
      box = el("section", "ros-panel ros-" + mode);
      box.id = "research-os-panel";
      if (mode !== "client") (document.querySelector("main") || document.body).appendChild(box);
    }
    if (mode === "client") {
      /* 12 Dec 2026: client portal shows the panel only inside the Trading view (#trading). */
      var host = document.getElementById("apex-view-trading");
      if (host) placeInTrading(box, host);
      else if (box.parentNode) box.parentNode.removeChild(box);
      if (!host && window.MutationObserver) {
        var tries = 0;
        var mo = new MutationObserver(function () {
          var h = document.getElementById("apex-view-trading");
          if (h) { placeInTrading(box, h); mo.disconnect(); }
          else if (++tries > 200) mo.disconnect();
        });
        mo.observe(document.documentElement, { childList: true, subtree: true });
      }
    }
    box.setAttribute("data-ros-mode", mode);
    load(box);
    /* 12 Dec 2026: live panel - poll every 5 s, and tick the "Updated" age every second. */
    setInterval(function () { if (!document.hidden) load(box); }, 5 * 1000);
    setInterval(function () { updateMeta(box); }, 1000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) load(box); });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
