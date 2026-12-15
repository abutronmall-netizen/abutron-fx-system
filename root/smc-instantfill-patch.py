#!/usr/bin/env python3
import sys
p = sys.argv[1]
s = open(p).read()
def rep(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:60], s.count(old))
    s = s.replace(old, new)

# 1) config
rep('SELF_RETRY = int(E_("SMC_SELF_RETRY_SEC", "120"))\n',
'''SELF_RETRY = int(E_("SMC_SELF_RETRY_SEC", "120"))
# David Walker 10 Dec 2026 15:03 SAST: phantom-fill fix. A setup that arms AND fills on the same M1 bar (logical state "filled") never had a broker order
# (intent() needs status armed). SMC_SELF_INSTANT_MARKET=1: place it as a MARKET order (same SL/TP, risk sizing on the real entry) if price is still on the right
# side of the SL and <= SMC_SELF_INSTANT_MAX_R (0.3R) worse than the planned entry and the fill is <= SMC_SELF_INSTANT_MAX_AGE_SEC old; else log SELF_SKIP_LATE.
# 0 = old behaviour (no order). Revert: SMC_SELF_INSTANT_MARKET=0 + restart, or bash /root/backups/smc-self-instantfill-<ts>/REVERT.sh
INSTANT_MARKET = E_("SMC_SELF_INSTANT_MARKET", "0") == "1"; INSTANT_MAX_R = float(E_("SMC_SELF_INSTANT_MAX_R", "0.3")); INSTANT_MAX_AGE = int(E_("SMC_SELF_INSTANT_MAX_AGE_SEC", "300"))
''')

# 2) self_place: instant branch
rep('def self_place(acct, want, now):', 'def self_place(acct, want, now, instant=False):')
rep('''    if (sd == 1 and bid <= sl) or (sd == -1 and ask >= sl): return "SKIP_PRICE_THROUGH_SL", []
    if (sd == 1 and ask <= lim) or (sd == -1 and bid >= lim): otype, ent = "MARKET", (ask if sd == 1 else bid)
    else: otype, ent = "LIMIT", lim
''', '''    if (sd == 1 and bid <= sl) or (sd == -1 and ask >= sl): return ("SKIP_LATE_PRICE_THROUGH_SL" if instant else "SKIP_PRICE_THROUGH_SL"), []
    if instant:   # instant-fill setup: market now, but only if not more than INSTANT_MAX_R x risk worse than the planned entry
        worse = (ask - lim) if sd == 1 else (lim - bid)
        if worse > INSTANT_MAX_R * want["risk"] + 1e-9: return "SKIP_LATE_%.2fR_WORSE" % (worse / want["risk"]), []
        otype, ent = "MARKET", (ask if sd == 1 else bid)
    elif (sd == 1 and ask <= lim) or (sd == -1 and bid >= lim): otype, ent = "MARKET", (ask if sd == 1 else bid)
    else: otype, ent = "LIMIT", lim
''')
rep('recs.append(dict(setup=want["id"], tag=tag, order=str((ak or {}).get("order") or "0"), tp=tp, sl=sl, limit=lim, otype=otype, lot=lot, t=now, status=st, dry=LOG_ONLY))',
    'recs.append(dict(setup=want["id"], tag=tag, order=str((ak or {}).get("order") or "0"), tp=tp, sl=sl, limit=lim, otype=otype, lot=lot, t=now, status=st, dry=LOG_ONLY, ent=round(ent, 2), instant=bool(instant)))')

# 3) normal path remembers placed ids
rep('''            recs.extend(ok)
            if not ok: ST["self_fail"][acct] = [want["id"], now]''', '''            recs.extend(ok)
            if ok: self_mark_placed(acct, want["id"])
            if not ok: ST["self_fail"][acct] = [want["id"], now]''')

