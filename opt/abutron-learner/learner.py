#!/usr/bin/env python3
"""ABUTRON self-learning loop, phase 1 (DEMO accounts only).
learn -> propose -> test (walk-forward, costs, min trades) -> shadow -> promote/demote -> adaptive risk -> ML gate -> report.
Writes ONLY: /var/lib/abutron-learner/*, /etc/abutron/learner/<acct>.env (learner layer), /root/backups/learner-*.
Hard limits live in limits.py and are enforced on every write. Never sends, closes or modifies orders; never writes
CRM switches or ACK rows; never touches live accounts or the shared FP feed collector.
Usage: learner.py [--dry-run] [--no-apply]"""
import argparse, bisect, collections, datetime as dt, glob, hashlib, json, math, os, re, shutil, sqlite3, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "hook"))
import limits as L                      # noqa: E402
import abutron_ml_gate as G             # noqa: E402
import numpy as np                      # noqa: E402

VERSION = "learner-p1.0"
ROOT = "/var/lib/abutron-learner"; ETC = "/etc/abutron/learner"; BACK = "/root/backups"
UTC = dt.timezone.utc
FP_CID = {"0512": "35b81a287b6a030f2f46ff426b135e6c", "1622": "14eef404262094655b2040c8ced86a53",
          "1636": "80cf848587fcec6311dd93560c1c46c6", "2582": "6c396441ac5d4b76b2f1ffaf2951beb3"}
ACCOUNTS = {"9310": dict(kind="IC", unit="abutron-ic-demo-9310.service", data="/var/lib/abutron-ic-demo-9310"),
            "9839": dict(kind="IC", unit="abutron-ic-demo-9839.service", data="/var/lib/abutron-ic-demo-9839")}
for _a in FP_CID:
    if not os.path.isdir("/var/lib/private/abutron-client-mt5-%s" % FP_CID[_a]):
        continue   # FP terminal removed from this box: retired FP account, not learned from any more
    ACCOUNTS[_a] = dict(kind="FP", unit="abutron-v9-production-fp-%s.service" % _a,
                        data="/var/lib/abutron-v9-production-fp-%s" % _a, cid=FP_CID[_a])
# --- learning parameters (the learner's own knobs; not hard limits) ---
WF_SPLIT = 0.6; MIN_IS = 8; MIN_OOS = 6; MIN_OOS_TOTAL = 10; MIN_GAIN_OOS = 0.10; MIN_GAIN_IS = 0.05
SHADOW_N = 8; DEMOTE_N = 10; DEMOTE_EXP = -0.15
RISK_WINDOW = 20; RISK_MIN_TRADES = 10; RISK_UP_STEP = 0.25; RISK_CUT_FACTOR = 0.75
RISK_UP_COOLDOWN_D = 2; RISK_CUT_COOLDOWN_D = 1; EA_HEADROOM = 0.95
ML_MIN_OOS = 30; ML_MIN_KEEP = 0.30; ML_FWD_N = 15
LEARN_SINCE = "2026-11-24T00:00:00+00:00"   # MACROSS_M1 era on the FP demos


def now():
    return dt.datetime.now(UTC)


def iso(t):
    return dt.datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")


def ts(s):
    return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def sh(cmd, check=True):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120)
    if check and r.returncode:
        raise RuntimeError("CMD_FAILED %s: %s" % (cmd.split()[0], r.stderr[-300:]))
    return r.stdout


def jl(path):
    out = []
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except FileNotFoundError:
        pass
    return out


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


# ------------------------------------------------------------------ configuration read (read-only)
def parse_env_file(p):
    d = {}
    for line in open(p):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1); d[k.strip()] = v.strip().strip('"')
    return d


def baseline_env(acct):
    """Human-set config: Environment= from all drop-ins, then EnvironmentFiles (they win), learner layer excluded."""
    unit = ACCOUNTS[acct]["unit"]
    env = {}
    for tok in sh("systemctl show -p Environment --value %s" % unit).split():
        if "=" in tok:
            k, v = tok.split("=", 1); env[k] = v
    for line in sh("systemctl show -p EnvironmentFiles --value %s" % unit).splitlines():
        for p in re.findall(r"(/\S+)", line):
            if p.startswith(ETC) or not os.path.isfile(p):
                continue
            env.update(parse_env_file(p))
    return env


def layer_path(acct):
    return os.path.join(ETC, "%s.env" % acct)


def read_layer(acct):
    p = layer_path(acct)
    return parse_env_file(p) if os.path.isfile(p) else {}


def layer_attached(acct):
    out = sh("systemctl show -p EnvironmentFiles --value %s" % ACCOUNTS[acct]["unit"])
    return layer_path(acct) in out


def fp_files(acct):
    return "/var/lib/private/abutron-client-mt5-%s/terminal/MQL5" % FP_CID[acct]


def ea_cap_loaded(acct):
    """Per-order cap the broker-side EA will enforce. IC: no EA cap (runner caps only) -> hard max."""
    if ACCOUNTS[acct]["kind"] == "IC":
        return L.RISK_MAX
    preset = open(fp_files(acct) + "/Presets/PR37WriterExposureOnly.set").read()
    m = re.search(r"^InpRiskFraction=([0-9.]+)", preset, re.M)
    return float(m.group(1)) if m else 0.0


def open_positions(acct):
    a = ACCOUNTS[acct]
    try:
        if a["kind"] == "IC":
            st = json.load(open(a["data"] + "/status.json"))
            return int(st.get("open_positions") or 0), ts(st["checked_utc"])
        p = sorted(glob.glob(fp_files(acct) + "/Files/ABUTRON_FP_POSITION_STOP_RISK_V1_*.txt"))[0]
        lines = open(p).read().splitlines()
        return int(lines[6].strip()) + int(lines[7].strip()), os.stat(p).st_mtime
    except Exception:   # noqa: BLE001
        return None, 0


# ------------------------------------------------------------------ bars + simulation
SPREAD = {"XAUUSD": 0.15, "GER40": 1.2, "US100": 1.8, "BTCUSD": 25.0, "EURUSD": 0.00012, "USDCHF": 0.00015}
BARS = {}


def bars(sym):
    s = G.SYMMAP.get(sym, sym)
    if s not in BARS:
        BARS[s] = G.load_m5(s)
        BARS[s + "_t"] = [b[0] for b in BARS[s]]
    return BARS[s], BARS[s + "_t"]


def simulate(sym, t, side, entry, stop, rr=3.0, tp=None, cost_price=0.0, max_bars=600):
    """Exit path on closed M5 bars after t. SL first when both touched in one bar (conservative).
    Sell stops/targets are hit on ask (= bid bar + spread). Returns (R_net, exit_t) or (None, None) if unresolved."""
    m5, mt = bars(sym)
    sd = abs(entry - stop)
    if sd <= 0:
        return None, None
    tp = tp if tp is not None else entry + side * rr * sd
    sp = SPREAD.get(G.SYMMAP.get(sym, sym), 0.0)
    i = bisect.bisect_right(mt, t)   # first bar starting after the entry moment
    for b in m5[i:i + max_bars]:
        hi = b[2] + (sp if side < 0 else 0); lo = b[3] + (sp if side < 0 else 0)
        if (side > 0 and lo <= stop) or (side < 0 and hi >= stop):
            return (stop - entry) * side / sd - cost_price / sd, b[0] + 300
        if (side > 0 and hi >= tp) or (side < 0 and lo <= tp):
            return (tp - entry) * side / sd - cost_price / sd, b[0] + 300
    return None, None


