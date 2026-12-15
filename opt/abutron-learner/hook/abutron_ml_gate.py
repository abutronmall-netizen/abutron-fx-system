"""ABUTRON learner ML entry gate (DEMO only). Shared by the daily learner (training) and the demo runners (scoring).
Features are computed ONLY from closed FP M5 bars (read-only SQLite archive) up to the entry time, so training and
live scoring use the same code. Model file: /var/lib/abutron-learner/ml/gate.json (written by the learner only).
Modes per account: off | shadow (score + log, never blocks) | enforce (block NEW entries scoring below threshold).
Any error -> no block (the gate can only remove trades; failing open = the unchanged baseline book).
Never places, closes or modifies orders."""
import bisect, json, math, os, sqlite3, time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ARCHIVE = "/var/lib/abutron-fp-native-m5-archive/broker-closed-m5.sqlite3"
MODEL = os.environ.get("ABUTRON_ML_GATE_MODEL", "/var/lib/abutron-learner/ml/gate.json")
SAST = ZoneInfo("Africa/Johannesburg")
LIVE = ("5274", "9392", "0322", "6310", "5176")
SYMMAP = {"XAUUSD.r": "XAUUSD", "XAUUSD": "XAUUSD", "GER40": "GER40", "DE40": "GER40", "US100": "US100",
          "USTEC": "US100", "BTCUSD": "BTCUSD", "EURUSD.r": "EURUSD", "USDCHF.r": "USDCHF", "US30": "US30",
          "SP500": "SP500", "US500": "SP500"}
FEATURES = ["bias", "side", "h1_agree", "h1_slope", "dist_ema34", "stop_atr", "m15_mom", "range_1h",
            "s_asia", "s_london", "s_ny", "gold", "index"]


def ema(x, n):
    a = 2.0 / (n + 1.0); out = []; e = None
    for v in x:
        e = v if e is None else a * v + (1 - a) * e
        out.append(e)
    return out


def agg(bars, sec):
    out = []
    for b in bars:
        t = b[0] // sec * sec
        if out and out[-1][0] == t:
            o = out[-1]; o[2] = max(o[2], b[2]); o[3] = min(o[3], b[3]); o[4] = b[4]
        else:
            out.append([t, b[1], b[2], b[3], b[4]])
    return out


def atr(bars, n=14):
    tr = []; pc = None
    for b in bars:
        tr.append(b[2] - b[3] if pc is None else max(b[2] - b[3], abs(b[2] - pc), abs(b[3] - pc))); pc = b[4]
    return ema(tr, n)


_CACHE = {}


def load_m5(sym, account="0512", since=None):
    """Closed M5 bars [t, o, h, l, c] from the archive (read-only), one row per bar start."""
    s = SYMMAP.get(sym, sym)
    key = (s, account)
    if key in _CACHE and time.time() - _CACHE[key][0] < 600:
        return _CACHE[key][1]
    db = sqlite3.connect("file:%s?mode=ro" % ARCHIVE, uri=True, timeout=5)
    try:
        q = ("select start_time_utc, open, high, low, close from closed_m5 where account=? and symbol=? "
             "group by start_time_utc order by start_time_utc")
        rows = [list(r) for r in db.execute(q, (account, s))]
    finally:
        db.close()
    _CACHE[key] = (time.time(), rows)
    return rows


def session(t):
    d = datetime.fromtimestamp(t, timezone.utc).astimezone(SAST); m = d.hour * 60 + d.minute
    return "asia" if m < 9 * 60 else ("london" if m < 15 * 60 + 30 else "ny")


