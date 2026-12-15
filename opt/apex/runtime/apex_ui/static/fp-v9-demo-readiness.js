/* ABUTRON APEX — FP DEMO 0512/1622/1636/2582 V9 coverage (display only). */
(() => {
  "use strict";
  const get = id => document.getElementById(id);
  const status = get("fpV9ReadinessState");
  if (!status) return;
  const suffixes = ["0512", "1622", "1636", "2582"];
  const accounts = Object.fromEntries(suffixes.map(s => [s, get("fpV9Account" + s)]));
  const asUTC = value => {
    const date = new Date(value);
    return Number.isFinite(date.getTime()) && date.getUTCFullYear() >= 2000
      ? date.toLocaleString("en-GB", {timeZone: "UTC", hour12: false}) + " UTC" : "—";
  };
  const put = (parent, cls, value) => {
    const node = document.createElement("div");
    node.className = cls;
    node.textContent = String(value);
    parent.appendChild(node);
    return node;
  };
  function offline(reason) {
    status.textContent = "UNVERIFIED";
    status.dataset.state = "unverified";
    get("fpV9ReadinessUpdated").textContent = "Broker inference unavailable · " + reason;
    for (const [suffix, target] of Object.entries(accounts)) {
      if (!target) continue;
      target.replaceChildren();
      put(target, "fpv9-account-label", "FP Markets DEMO " + suffix);
      put(target, "fpv9-account-count", "— / 13");
      put(target, "fpv9-account-reason", "Fresh, authenticated evidence unavailable");
    }
  }
  function display(data) {
    window.abutronRenderFpV9CoverageAlert?.(data);
    if (!data || data.available !== true || !data.accounts ||
        !suffixes.every(s => data.accounts[s])) {
      offline(data?.reason_code || "Source unavailable"); return;
    }
    const inferenceComplete = data.status === "COMPLETE_13_OF_13";
    const feedsComplete = data.all_demo_feeds_complete === true;
    if (inferenceComplete && feedsComplete) {
      status.textContent = "13/13 FEEDS · V9 READY";
      status.dataset.state = "complete";
    } else if (feedsComplete) {
      status.textContent = "13/13 FEEDS · INFERENCE PARTIAL";
      status.dataset.state = "partial";
    } else {
      status.textContent = "PARTIAL";
      status.dataset.state = "partial";
    }
    get("fpV9ReadinessUpdated").textContent =
      "V9 M5 inference (0512/1636) · broker research feed (all four) · updated " +
      asUTC(data.inference_generated_utc || data.checked_at_utc) +
      " · read-only display, not trading authorization";
    for (const suffix of suffixes) {
      const target = accounts[suffix];
      if (!target) continue;
      const a = data.accounts[suffix];
      target.replaceChildren();
      const monitor = a.inference_monitor === true;
      put(target, "fpv9-account-label", "FP Markets DEMO " + suffix +
          (monitor ? " · V9 inference" : " · research feed"));
      const line = put(target, "fpv9-account-count", String(a.symbols_current) + " / 13");
      const complete = monitor ? !!a.inference_certified : !!a.broker_feed_complete;
      line.dataset.state = complete ? "complete" : "partial";
      put(target, "fpv9-account-sub",
        String(a.broker_fresh_quotes ?? "—") + "/13 broker quotes · " +
        String(a.broker_verified_timeframes ?? "—") + "/78 timeframe sets");
      const reasons = Array.isArray(a.reasons) ? a.reasons : [];
      if (monitor && a.inference_certified && a.broker_feed_complete) {
        put(target, "fpv9-account-good", "All 13 native symbols verified for V9 inference");
      } else if (!monitor && a.broker_feed_complete) {
        put(target, "fpv9-account-good", "Broker research feed 13/13 complete · not on the V9 inference monitor");
      } else if (reasons.length) {
        for (const item of reasons) {
          put(target, "fpv9-account-reason", String(item.symbol || "FEED") + ": " +
              String(item.reason || "Evidence unavailable"));
        }
      } else {
        put(target, "fpv9-account-reason", "Coverage incomplete");
      }
    }
  }
  let pending = false;
  async function refresh() {
    if (pending) return;
    pending = true;
    try {
      const response = await fetch("/apex/api/fp-v9-demo-readiness", {
        credentials: "same-origin", cache: "no-store"
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      display(await response.json());
    } catch (_) {
      window.abutronRenderFpV9CoverageAlert?.(null);
      offline("Status endpoint unavailable");
    } finally {
      pending = false;
    }
  }
  get("refreshNow")?.addEventListener("click", () => { void refresh(); });
  void refresh();
  window.setInterval(() => { void refresh(); }, 20000);
})();
