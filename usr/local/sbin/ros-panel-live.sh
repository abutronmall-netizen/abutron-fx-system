#!/bin/bash
# Research OS panel live publisher (12 Dec 2026). DISPLAY ONLY.
# Re-runs the Research OS scanner read-only WITHOUT persistent state (no ledger, no bar
# archive, no episodes) and WITHOUT the research-cycle signal publisher, then publishes
# only the public panel file /var/www/apex-landing/research-os/market-trend.json.
# Does not write research-os.json, the ledger, strategy-plans or anything a runner reads.
set -euo pipefail
R=/run/abutron-ros-panel-live
S=/var/lib/abutron-research-os
PUB=/var/www/apex-landing/research-os/market-trend.json
install -d -m 0750 -o researchos -g researchos "$R" "$R/ic" "$R/ctx"

# Stage IC DEMO exports exactly like stage-feed.sh (read-only on the source, identity lines blanked).
for pat in ABUTRON_IC_QUOTES_V1 ABUTRON_IC_BARS_V1; do
  f=$(ls -t /var/lib/private/abutron-client-mt5-*/terminal/MQL5/Files/${pat}.txt 2>/dev/null | head -1 || true)
  [ -n "$f" ] || continue
  envline=$(sed -n 6p "$f" | tr -d '\0\r'); srvline=$(sed -n 4p "$f" | tr -d '\0\r')
  if [ "$envline" != "DEMO" ] || [ "$srvline" != "ICMarketsSC-Demo" ]; then continue; fi
  out="$R/ic/$(basename "$f")"
  tr -d '\0' < "$f" | awk 'NR>=3 && NR<=5 {print "-"; next} {print}' > "$out.tmp"
  touch -r "$f" "$out.tmp"; chown researchos:researchos "$out.tmp"; chmod 0640 "$out.tmp"; mv -f "$out.tmp" "$out"
done
ROS_CTX_DIR="$R/ctx" /usr/bin/python3 /opt/abutron-research-os/bin/stage_ctx.py >/dev/null 2>&1 || true
chown -R researchos:researchos "$R/ctx" 2>/dev/null || true

cd /opt/abutron-research-os
runuser -u researchos -- env PYTHONPATH=/opt/abutron-research-os/src PYTHONDONTWRITEBYTECODE=1 \
  ABUTRON_ROS_MAIN_TRADEABLE_SYMBOLS=ic_markets:BTCUSD \
  /opt/abutron-research-os/venv/bin/python -B -m app.research_os.cli \
  --ic-dir "$R/ic" --jm-dir "$S/feeds/justmarkets" --um-dir "$S/feeds/ultima" --ctx-dir "$R/ctx" \
  --out "$R/report.json" --public-out "$R/public.json" >/dev/null

# Carry over the 15-min scan's track record / comparison / ledger (admin sections) and Bots now, unchanged.
/usr/bin/python3 - "$R/public.json" "$S/market-trend.json" "$R/final.json" <<'PY'
import json, sys
new = json.load(open(sys.argv[1]))
try:
    base = json.load(open(sys.argv[2]))
except Exception:
    base = {}
for k in ("track_record", "comparison", "ledger"):
    if k in base:
        new[k] = base[k]
    else:
        new.pop(k, None)
# "Bots now" per symbol comes from the comparison, which needs the saved ledger; reuse the 15-min scan's values.
base_runs = {}
for m in base.get("markets", []):
    for s in m.get("symbols", []):
        base_runs[(m.get("broker"), s.get("symbol"))] = s.get("runners")
for m in new.get("markets", []):
    for s in m.get("symbols", []):
        r = base_runs.get((m.get("broker"), s.get("symbol")))
        if r is not None:
            s["runners"] = r

# ---- "Bots now" = real open positions per IC demo bot per market (12 Dec 2026, display only) ----
# Source: client trade-history export (/var/lib/apex-signup/client-trade-history, refreshed every 60 s),
# same approach as apex-ros-activity-feed.py. If that export is missing/stale (>10 min), fall back to the runner status count
# (the runner feed file carries no positions).
import os, glob as _glob, datetime as _dt
_TH_DIR = "/var/lib/apex-signup/client-trade-history"
_BOTS = [("IC demo A", "/var/lib/abutron-ic-demo-9310"), ("IC demo B", "/var/lib/abutron-ic-demo-9839")]
_ALIAS = {"DE40": "GER40", "USTEC": "US100", "NAS100": "US100", "SPX500": "US500", "DJ30": "US30", "WS30": "US30", "XTI": "XTIUSD", "WTI": "XTIUSD"}

def _canon(sym):
    s = str(sym or "").upper().strip()
    if "." in s:
        s = s.split(".")[0]
    for suf in ("-ECN", "_ECN", "#"):
        s = s.replace(suf, "")
    return _ALIAS.get(s, s)

def _side(x):
    x = str(x or "").upper()
    if x in ("BUY", "0", "POSITION_TYPE_BUY"): return "BUY"
    if x in ("SELL", "1", "POSITION_TYPE_SELL"): return "SELL"
    return x or "?"

def _age(iso):
    try:
        return _dt.datetime.now(_dt.timezone.utc).timestamp() - _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None

def _export_positions(root):
    try:
        st = json.load(open(os.path.join(root, "status.json")))
    except Exception:
        return None
    suf = st.get("connection_id_suffix")
    if not suf or not isinstance(suf, str) or not suf.isalnum():
        return None
    names = [n for n in _glob.glob(os.path.join(_TH_DIR, "*.json")) if n.endswith(suf + ".json")]
    if len(names) != 1:
        return None
    try:
        d = json.load(open(names[0]))
    except Exception:
        return None
    if not isinstance(d, dict) or d.get("available") is False or d.get("stale") is True:
        return None
    age = _age(d.get("source_synced_at_utc") or d.get("generated_at_utc"))
    if age is None or age > 600:
        return None
    pos = d.get("positions")
    if not isinstance(pos, list):
        return None
    return [{"symbol": _canon(p.get("symbol")), "side": _side(p.get("side"))} for p in pos if isinstance(p, dict)], "trade-history"

def _bot_positions(root):
    r = _export_positions(root)
    if r is not None:
        return r
    try:
        st = json.load(open(os.path.join(root, "status.json")))
        n = st.get("open_positions")
    except Exception:
        n = None
    return None, ("runner-count:%s" % n if isinstance(n, int) else "unavailable")

_bot_data = [(lab, ) + _bot_positions(root) for lab, root in _BOTS]
for m in new.get("markets", []):
    if m.get("broker") != "ic_markets":
        continue
    for s in m.get("symbols", []):
        sym = _canon(s.get("symbol"))
        rows = []
        for lab, pos, src in _bot_data:
            if pos is None:
                rows.append({"runner": lab, "source": src, "buy": None, "sell": None})
                continue
            b = sum(1 for p in pos if p["symbol"] == sym and p["side"] == "BUY")
            sl = sum(1 for p in pos if p["symbol"] == sym and p["side"] == "SELL")
            rows.append({"runner": lab, "source": src, "buy": b, "sell": sl})
        s["bots_now"] = rows

new["panel_live"] = True
json.dump(new, open(sys.argv[3], "w"), indent=1)
PY
install -m 0644 -o root -g root "$R/final.json" "$PUB.tmp"
mv -f "$PUB.tmp" "$PUB"