def features(sym, t, side, price, stop, bars=None):
    """Features at entry time t (UTC epoch) from bars CLOSED before t. side: +1 buy / -1 sell. None if not enough data."""
    m5 = bars if bars is not None else load_m5(sym)
    i = bisect.bisect_right([b[0] for b in m5], t - 900)   # bars closed >=10 min before t (archive lag), same in training and live
    hist = m5[max(0, i - 12 * 24 * 6):i]
    if len(hist) < 12 * 60:
        return None
    h1 = agg(hist, 3600)
    if h1 and h1[-1][0] + 3600 > t:
        h1 = h1[:-1]
    m15 = agg(hist, 900)
    if m15 and m15[-1][0] + 900 > t:
        m15 = m15[:-1]
    if len(h1) < 40 or len(m15) < 8:
        return None
    c = [b[4] for b in h1]; f = ema(c, 10); s = ema(c, 34); a = atr(h1)[-1] or 1e-9
    sd = abs(price - stop) if stop else a
    last12 = hist[-12:]
    ss = session(t)
    s_ = SYMMAP.get(sym, sym)
    return {"bias": 1.0, "side": float(side), "h1_agree": 1.0 if (f[-1] - s[-1]) * side > 0 else -1.0,
            "h1_slope": max(-5, min(5, (f[-1] - f[-4]) / a * side)),
            "dist_ema34": max(-8, min(8, (price - s[-1]) / a * side)),
            "stop_atr": max(0, min(6, sd / a)),
            "m15_mom": max(-6, min(6, (m15[-1][4] - m15[-5][4]) / a * side)),
            "range_1h": max(0, min(8, (max(b[2] for b in last12) - min(b[3] for b in last12)) / a)),
            "s_asia": 1.0 if ss == "asia" else 0.0, "s_london": 1.0 if ss == "london" else 0.0,
            "s_ny": 1.0 if ss == "ny" else 0.0, "gold": 1.0 if s_ == "XAUUSD" else 0.0,
            "index": 1.0 if s_ in ("GER40", "US100", "US30", "SP500") else 0.0}


def predict(model, x):
    """Expected R (ridge) and P(win) (logistic) for one feature dict, with the model's own standardisation."""
    v = [(x[k] - model["mu"][j]) / model["sd"][j] for j, k in enumerate(model["features"])]
    er = model["ridge_b"] + sum(w * z for w, z in zip(model["ridge_w"], v))
    lo = model["logit_b"] + sum(w * z for w, z in zip(model["logit_w"], v))
    pw = 1.0 / (1.0 + math.exp(-max(-30, min(30, lo))))
    return er, pw


def score(account, cand):
    """Runner hook. Returns dict(mode, block, er, pw, ...) or None. Never raises."""
    try:
        if not account or any(s in str(account) for s in LIVE):
            return None
        g = json.load(open(MODEL))
        mode = (g.get("modes") or {}).get(str(account), "off")
        if mode not in ("shadow", "enforce"):
            return None
        sym = cand.get("symbol"); d = str(cand.get("direction") or cand.get("side") or "").upper()
        side = 1 if d.startswith("B") else (-1 if d.startswith("S") else 0)
        price = float(cand.get("price") or 0); stop = float(cand.get("stop_loss") or 0)
        if not side or not price:
            return None
        x = features(sym, time.time(), side, price, stop)
        if x is None:
            return {"mode": mode, "block": False, "reason": "ML_NO_FEATURES"}
        er, pw = predict(g["model"], x)
        thr = float(g.get("threshold_er", 0.0))
        block = mode == "enforce" and er < thr
        return {"mode": mode, "block": bool(block), "er": round(er, 4), "pw": round(pw, 4), "thr": thr,
                "model_version": g.get("version"), "features": {k: round(v, 4) for k, v in x.items()}}
    except Exception as exc:   # noqa: BLE001 - never break the runner
        return {"mode": "error", "block": False, "reason": "ML_GATE_ERROR:" + type(exc).__name__}


def log(data_root, account, cand, res):
    try:
        rec = dict(res or {}, ts_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"), account=str(account),
                   symbol=cand.get("symbol"), side=cand.get("direction") or cand.get("side"),
                   price=cand.get("price"), stop_loss=cand.get("stop_loss"), candidate_id=cand.get("candidate_id"))
        with open(os.path.join(data_root, "ml-gate.jsonl"), "a") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception:   # noqa: BLE001
        pass