# ------------------------------------------------------------------ LEARN: trades
def fp_trades(acct):
    a = ACCOUNTS[acct]
    rec = {}
    with open(a["data"] + "/native-events.jsonl", errors="replace") as fh:
        for line in fh:
            if '"receipt.native"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("native_ticket") and e.get("stop_loss") and e.get("fill_price"):
                rec.setdefault(int(e["native_ticket"]), dict(sl=float(e["stop_loss"]), fill=float(e["fill_price"]),
                                                             tp=float(e.get("take_profit") or 0), req=e.get("order_request_id")))
    eng = sqlite3.connect("file:%s/engine.db?mode=ro" % a["data"], uri=True)
    strat = {}
    for cid, votes in eng.execute("select candidate_id, agent_votes from candidates"):
        try:
            strat[cid] = (json.loads(votes) or {}).get("signal_source") or "?"
        except (ValueError, TypeError):
            strat[cid] = "?"
    eng.close()
    led = sqlite3.connect("file:%s/ledger.sqlite?mode=ro" % a["data"], uri=True)
    rows = led.execute("select position_id, symbol, position_side, volume, close_price, close_time_utc, profit, "
                       "net_attrib, entry_time_utc, entry_price, close_reason from closed_deals "
                       "where close_time_utc >= ? order by close_time_utc", (LEARN_SINCE,)).fetchall()
    led.close()
    pos = collections.OrderedDict()
    for pid, sym, side, vol, cpx, ct, prof, net, et, epx, why in rows:
        p = pos.setdefault(pid, dict(pid=pid, symbol=sym, side=1 if side == "BUY" else -1, vol=0.0, profit=0.0, net=0.0,
                                     entry=epx, t_entry=ts(et) if et else None, t_exit=ts(ct), why=why, cvol=0.0))
        p["vol"] += vol or 0; p["profit"] += prof or 0; p["net"] += net if net is not None else (prof or 0)
        p["cpx_w"] = p.get("cpx_w", 0) + (cpx or 0) * (vol or 0); p["t_exit"] = ts(ct); p["why"] = why
    vpp = collections.defaultdict(list)
    for p in pos.values():
        mv = (p["cpx_w"] / p["vol"] - p["entry"]) * p["side"] if p["vol"] else 0
        if abs(mv) > 1e-9 and p["vol"]:
            vpp[p["symbol"]].append(p["profit"] / (p["vol"] * mv))
    vpp = {k: sorted(v)[len(v) // 2] for k, v in vpp.items() if v}
    out = []
    for p in pos.values():
        r = rec.get(int(p["pid"]))
        if not r or not p["t_entry"] or p["symbol"] not in vpp:
            continue
        cand = r.get("req")
        st = strat.get(cand, "?")
        sd = abs(r["fill"] - r["sl"])
        if sd <= 0:
            continue
        usd_r = p["vol"] * vpp[p["symbol"]] * sd
        R = p["net"] / usd_r if usd_r else 0.0
        out.append(dict(acct=acct, symbol=p["symbol"], side=p["side"], t=p["t_entry"], t_exit=p["t_exit"], entry=r["fill"],
                        stop=r["sl"], tp=r["tp"], R=round(R, 3), usd=round(p["net"], 2), why=p["why"], src="BROKER", strat=st,
                        cost_price=max(0.0, (p["profit"] - p["net"]) / (p["vol"] * vpp[p["symbol"]])) if p["vol"] else 0))
    return out


def ic_trades(acct):
    """IC: filled requests from orders.jsonl; outcome from FP M5 bars (proxy, price-offset), until a broker deal
    history export exists (phase-2 gap)."""
    a = ACCOUNTS[acct]
    req = {}; out = []
    for e in jl(a["data"] + "/orders.jsonl"):
        if e.get("kind") == "REQUEST":
            req[e["request_id"]] = e
        elif e.get("kind") == "ACK" and e.get("status") == "FILLED" and e.get("request_id") in req:
            q = req[e["request_id"]]; side = 1 if q["side"] == "BUY" else -1
            t = ts(e["ts_utc"]); fill = float(e["price"]); sl = float(q["stop_loss"]); tp = float(q["take_profit"])
            m5, mt = bars(q["symbol"]); i = bisect.bisect_right(mt, t - 300) - 1
            off = fill - m5[i][4] if i >= 0 else 0.0
            R, tx = simulate(q["symbol"], t, side, fill - off, sl - off, tp=tp - off, cost_price=SPREAD.get(G.SYMMAP.get(q["symbol"]), 0) * 0.5)
            row = dict(acct=acct, symbol=q["symbol"], side=side, t=t, entry=fill, stop=sl, tp=tp, src="IC_BAR_PROXY", strat="MACROSS_M1")
            if R is None:
                row.update(open=True); out.append(row)
            else:
                row.update(R=round(R, 3), t_exit=tx, usd=round(R * float(q.get("est_stop_risk_usd") or 0), 2)); out.append(row)
    return out


def shadow_samples(acct):
    """Signals the live book did NOT take (or took) from the shadow books, outcome simulated on bars with costs."""
    out = []
    for p in glob.glob(ACCOUNTS[acct]["data"] + "/macross-shadow-*.jsonl"):
        book = os.path.basename(p)[len("macross-shadow-"):-6]
        for e in jl(p):
            if not e.get("valid", True) or not e.get("price") or not e.get("stop") or not e.get("side"):
                continue
            sym = e.get("symbol") or ("XAUUSD.r" if "-" not in book else book.split("-", 1)[1])
            if G.SYMMAP.get(sym, sym) not in ("XAUUSD", "GER40"):
                continue
            side = 1 if e["side"] == "BUY" else -1; t = ts(e["ts_utc"])
            R, tx = simulate(sym, t, side, float(e["price"]), float(e["stop"]), tp=float(e.get("take_profit") or 0) or None,
                             cost_price=0.07 if G.SYMMAP.get(sym) == "XAUUSD" else 0.0)
            if R is None:
                continue
            out.append(dict(acct=acct, book=book, symbol=sym, side=side, t=t, t_exit=tx, entry=float(e["price"]),
                            stop=float(e["stop"]), R=round(R, 3), src="SHADOW_SIM", stop_mode=e.get("stop_mode"),
                            signal_key=e.get("signal_key")))
    return out


def decision_counts(acct, since_t):
    c = collections.Counter()
    for f in ("macross-decisions.jsonl", "decisions.jsonl", "entry-quality-decisions.jsonl"):
        for e in jl(os.path.join(ACCOUNTS[acct]["data"], f)):
            t = e.get("now_utc") or e.get("ts_utc") or e.get("ts")
            try:
                if not t or ts(t) < since_t:
                    continue
            except (ValueError, TypeError):
                continue
            d = e.get("decision") or e.get("event") or "?"
            rs = e.get("reason") or (",".join(e.get("reasons") or []) if isinstance(e.get("reasons"), list) else None)
            key = d if not rs else "%s:%s" % (d, rs)
            if "FAIL_CLOSED" in key:
                key = "FAIL_CLOSED (feed gap)"
            c[key] += 1
    return c


def paper_results():
    out = collections.defaultdict(list)
    for a in ("9310", "9839"):
        for e in jl("/var/lib/abutron-ic-demo-%s/scalp-paper.jsonl" % a):
            if e.get("event") == "PAPER_CLOSE":
                out[e["variant"]].append(dict(acct=a, R=float(e["R"]), t=ts(e["ts_utc"]) if e.get("ts_utc") else 0))
    return out


# ------------------------------------------------------------------ scoring
def stats(T, key="R"):
    T = [x for x in T if x.get(key) is not None]
    n = len(T)
    if not n:
        return dict(n=0, exp=0.0, win=0.0, tot=0.0, dd=0.0)
    eq = pk = dd = 0.0
    for x in sorted(T, key=lambda y: y["t"]):
        eq += x[key]; pk = max(pk, eq); dd = max(dd, pk - eq)
    tot = sum(x[key] for x in T)
    return dict(n=n, exp=round(tot / n, 3), win=round(100.0 * sum(1 for x in T if x[key] > 0.05) / n, 1),
                tot=round(tot, 2), dd=round(dd, 2))


def dedupe(T):
    """Same MACROSS signal on several demos -> one sample (avoid counting one market move 4-6 times)."""
    seen = {}; out = []
    for x in sorted(T, key=lambda y: y["t"]):
        k = (G.SYMMAP.get(x["symbol"], x["symbol"]), x["side"], int(x["t"] // 600))
        if k in seen:
            continue
        seen[k] = 1; out.append(x)
    return out


def enrich(T):
    for x in T:
        if "f" not in x:
            try:
                x["f"] = G.features(x["symbol"], x["t"], x["side"], x["entry"], x["stop"], bars=bars(x["symbol"])[0])
            except Exception:   # noqa: BLE001
                x["f"] = None
        x["session"] = G.session(x["t"])
        x["h1_agree"] = (x["f"] or {}).get("h1_agree")
        x["hour_sast"] = dt.datetime.fromtimestamp(x["t"], UTC).astimezone(L.SAST).hour
    return T


# ------------------------------------------------------------------ TEST: walk-forward
def wf(T, keep, base_keep=None):
    """Chronological IS/OOS split. keep(trade)->bool. Returns dict with base/cand stats in both halves + verdict."""
    T = sorted([x for x in T if x.get("R") is not None and (base_keep is None or base_keep(x))], key=lambda y: y["t"])
    k = int(len(T) * WF_SPLIT)
    IS, OOS = T[:k], T[k:]
    r = dict(base_is=stats(IS), base_oos=stats(OOS), cand_is=stats([x for x in IS if keep(x)]),
             cand_oos=stats([x for x in OOS if keep(x)]), split_utc=iso(OOS[0]["t"]) if OOS else None)
    nd_is = len(dedupe([x for x in IS if keep(x)])); nd_oos = len(dedupe([x for x in OOS if keep(x)]))
    r["distinct_signals"] = dict(cand_is=nd_is, cand_oos=nd_oos, oos_total=len(dedupe(OOS)))
    ok = (nd_is >= MIN_IS and nd_oos >= MIN_OOS and len(dedupe(OOS)) >= MIN_OOS_TOTAL
          and r["cand_oos"]["exp"] - r["base_oos"]["exp"] >= MIN_GAIN_OOS
          and r["cand_is"]["exp"] - r["base_is"]["exp"] >= MIN_GAIN_IS
          and r["cand_oos"]["tot"] >= r["base_oos"]["tot"] and r["cand_oos"]["exp"] > 0
          and r["cand_oos"]["dd"] <= r["base_oos"]["dd"] + 1e-9)
    r["pass"] = bool(ok)
    return r


def propose_and_test(P, per_acct, baselines):
    """P = pooled deduped MACROSS trades. Returns list of candidate dicts (tested)."""
    C = []
    syms = sorted({x["symbol"] for x in P})
    for s in syms:
        canon = G.SYMMAP.get(s, s)
        same = lambda x, c=canon: G.SYMMAP.get(x["symbol"], x["symbol"]) == c   # noqa: E731
        r = wf(P, keep=lambda x, f=same: not f(x))
        C.append(dict(id="disable:%s" % canon, kind="disable_symbol", symbol=canon, test=r, auto=True,
                      what="move %s to shadow (no real demo entries)" % canon))
        r = wf(P, keep=lambda x, f=same: (not f(x)) or x.get("h1_agree") == 1.0)
        C.append(dict(id="h1agree:%s" % canon, kind="h1_agree", symbol=canon, test=r, auto=True,
                      what="%s entries only when the H1 EMA10/34 trend agrees" % canon))
    # trading window (widen the overnight pause): select on IS only, validate on OOS
    Ts = sorted([x for x in P if x.get("R") is not None], key=lambda y: y["t"]); k = int(len(Ts) * WF_SPLIT)
    best = None
    for s_ in (7, 8, 9, 10):
        for e_ in (16, 17, 18, 19, 20, 21, 22):
            if (s_, e_) == (7, 22):
                continue
            keep = lambda x, a=s_, b=e_: a <= x["hour_sast"] < b   # noqa: E731
            st = stats([x for x in Ts[:k] if keep(x)])
            if st["n"] >= MIN_IS and (best is None or st["tot"] > best[0]):
                best = (st["tot"], s_, e_)
    if best:
        _, s_, e_ = best
        r = wf(P, keep=lambda x, a=s_, b=e_: a <= x["hour_sast"] < b)
        C.append(dict(id="window:%02d-%02d" % (s_, e_), kind="window", value="%02d:00-%02d:00" % (e_, s_), test=r, auto=True,
                      what="new entries only %02d:00-%02d:00 SAST (pause %02d:00-%02d:00)" % (s_, e_, e_, s_)))
    # entries per day (per account, not deduped); IS-selected
    A = [x for a in per_acct for x in per_acct[a] if x.get("R") is not None]   # all strategies (the day cap is account-wide)
    for x in A:
        x["day"] = dt.datetime.fromtimestamp(x["t"], UTC).astimezone(L.SAST).date().isoformat()
    rank = collections.defaultdict(int)
    for x in sorted(A, key=lambda y: y["t"]):
        rank[(x["acct"], x["day"])] += 1; x["nth"] = rank[(x["acct"], x["day"])]
    As = sorted(A, key=lambda y: y["t"]); k2 = int(len(As) * WF_SPLIT); best = None
    for n in (2, 3, 4, 6, 8, 12):
        st = stats([x for x in As[:k2] if x["nth"] <= n])
        if st["n"] >= MIN_IS and (best is None or st["tot"] > best[0]):
            best = (st["tot"], n)
    if best:
        n = best[1]
        r = wf(A, keep=lambda x, m=n: x["nth"] <= m)
        C.append(dict(id="maxday:%d" % n, kind="max_trades_day", value=n, test=r, auto=True,
                      what="max %d entries per account per day" % n))
    # R target: re-simulate the real trades' exits on bars (proposal only: RR is a code constant today)
    for rr in (1.5, 2.0, 2.5, 4.0):
        for x in P:
            if x.get("R") is not None and x["src"] == "BROKER":
                Rs, _ = simulate(x["symbol"], x["t"], x["side"], x["entry"], x["stop"], rr=rr, cost_price=x.get("cost_price", 0))
                x["R_rr%s" % rr] = Rs
        base3 = [dict(x, R=simulate(x["symbol"], x["t"], x["side"], x["entry"], x["stop"], rr=3.0,
                                    cost_price=x.get("cost_price", 0))[0]) for x in P if x["src"] == "BROKER"]
        alt = [dict(x, R=x.get("R_rr%s" % rr)) for x in P if x["src"] == "BROKER"]
        b = [y for y in base3 if y["R"] is not None]; a2 = [y for y in alt if y["R"] is not None]
        kk = int(len(b) * WF_SPLIT)
        r = dict(base_is=stats(b[:kk]), base_oos=stats(b[kk:]), cand_is=stats(a2[:int(len(a2) * WF_SPLIT)]),
                 cand_oos=stats(a2[int(len(a2) * WF_SPLIT):]))
        r["pass"] = (r["cand_oos"]["n"] >= MIN_OOS and r["cand_oos"]["exp"] - r["base_oos"]["exp"] >= MIN_GAIN_OOS
                     and r["cand_is"]["exp"] - r["base_is"]["exp"] >= MIN_GAIN_IS and r["cand_oos"]["exp"] > 0)
        C.append(dict(id="rr:%s" % rr, kind="rr_target", value=rr, test=r, auto=False,
                      what="take profit at %sR instead of 3R (bar re-simulation; needs a code knob, propose only)" % rr))
    return C


def stop_mode_test(S):
    """Gold stop modes from the shadow books: same signal_key, different stop. Proposal -> ABUTRON_MACROSS_STOP_MODE."""
    by = collections.defaultdict(dict)
    for x in S:
        if x["book"] in ("unfiltered", "fixed20", "swing20") and x.get("signal_key"):
            by[(x["acct"], x["signal_key"])][x["book"]] = x
    out = []
    for mode in ("fixed20", "swing20"):
        pairs = [(v["unfiltered"], v[mode]) for v in by.values() if "unfiltered" in v and mode in v]
        pairs = dedupe([dict(p[0], R_alt=p[1]["R"]) for p in pairs])
        r = wf([dict(x, R=x["R"]) for x in pairs], keep=lambda x: True)
        alt = [dict(x, R=x["R_alt"]) for x in pairs]; k = int(len(alt) * WF_SPLIT)
        r["cand_is"] = stats(alt[:k]); r["cand_oos"] = stats(alt[k:])
        r["pass"] = (r["cand_is"]["n"] >= MIN_IS and r["cand_oos"]["n"] >= MIN_OOS
                     and r["cand_oos"]["exp"] - r["base_oos"]["exp"] >= MIN_GAIN_OOS
                     and r["cand_is"]["exp"] - r["base_is"]["exp"] >= MIN_GAIN_IS and r["cand_oos"]["exp"] > 0)
        out.append(dict(id="stopmode:%s" % mode, kind="stop_mode", value=mode, test=r, auto=True,
                        what="gold stop mode %s instead of recent_swing (shadow-book replay)" % mode))
    return out


# ------------------------------------------------------------------ ML (numpy; ridge for expected R, L2 logistic for P(win))
def fit(X, y, lam=3.0):
    mu = X.mean(0); sd = X.std(0); sd[sd < 1e-9] = 1.0
    Z = (X - mu) / sd
    A = Z.T @ Z + lam * np.eye(Z.shape[1]); w = np.linalg.solve(A, Z.T @ (y - y.mean())); b = float(y.mean())
    yb = (y > 0.05).astype(float); lw = np.zeros(Z.shape[1]); lb = 0.0
    for _ in range(400):
        p = 1 / (1 + np.exp(-(Z @ lw + lb))); g = Z.T @ (p - yb) / len(yb) + lam * lw / len(yb)
        lw -= 0.5 * g; lb -= 0.5 * float((p - yb).mean())
    return dict(features=G.FEATURES, mu=mu.tolist(), sd=sd.tolist(), ridge_w=w.tolist(), ridge_b=b,
                logit_w=lw.tolist(), logit_b=lb, n_train=int(len(y)))


def spearman(a, b):
    if len(a) < 3:
        return 0.0
    ra = np.argsort(np.argsort(a)); rb = np.argsort(np.argsort(b))
    c = np.corrcoef(ra, rb)[0, 1]
    return 0.0 if np.isnan(c) else float(c)


def ml_cycle(samples):
    """Expanding-window walk-forward: train on everything before each fold, predict the fold. Policy = take if
    predicted expected R > 0. Promote-eligible only if it beats 'take all' out of sample."""
    D = sorted([x for x in samples if x.get("f") and x.get("R") is not None], key=lambda y: y["t"])
    n = len(D)
    res = dict(n_samples=n, sources=dict(collections.Counter(x["src"] for x in D)))
    if n < 2 * ML_MIN_OOS:
        res.update(passed=False, reason="NOT_ENOUGH_SAMPLES(%d<%d)" % (n, 2 * ML_MIN_OOS))
        if n >= 20:
            X = np.array([[x["f"][k] for k in G.FEATURES] for x in D]); y = np.clip(np.array([x["R"] for x in D]), -1.5, 4)
            res["model"] = fit(X, y)
        return res
    start = n // 2; folds = 4; edges = [start + (n - start) * i // folds for i in range(folds + 1)]
    preds = []; ys = []
    for i in range(folds):
        tr, te = D[:edges[i]], D[edges[i]:edges[i + 1]]
        X = np.array([[x["f"][k] for k in G.FEATURES] for x in tr]); y = np.clip(np.array([x["R"] for x in tr]), -1.5, 4)
        m = fit(X, y)
        for x in te:
            preds.append(G.predict(m, x["f"])[0]); ys.append(x["R"])
    preds = np.array(preds); ys = np.array(ys)
    keep = preds > 0
    base = dict(n=len(ys), exp=round(float(ys.mean()), 3), tot=round(float(ys.sum()), 2))
    pol = dict(n=int(keep.sum()), exp=round(float(ys[keep].mean()), 3) if keep.any() else 0.0,
               tot=round(float(ys[keep].sum()), 2))
    rho = spearman(preds, ys)
    passed = (len(ys) >= ML_MIN_OOS and keep.mean() >= ML_MIN_KEEP and pol["exp"] - base["exp"] >= MIN_GAIN_OOS
              and pol["tot"] >= base["tot"] and pol["exp"] > 0 and rho >= 0.05)
    X = np.array([[x["f"][k] for k in G.FEATURES] for x in D]); y = np.clip(np.array([x["R"] for x in D]), -1.5, 4)
    model = fit(X, y)
    coef = sorted(zip(G.FEATURES, model["ridge_w"]), key=lambda z: -abs(z[1]))[:5]
    res.update(oos_base=base, oos_policy=pol, spearman=round(rho, 3), keep_frac=round(float(keep.mean()), 2),
               passed=bool(passed), model=model, top_coef=[(k, round(v, 3)) for k, v in coef])
    return res


def ml_forward(state, acct_list):
    """Forward (post-freeze) evidence for the frozen shadow model: live-scored candidates matched to closed trades."""
    sh_ = state.get("ml", {}).get("shadow")
    if not sh_:
        return None
    since = ts(sh_["since"]); rows = []
    for a in acct_list:
        sc = [e for e in jl(ACCOUNTS[a]["data"] + "/ml-gate.jsonl") if e.get("er") is not None
              and e.get("model_version") == sh_["version"] and ts(e["ts_utc"]) >= since]
        rows.extend((a, e) for e in sc)
    return rows


# ------------------------------------------------------------------ adaptive risk
def adaptive_risk(acct, own, state, cur, ceiling, ml_pred=None):
    """own: this account's closed MACROSS trades (R). Returns (new_risk, reason)."""
    rs = state.setdefault("risk", {}).setdefault(acct, {})
    last = ts(rs["changed"]) if rs.get("changed") else 0
    days = (time.time() - last) / 86400.0
    T = sorted([x for x in own if x.get("R") is not None], key=lambda y: y["t"])[-RISK_WINDOW:]
    if len(T) < RISK_MIN_TRADES:
        return cur, "HOLD_FEW_TRADES(%d<%d)" % (len(T), RISK_MIN_TRADES)
    s20 = stats(T); s10 = stats(T[-10:])
    perf = s20["exp"] if ml_pred is None else 0.5 * s20["exp"] + 0.5 * ml_pred
    ceiling = min(L.RISK_MAX, ceiling)
    if (s10["tot"] <= -4.0 or perf < -0.15) and days >= RISK_CUT_COOLDOWN_D:
        new = max(L.RISK_MIN, round(cur * RISK_CUT_FACTOR / 0.05) * 0.05)
        return min(new, ceiling), "CUT: last10 %+.1fR, rolling-20 exp %+.2fR%s" % (s10["tot"], s20["exp"], "" if ml_pred is None else ", ML %+.2fR" % ml_pred)
    if perf >= 0.25 and s10["tot"] >= 2.0 and s20["dd"] < 3.0 and days >= RISK_UP_COOLDOWN_D:
        new = min(ceiling, round((cur + RISK_UP_STEP) / 0.05) * 0.05)
        if new > cur:
            return new, "STEP_UP: rolling-20 exp %+.2fR, last10 %+.1fR, DD %.1fR" % (s20["exp"], s10["tot"], s20["dd"])
        return cur, "HOLD_AT_CEILING(%.2f)" % ceiling
    if cur > ceiling:
        return ceiling, "CLAMP_TO_CEILING"
    return cur, "HOLD: rolling-20 exp %+.2fR, last10 %+.1fR" % (s20["exp"], s10["tot"])


# ------------------------------------------------------------------ live-file guard + apply
def live_manifest():
    """sha256 of every unit/drop-in/env file that belongs to live accounts, non-demo terminals or the FP feed collector."""
    demo_cids = set(FP_CID.values())
    for a in ("9310", "9839"):
        try:
            demo_cids.add(baseline_env(a).get("ABUTRON_IC_CID", "-"))
        except Exception:   # noqa: BLE001
            pass
    files = []
    for p in glob.glob("/etc/systemd/system/*") + glob.glob("/etc/systemd/system/*.d/*") + glob.glob("/etc/abutron/*"):
        b = os.path.basename(p) + " " + os.path.basename(os.path.dirname(p))
        if any(s in b for s in L.LIVE_SUFFIXES) or "fpmarkets-native-feed" in b or "fpmarkets-feed" in b or (
                "abutron-client-mt5-" in b and not any(c in b for c in demo_cids)):
            if os.path.isfile(p):
                files.append(p)
    return {p: sha(p) for p in sorted(files)}


def render_layer(acct, layer, meta):
    head = ["# ABUTRON learner layer for DEMO %s - generated, do not hand-edit (edit via learner or pause it)." % acct,
            "# version=%s generated_utc=%s by=%s" % (meta["version"], meta["utc"], VERSION),
            "# Hard limits: limits.py. Kill switch: touch %s/PAUSE. Revert: see %s/learner-%s-*/REVERT.sh" % (ETC, BACK, acct)]
    for k, why in sorted(meta.get("why", {}).items()):
        head.append("# %s: %s" % (k, why))
    return "\n".join(head + ["%s=%s" % (k, layer[k]) for k in sorted(layer)]) + "\n"


def apply_layer(acct, new_layer, why, baseline, cap, dry, changes):
    old = read_layer(acct)
    if old == new_layer:
        return False
    L.validate_layer(acct, new_layer, baseline, cap, ACCOUNTS[acct]["kind"])
    bw = L.blocked_window()
    if bw:
        raise L.LimitViolation("BLOCKED_WINDOW:" + bw)
    if os.path.exists(os.path.join(ETC, "PAUSE")):
        raise L.LimitViolation("LEARNER_PAUSED")
    diff = {k: (old.get(k), new_layer.get(k)) for k in set(old) | set(new_layer) if old.get(k) != new_layer.get(k)}
    if dry:
        changes.append(dict(acct=acct, diff=diff, dry_run=True)); return False
    before = live_manifest()
    u = now().strftime("%Y%m%dT%H%M%SZ")
    B = os.path.join(BACK, "learner-%s-%s" % (acct, u)); os.makedirs(B, exist_ok=False)
    p = layer_path(acct)
    if os.path.exists(p):
        shutil.copy2(p, B + "/before.env")
    json.dump(before, open(B + "/live.before.sha256.json", "w"), indent=1)
    ver = len(glob.glob(os.path.join(ETC, "history", "%s.v*.env" % acct))) + 1
    meta = dict(version=ver, utc=u, why=why)
    txt = render_layer(acct, new_layer, meta)
    open(B + "/after.env", "w").write(txt)
    with open(B + "/REVERT.sh", "w") as fh:
        fh.write("#!/bin/bash\nset -e\n# learner %s change %s: restore the previous learner layer (runner reads it at its next 30-60 s run;"
                 " no daemon-reload, no terminal restart).\n" % (acct, u))
        fh.write(("cp -a %s/before.env %s\n" % (B, p)) if os.path.exists(p) else ("rm -f %s\n" % p))
        fh.write("echo reverted %s learner layer to before %s\n" % (acct, u))
    with open(B + "/MANIFEST", "w") as fh:
        fh.write("learner %s %s change on DEMO %s (%s)\nfile: %s\ndiff: %s\nwhy: %s\nlive files untouched (hashes before/after).\n"
                 % (VERSION, u, acct, ACCOUNTS[acct]["unit"], p, json.dumps(diff), json.dumps(why)))
    tmp = p + ".tmp"; open(tmp, "w").write(txt); os.chmod(tmp, 0o644); os.replace(tmp, p)
    os.makedirs(os.path.join(ETC, "history"), exist_ok=True)
    shutil.copy2(p, os.path.join(ETC, "history", "%s.v%04d.env" % (acct, ver)))
    after = live_manifest()
    json.dump(after, open(B + "/live.after.sha256.json", "w"), indent=1)
    with open(B + "/SHA256SUMS", "w") as fh:
        for f in sorted(os.listdir(B)):
            if f != "SHA256SUMS":
                fh.write("%s  %s\n" % (sha(os.path.join(B, f)), f))
    if before != after:
        subprocess.run(["bash", B + "/REVERT.sh"], check=False)
        raise L.LimitViolation("LIVE_FILE_HASH_CHANGED_DURING_CHANGE - reverted")
    rec = dict(utc=u, acct=acct, version=ver, diff=diff, why=why, backup=B)
    with open(os.path.join(ROOT, "changelog.jsonl"), "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    changes.append(rec)
    return True


# ------------------------------------------------------------------ main cycle
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--no-apply", action="store_true")
    args = ap.parse_args()
    dry = args.dry_run or args.no_apply
    os.makedirs(ROOT + "/reports", exist_ok=True); os.makedirs(ROOT + "/cycles", exist_ok=True); os.makedirs(ROOT + "/ml/history", exist_ok=True)
    sp = ROOT + "/state.json"
    state = json.load(open(sp)) if os.path.exists(sp) else {"candidates": {}, "risk": {}, "ml": {}}
    t0 = now(); since24 = time.time() - 86400
    notes = []; changes = []; errors = []
    # LEARN
    per = {}; base = {}; layer = {}; cap = {}; flat = {}
    for a in ACCOUNTS:
        try:
            base[a] = baseline_env(a); layer[a] = read_layer(a); cap[a] = ea_cap_loaded(a); flat[a] = open_positions(a)
            per[a] = fp_trades(a) if ACCOUNTS[a]["kind"] == "FP" else ic_trades(a)
        except Exception as exc:   # noqa: BLE001
            errors.append("%s LEARN %s: %s" % (a, type(exc).__name__, str(exc)[:200])); per.setdefault(a, [])
    if errors:   # fail closed: incomplete evidence -> no lifecycle update, no apply, state untouched
        dry = True; notes.append("LEARN errors -> this cycle is report-only (nothing applied, state not saved)")
    closed_all = {a: enrich([x for x in per[a] if x.get("R") is not None]) for a in per}
    closed = {a: [x for x in closed_all[a] if x.get("strat") == "MACROSS_M1"] for a in per}   # the book the knobs control
    P = dedupe([x for a in closed for x in closed[a]])
    S = []
    for a in ACCOUNTS:
        try:
            S.extend(shadow_samples(a))
        except Exception as exc:   # noqa: BLE001
            errors.append("%s SHADOW %s" % (a, exc))
    enrich(S)
    dec = {a: decision_counts(a, since24) for a in ACCOUNTS}
    paper = paper_results()
    score = {}
    for a in closed:
        T = closed[a]
        score[a] = dict(by_strategy={s: stats([x for x in closed_all[a] if x.get("strat") == s]) for s in sorted({x.get("strat") or "?" for x in closed_all[a]})},
                        all=stats(T), last24=stats([x for x in T if x.get("t_exit", 0) >= since24]),
                        by_symbol={s: stats([x for x in T if x["symbol"] == s]) for s in sorted({x["symbol"] for x in T})},
                        by_session={s: stats([x for x in T if x["session"] == s]) for s in ("asia", "london", "ny")},
                        h1={"agree": stats([x for x in T if x["h1_agree"] == 1.0]), "against": stats([x for x in T if x["h1_agree"] == -1.0])})
    pooled = dict(all=stats(P), by_symbol={s: stats([x for x in P if G.SYMMAP.get(x["symbol"]) == s]) for s in sorted({G.SYMMAP.get(x["symbol"], x["symbol"]) for x in P})},
                  by_session={s: stats([x for x in P if x["session"] == s]) for s in ("asia", "london", "ny")},
                  h1={"agree": stats([x for x in P if x["h1_agree"] == 1.0]), "against": stats([x for x in P if x["h1_agree"] == -1.0])})
    # PROPOSE + TEST
    C = propose_and_test(P, closed_all, base) + stop_mode_test(S)
    for v, R in paper.items():
        Rs = [dict(R=r["R"], t=r["t"]) for r in R]; k = int(len(Rs) * WF_SPLIT)
        st, so = stats(Rs[:k]), stats(Rs[k:])
        C.append(dict(id="scalp:%s" % v, kind="promote_scalp", value=v, auto=False,
                      test=dict(cand_is=st, cand_oos=so, pass_=False),
                      what="promote paper scalp %s to real demo (needs a demo execution path: phase 2)" % v))
        C[-1]["test"]["pass"] = (len(Rs) >= 20 and so["exp"] >= 0.10 and st["exp"] > 0)
    # LIFECYCLE: shadow -> live -> demote
    cs = state.setdefault("candidates", {})
    for c in C:
        old = cs.get(c["id"], {})
        st_ = old.get("status")
        if st_ in ("LIVE",):
            pass
        elif c["test"].get("pass") and c["auto"]:
            if st_ != "SHADOW":
                cs[c["id"]] = dict(c, status="SHADOW", since=t0.isoformat(timespec="seconds"))
                notes.append("NEW SHADOW %s: %s" % (c["id"], c["what"]))
        elif c["test"].get("pass"):
            cs[c["id"]] = dict(c, status="PROPOSED_NEEDS_CODE", since=old.get("since") or t0.isoformat(timespec="seconds"))
        else:
            if st_ == "SHADOW":
                notes.append("DROPPED SHADOW %s (re-test failed)" % c["id"])
            cs[c["id"]] = dict(c, status="REJECTED", since=t0.isoformat(timespec="seconds"))
    keepf = {"disable_symbol": lambda c: (lambda x: G.SYMMAP.get(x["symbol"]) != c["symbol"]),
             "h1_agree": lambda c: (lambda x: G.SYMMAP.get(x["symbol"]) != c["symbol"] or x.get("h1_agree") == 1.0),
             "window": lambda c: (lambda x: int(c["value"][6:8]) <= x["hour_sast"] < int(c["value"][:2])),
             "max_trades_day": lambda c: (lambda x: x.get("nth", 1) <= c["value"]),
             "stop_mode": None}
    for cid_, c in cs.items():
        if c.get("status") not in ("SHADOW", "LIVE") or not keepf.get(c["kind"]):
            continue
        fwd = [x for x in P if x["t"] >= ts(c["since"])]
        kp = keepf[c["kind"]](c)
        affected = [x for x in fwd if not kp(x)]; kept = [x for x in fwd if kp(x)]
        c["forward"] = dict(n_fwd=len(fwd), affected=stats(affected), kept=stats(kept))
        if c["status"] == "SHADOW" and len(affected) >= SHADOW_N and stats(affected)["exp"] < 0:
            c["status"] = "PROMOTE"; notes.append("PROMOTE %s after %d forward trades (removed trades %+.2fR avg)" % (cid_, len(affected), stats(affected)["exp"]))
        elif c["status"] == "LIVE" and len(kept) >= DEMOTE_N and stats(kept)["exp"] < DEMOTE_EXP:
            c["status"] = "DEMOTE"; notes.append("DEMOTE %s: live demo expectancy %+.2fR over %d trades" % (cid_, stats(kept)["exp"], len(kept)))
    # ML
    mlr = {}
    try:
        samples = dedupe([x for a in closed_all for x in closed_all[a]] + [x for x in S if x["book"] in ("unfiltered", "h1ema") or x["book"].startswith(("unfiltered-", "h1ema-"))])
        mlr = ml_cycle(samples)
        mls = state.setdefault("ml", {})
        mv = "ml-%s" % t0.strftime("%Y%m%dT%H%MZ")
        if mlr.get("model"):
            if mlr.get("passed") and not mls.get("enforce") and (not mls.get("shadow") or mlr["oos_policy"]["exp"] > mls["shadow"].get("oos_policy", {}).get("exp", -9)):
                mls["shadow"] = dict(version=mv, since=t0.isoformat(timespec="seconds"), oos_policy=mlr["oos_policy"], oos_base=mlr["oos_base"])
                notes.append("ML challenger %s passed walk-forward -> frozen in SHADOW for %d forward trades" % (mv, ML_FWD_N))
            gate_v = mls.get("shadow", {}).get("version") or mv
            gate_model = mls.get("shadow_model") if mls.get("shadow") and mls["shadow"]["version"] != mv and mls.get("shadow_model") else mlr["model"]
            if mls.get("shadow") and mls["shadow"]["version"] == mv:
                mls["shadow_model"] = mlr["model"]
            modes = {a: ("enforce" if mls.get("enforce") else "shadow") for a in ACCOUNTS}
            gate = dict(version=gate_v, written_utc=t0.isoformat(timespec="seconds"), modes=modes, threshold_er=0.0,
                        model=gate_model, note="shadow = score+log only; enforce = block NEW entries with expected R < 0")
            if not dry:
                g = ROOT + "/ml/gate.json"; tmp = g + ".tmp"; json.dump(gate, open(tmp, "w")); os.chmod(tmp, 0o644); os.replace(tmp, g)
                shutil.copy2(g, ROOT + "/ml/history/gate-%s.json" % t0.strftime("%Y%m%dT%H%M%SZ"))
        fw = ml_forward(state, list(ACCOUNTS)) or []
        mlr["forward_scored"] = len(fw)
        # forward evidence: live-scored candidates matched to the closed trade they became (same acct/symbol/side, <=10 min)
        pairs = []
        for a, e in fw:
            t_ = ts(e["ts_utc"]); d_ = str(e.get("side") or "").upper(); sd_ = 1 if d_.startswith("B") else -1
            m_ = [x for x in closed_all.get(a, []) if G.SYMMAP.get(x["symbol"]) == G.SYMMAP.get(e.get("symbol")) and x["side"] == sd_ and abs(x["t"] - t_) <= 600]
            if m_:
                pairs.append((e["er"], m_[0]["R"], m_[0]["t"], a))
        pairs = list({(p[3], p[2]): p for p in pairs}.values())
        mlr["forward_pairs"] = len(pairs)
        if pairs:
            allR = [p[1] for p in pairs]; kept = [p[1] for p in pairs if p[0] >= 0.0]
            mlr["forward"] = dict(n=len(allR), all_exp=round(sum(allR) / len(allR), 3), kept_n=len(kept),
                                  kept_exp=round(sum(kept) / len(kept), 3) if kept else None)
            f_ = mlr["forward"]
            if (not mls.get("enforce") and mls.get("shadow") and f_["n"] >= ML_FWD_N and kept and f_["kept_exp"] > 0
                    and f_["kept_exp"] - f_["all_exp"] >= MIN_GAIN_OOS and not L.blocked_window()):
                mls["enforce"] = mls["shadow"]["version"]; mls["enforce_since"] = t0.isoformat(timespec="seconds")
                notes.append("ML %s PROMOTED to ENFORCE: forward kept %+.2fR x%d vs all %+.2fR x%d" % (mls["enforce"], f_["kept_exp"], f_["kept_n"], f_["all_exp"], f_["n"]))
            elif mls.get("enforce") and f_["kept_n"] >= DEMOTE_N and (f_["kept_exp"] or 0) < DEMOTE_EXP:
                notes.append("ML %s DEMOTED to shadow: forward kept %+.2fR x%d" % (mls["enforce"], f_["kept_exp"], f_["kept_n"]))
                mls["enforce"] = None
        if not dry and mls.get("enforce") is not None:
            g = ROOT + "/ml/gate.json"; gj = json.load(open(g))
            want = {a: ("enforce" if mls.get("enforce") else "shadow") for a in ACCOUNTS}
            if gj.get("modes") != want:
                gj["modes"] = want; tmp = g + ".tmp"; json.dump(gj, open(tmp, "w")); os.replace(tmp, g)
                with open(os.path.join(ROOT, "changelog.jsonl"), "a") as fh:
                    fh.write(json.dumps(dict(utc=t0.isoformat(timespec="seconds"), acct="ALL", ml_gate_modes=want,
                                             revert="cp the previous file from %s/ml/history over %s" % (ROOT, g))) + "\n")
    except Exception as exc:   # noqa: BLE001
        errors.append("ML %s: %s" % (type(exc).__name__, str(exc)[:200]))
    # PROMOTE/DEMOTE -> per-account layer + ADAPTIVE RISK
    risk_rep = {}
    for a in ACCOUNTS:
        try:
            b = base[a]; new = {}; why = {}
            bsyms = [s for s in b.get("ABUTRON_MACROSS_SYMBOLS", "").split(",") if s]
            bsh = [s for s in b.get("ABUTRON_MACROSS_SHADOW_SYMBOLS", "").split(",") if s]
            bh1 = [s for s in b.get("ABUTRON_MACROSS_H1_AGREE_SYMBOLS", "").split(",") if s]
            syms, shd, h1 = list(bsyms), list(bsh), list(bh1)
            for cid_, c in cs.items():
                if c.get("status") == "PROMOTE":
                    c["status"] = "LIVE"; c["live_since"] = t0.isoformat(timespec="seconds")
                if c.get("status") == "DEMOTE":
                    c["status"] = "DEMOTED"; c["demoted"] = t0.isoformat(timespec="seconds")
                if c.get("status") != "LIVE":
                    continue
                own = [s for s in bsyms + bsh if G.SYMMAP.get(s, s) == c.get("symbol")]
                if c["kind"] == "disable_symbol" and own:
                    for s in own:
                        if s in syms and len(syms) > 1:
                            syms.remove(s); shd.append(s)
                    why["ABUTRON_MACROSS_SYMBOLS"] = c["id"]
                elif c["kind"] == "h1_agree" and own:
                    h1 += [s for s in own if s not in h1]; why["ABUTRON_MACROSS_H1_AGREE_SYMBOLS"] = c["id"]
                elif c["kind"] == "window":
                    new["ABUTRON_ENTRY_PAUSE_SAST"] = c["value"]; why["ABUTRON_ENTRY_PAUSE_SAST"] = c["id"]
                elif c["kind"] == "max_trades_day":
                    cur_ = int(b.get("ABUTRON_EQ_MAX_TRADES_DAY", "18") or 18)
                    if c["value"] < cur_:
                        new["ABUTRON_EQ_MAX_TRADES_DAY"] = str(c["value"]); why["ABUTRON_EQ_MAX_TRADES_DAY"] = c["id"]
                elif c["kind"] == "stop_mode" and any(G.SYMMAP.get(s) == "XAUUSD" for s in bsyms) and len(bsyms) == 1:
                    new["ABUTRON_MACROSS_STOP_MODE"] = c["value"]; why["ABUTRON_MACROSS_STOP_MODE"] = c["id"]
            if syms != bsyms:
                new["ABUTRON_MACROSS_SYMBOLS"] = ",".join(syms); new["ABUTRON_MACROSS_SHADOW_SYMBOLS"] = ",".join(shd)
            if h1 != bh1:
                new["ABUTRON_MACROSS_H1_AGREE_SYMBOLS"] = ",".join(h1)
            # adaptive risk
            human = float(b.get("ABUTRON_MACROSS_RISK_PCT", "0.5") or 0.5)
            cur = float(layer[a].get("ABUTRON_MACROSS_RISK_PCT", human))
            if ACCOUNTS[a]["kind"] == "IC":
                ceiling = L.RISK_MAX
            else:
                ceiling = min(cap[a], float(b.get("ABUTRON_FP_PER_TRADE_PCT", cap[a]) or cap[a]))   # never above the loaded EA input
            if ceiling < L.RISK_MIN:
                risk_rep[a] = dict(risk=min(cur, cap[a]), reason="NOT_MANAGED: loaded EA cap %.2f%% < learner floor %.2f%% (waits for the 2%% EA reload)" % (cap[a], L.RISK_MIN), ceiling=cap[a])
            else:
                mlp = None
                if state.get("ml", {}).get("enforce"):
                    sc = [e["er"] for e in jl(ACCOUNTS[a]["data"] + "/ml-gate.jsonl")[-RISK_WINDOW:] if e.get("er") is not None]
                    mlp = sum(sc) / len(sc) if sc else None
                nr, rsn = adaptive_risk(a, closed[a], state, min(cur, L.RISK_MAX), ceiling, mlp)
                nr = round(max(L.RISK_MIN, min(L.RISK_MAX, nr)), 2)
                risk_rep[a] = dict(risk=nr, reason=rsn, ceiling=round(ceiling, 2), human=human, before=cur)
                if abs(nr - human) > 1e-9 or "ABUTRON_MACROSS_RISK_PCT" in layer[a]:
                    new["ABUTRON_MACROSS_RISK_PCT"] = "%.2f" % nr; why["ABUTRON_MACROSS_RISK_PCT"] = "adaptive risk: " + rsn
                    if ACCOUNTS[a]["kind"] == "IC" and nr > float(b.get("ABUTRON_FP_PER_TRADE_PCT", "2.0")):
                        new["ABUTRON_FP_PER_TRADE_PCT"] = "%.2f" % nr; new["ABUTRON_MACROSS_EA_CAP_PCT"] = "%.2f" % nr
            if not dry or args.dry_run:
                if apply_layer(a, new, why, b, cap[a] if ACCOUNTS[a]["kind"] == "FP" else L.RISK_MAX, dry, changes):
                    if "ABUTRON_MACROSS_RISK_PCT" in new and abs(float(new["ABUTRON_MACROSS_RISK_PCT"]) - cur) > 1e-9:
                        state["risk"].setdefault(a, {})["changed"] = t0.isoformat(timespec="seconds")
            else:
                changes.append(dict(acct=a, proposed_layer=new, no_apply=True))
        except Exception as exc:   # noqa: BLE001
            errors.append("%s APPLY %s: %s" % (a, type(exc).__name__, str(exc)[:200]))
    # persist + report
    cyc = dict(utc=t0.isoformat(timespec="seconds"), version=VERSION, dry=dry, score=score, pooled=pooled,
               decisions={a: dict(dec[a].most_common(12)) for a in dec}, candidates=C, ml={k: v for k, v in mlr.items() if k != "model"},
               risk=risk_rep, changes=changes, notes=notes, errors=errors, caps=cap, open_positions={a: flat[a][0] for a in flat},
               paper={v: stats([dict(R=r["R"], t=r["t"]) for r in R]) for v, R in paper.items()}, n_shadow_samples=len(S))
    for c in C:
        c.pop("test_keep", None)
    out = json.dumps(cyc, indent=1, default=str)
    open(ROOT + "/cycles/%s.json" % t0.strftime("%Y%m%dT%H%M%SZ"), "w").write(out)
    if not dry:
        for c in cs.values():
            c.pop("test_keep", None)
        tmp = sp + ".tmp"; json.dump(state, open(tmp, "w"), indent=1, default=str); os.replace(tmp, sp)
    rep = report(cyc, state)
    day = t0.astimezone(L.SAST).date().isoformat()
    open(ROOT + "/reports/%s.md" % day, "w").write(rep)
    print(rep)
    return 0 if not errors else 2


def fs(s):
    return "n=%d exp %+.2fR win %.0f%% tot %+.1fR DD %.1fR" % (s["n"], s["exp"], s["win"], s["tot"], s["dd"]) if s.get("n") else "n=0"


def report(c, state):
    sast = dt.datetime.fromisoformat(c["utc"]).astimezone(L.SAST).strftime("%a %d %b %Y %H:%M SAST")
    o = ["# ABUTRON learner daily report - %s" % sast, "", "Demo accounts only. %s%s" % (c["version"], " (DRY RUN - nothing applied)" if c["dry"] else ""), ""]
    o += ["## 1. What it learned (MACROSS demo trades since 24 Nov, R after costs)", "",
          "Pooled, one sample per signal: " + fs(c["pooled"]["all"])]
    for s, v in c["pooled"]["by_symbol"].items():
        o.append("- %s: %s" % (s, fs(v)))
    for s, v in c["pooled"]["by_session"].items():
        o.append("- session %s: %s" % (s, fs(v)))
    o.append("- H1 trend agrees: %s | against: %s" % (fs(c["pooled"]["h1"]["agree"]), fs(c["pooled"]["h1"]["against"])))
    o += ["", "Per account (all / last 24 h):"]
    for a, v in c["score"].items():
        o.append("- %s MACROSS: %s | 24h %s | open now %s" % (a, fs(v["all"]), fs(v["last24"]), c["open_positions"].get(a)))
        o.append("  - by strategy: " + "; ".join("%s %s" % (k, fs(s)) for k, s in v["by_strategy"].items()))
    o += ["", "Decisions last 24 h (top):"]
    for a, d in c["decisions"].items():
        o.append("- %s: %s" % (a, ", ".join("%s %d" % kv for kv in list(d.items())[:6])))
    o += ["", "Paper scalps: " + (", ".join("%s %s" % (k, fs(v)) for k, v in c["paper"].items()) or "no closed paper trades yet"), "",
          "## 2. Proposed and tested (walk-forward %d/%d, IS gain >= %.2fR, OOS gain >= %.2fR, OOS exp > 0, min %d IS / %d OOS trades)" % (
              WF_SPLIT * 100, 100 - WF_SPLIT * 100, MIN_GAIN_IS, MIN_GAIN_OOS, MIN_IS, MIN_OOS), ""]
    for x in c["candidates"]:
        t = x["test"]
        o.append("- %s %s - %s. base OOS %s -> cand OOS %s" % ("PASS" if t.get("pass") else "fail", x["id"], x["what"],
                 fs(t.get("base_oos", {"n": 0})), fs(t.get("cand_oos", {"n": 0}))))
    m = c["ml"]
    o += ["", "## 3. Machine learning (ridge expected-R + logistic P(win), %d features, expanding walk-forward)" % len(G.FEATURES), ""]
    if m.get("oos_base"):
        o.append("- samples %d %s; OOS take-all %+.2fR x%d (tot %+.1fR) vs ML policy %+.2fR x%d (tot %+.1fR); rank corr %.2f; keeps %.0f%%; %s" % (
            m["n_samples"], m.get("sources"), m["oos_base"]["exp"], m["oos_base"]["n"], m["oos_base"]["tot"], m["oos_policy"]["exp"],
            m["oos_policy"]["n"], m["oos_policy"]["tot"], m["spearman"], 100 * m["keep_frac"], "PASSED -> shadow" if m["passed"] else "did NOT beat the baseline -> stays shadow-only, no effect on trades"))
        o.append("- strongest features: %s" % m.get("top_coef"))
    else:
        o.append("- %s (samples %s %s)" % (m.get("reason"), m.get("n_samples"), m.get("sources")))
    o.append("- live gate mode: %s; forward-scored candidates for the frozen model: %s" % ("ENFORCE" if state.get("ml", {}).get("enforce") else "SHADOW (logs scores, never blocks)", m.get("forward_scored")))
    o += ["", "## 4. Lifecycle", ""]
    for k, v in state.get("candidates", {}).items():
        if v.get("status") in ("SHADOW", "LIVE", "DEMOTED", "PROPOSED_NEEDS_CODE"):
            o.append("- %s: %s since %s %s" % (k, v["status"], v.get("since"), json.dumps(v.get("forward", {}))))
    o += [n for n in ["- " + n for n in c["notes"]]] or ["- no promotions or demotions this cycle"]
    o += ["", "## 5. Risk per trade (hard range %.2f-%.2f%%)" % (L.RISK_MIN, L.RISK_MAX), ""]
    for a, r in c["risk"].items():
        o.append("- %s: %.2f%% (ceiling %s%%, EA cap loaded %s%%) - %s" % (a, r["risk"], r.get("ceiling"), c["caps"].get(a), r["reason"]))
    o += ["", "## 6. Changes applied", ""]
    o += ["- %s v%s %s backup %s" % (x.get("acct"), x.get("version"), json.dumps(x.get("diff")), x.get("backup")) for x in c["changes"] if x.get("backup")] or ["- none"]
    pr = [x for x in c["changes"] if not x.get("backup") and (x.get("proposed_layer") or x.get("diff"))]
    o += ["- not applied (dry/no-apply): %s %s" % (x["acct"], json.dumps(x.get("proposed_layer") or x.get("diff"))) for x in pr]
    if c["errors"]:
        o += ["", "## Errors", ""] + ["- " + e for e in c["errors"]]
    return "\n".join(o) + "\n"


if __name__ == "__main__":
    sys.exit(main())