# 4) new functions before self_step
rep('def self_step(now, px):', r'''def self_placed(acct, sid):
    return sid in ST.setdefault("self_placed", {}).get(acct, []) or any(r.get("setup") == sid for r in ST.setdefault("self_orders", {}).get(acct, []))
def self_mark_placed(acct, sid):
    l = ST.setdefault("self_placed", {}).setdefault(acct, [])
    if sid not in l: l.append(sid); del l[:-40]
def self_instant_register(tr, now):
    """A logical fill happened in advance(): remember it so every account that has no broker order for that setup gets a MARKET order (see INSTANT_MARKET)."""
    d = ST.setdefault("self_instant", {})
    if tr["id"] in d: return
    age = now - (int(tr["t"]) + 60)
    if age > INSTANT_MAX_AGE:
        d[tr["id"]] = dict(id=tr["id"], reg=now, bar_close=int(tr["t"]) + 60, trade=dict(tr), done={"*": "SKIP_LATE:stale_%ds" % age})
        log(dict(kind="SELF_SKIP_LATE", setup=tr["id"], acct="*", why="stale_%ds" % age, sd=tr["sd"], E=tr["E"], SL=tr["SL"], TP=tr["TP"], mode="self")); return
    d[tr["id"]] = dict(id=tr["id"], reg=now, bar_close=int(tr["t"]) + 60, trade=dict(tr), done={})
    for k in sorted(d, key=lambda k: d[k]["reg"])[:-10]: d.pop(k)
    log(dict(kind="SELF_INSTANT_FILL", setup=tr["id"], sd=tr["sd"], E=tr["E"], SL=tr["SL"], TP=tr["TP"], risk=tr["risk"], fill_bar=tr["t"], age_sec=age, mode="self"))
def self_instant_reconcile(S, ev, now):
    for sid, p in list((ST.get("self_instant") or {}).items()):
        if "*" in p["done"] or all(a in p["done"] for a in SELF_ACCTS): continue
        t0 = p["trade"]; cur = S.get("trade") if (S.get("trade") or {}).get("id") == sid else next((d for d in S.get("done", []) if d.get("id") == sid), None)
        want = dict(id=sid, sd=t0["sd"], limit=t0["E"], sl=t0["SL"], tp=t0["TP"], risk=t0["risk"], oexp=int(sid.split(":")[1]) + (SS.W5 + 1) * 300)
        res = {}; placed_any = False
        for acct in SELF_ACCTS:
            if acct in p["done"] or acct.upper() == "ULTIMA": continue      # hard guard (LIVE account)
            try:
                if self_placed(acct, sid): p["done"][acct] = "ALREADY_PLACED"; continue
                why = None
                if not cur or not cur.get("open"): why = "logical_trade_closed"
                elif now - p["bar_close"] > INSTANT_MAX_AGE: why = "stale_%ds" % (now - p["bar_close"])
                elif KILL.exists() or not SMC_BOT: why = "kill_file_or_bot_off"
                elif SS.news_near(ev, now): why = "news30"
                if why:
                    p["done"][acct] = "SKIP_LATE:" + why; res[acct] = "SKIP_LATE_" + why
                    log(dict(kind="SELF_SKIP_LATE", setup=sid, acct=acct, why=why, sd=want["sd"], E=want["limit"], SL=want["sl"], TP=want["tp"], mode="self")); continue
                fl = ST.setdefault("self_fail", {}).get(acct)
                if fl and fl[0] == sid and now - fl[1] < SELF_RETRY: continue
                rows = [] if LOG_ONLY else self_rows(acct, CP.read_vp(acct))
                if any(k == "pos" for _, k, _ in rows): p["done"][acct] = "SKIP_OWN_POSITION_OPEN"; res[acct] = "SKIP_OWN_POSITION_OPEN"; continue
                if CP.killed(acct): res[acct] = "SKIP_COPIER_KILL_FILE"; ST["self_fail"][acct] = [sid, now]; continue
                _on, _why = CP.acct_switch(acct)
                if not _on: res[acct] = "SKIP_" + _why; ST["self_fail"][acct] = [sid, now]; continue
                out, new = self_place(acct, want, now, instant=True); res[acct] = out
                ok = [r for r in new if r["status"] in ("FILLED", "PLACED", "DRY")]
                if new: self_mark_placed(acct, sid)      # any request that went out blocks a second one (also on ack TIMEOUT)
                ST.setdefault("self_orders", {}).setdefault(acct, []).extend(ok)
                if ok: p["done"][acct] = "PLACED"; placed_any = True
                elif new: p["done"][acct] = "NO_RETRY_" + ",".join(r["status"] for r in new)
                elif out.startswith(("SKIP_LATE", "SKIP_RISK", "SKIP_EXPOSURE", "SKIP_MARGIN")):
                    p["done"][acct] = out
                    if out.startswith("SKIP_LATE"): log(dict(kind="SELF_SKIP_LATE", setup=sid, acct=acct, why=out, sd=want["sd"], E=want["limit"], SL=want["sl"], TP=want["tp"], mode="self"))
                else: ST["self_fail"][acct] = [sid, now]
            except CP.Refuse as ex: res[acct] = "REFUSED_" + str(ex); ST.setdefault("self_fail", {})[acct] = [sid, now]
            except Exception as ex: res[acct] = "ERROR_%s:%s" % (type(ex).__name__, str(ex)[:120]); ST.setdefault("self_fail", {})[acct] = [sid, now]
        if res: log(dict(kind="SELF_PLACE", setup=sid, want=want, accounts=res, otype="MARKET", instant=True, log_only=LOG_ONLY))
def self_step(now, px):''')

# 5) self_step wiring
rep('    SS.advance(S, C, ev, lambda r: log(dict(r, mode="self")), now)\n',
'''    evs = SS.advance(S, C, ev, lambda r: log(dict(r, mode="self")), now)
    if INSTANT_MARKET:
        try:
            for kind, d in (evs or []):
                if kind == "fill": self_instant_register(d, now)
        except Exception as ex: log(dict(kind="SMC_ERROR", where="instant_register", err="%s:%s" % (type(ex).__name__, str(ex)[:200])))
''')
rep('    self_reconcile(want, S, now)\n    lo = C.target(now, -1)',
'''    self_reconcile(want, S, now)
    if INSTANT_MARKET:
        try: self_instant_reconcile(S, ev, now)
        except Exception as ex: log(dict(kind="SMC_ERROR", where="instant_reconcile", err="%s:%s" % (type(ex).__name__, str(ex)[:200])))
    lo = C.target(now, -1)''')
rep('log(dict(kind="SMC_START", signal_source=SIGNAL_SOURCE, self_accounts=SELF_ACCTS, self_allow_ultima=ALLOW_ULTIMA_SELF,',
    'log(dict(kind="SMC_START", signal_source=SIGNAL_SOURCE, self_accounts=SELF_ACCTS, self_allow_ultima=ALLOW_ULTIMA_SELF, self_instant_market=INSTANT_MARKET,')
open(p, "w").write(s)
print("patched", p)
