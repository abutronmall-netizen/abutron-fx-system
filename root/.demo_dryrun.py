import json, os, re, sys, glob, sqlite3, subprocess, importlib.util
from types import SimpleNamespace
STG = sys.argv[1]
def load(name, path):
    sp = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
sz = load("demo_sizer", STG + "/sizer/demo_sizer.py")
ros = load("ros_entry_stg", STG + "/fpdemos/research_os_entry.py")
nas = load("nas_stg", STG + "/fpdemos/native_agentic_sizing.py")
R = json.load(open("/var/lib/abutron-research-os/research-os.json"))
plans = {}
for b in R["brokers"]:
    for s in b["symbols"]:
        p = s.get("plan") or {}
        if p.get("entry") and p.get("stop"):
            plans[(b["broker"], s["broker_symbol"])] = (p["direction"], float(p["entry"]), float(p["stop"]))
        elif p.get("entry") and p.get("stop_loss"):
            plans[(b["broker"], s["broker_symbol"])] = (p["direction"], float(p["entry"]), float(p["stop_loss"]))
IC_EA_MAX = {"XAUUSD": 0.10, "DE40": 2.0, "EURUSD": 0.50, "GBPUSD": 0.50, "USDJPY": 0.50, "AUDUSD": 0.50, "USTEC": 2.0,
             "US30": 2.0, "US500": 5.0, "XTIUSD": 1.0, "USDCHF": 0.50, "NZDUSD": 0.50, "BTCUSD": 0.10}
rows = []
TYP = {"DE40": 40, "GER40": 40, "USTEC": 60, "US100": 60, "US30": 120, "US500": 15, "EURUSD": 0.0020, "GBPUSD": 0.0025,
       "USDJPY": 0.30, "USDCHF": 0.0020, "XTIUSD": 0.60, "NZDUSD": 0.0015, "AUDUSD": 0.0015, "XAUUSD": 15, "BTCUSD": 800}
print("brokers in plans:", sorted({k[0] for k in plans}))
for a in ("9310", "9839"):
    env = subprocess.run(["systemctl", "show", "abutron-ic-demo-%s.service" % a, "-p", "Environment", "--no-pager"], capture_output=True, text=True).stdout
    cid = re.search(r"ABUTRON_IC_CID=(\w+)", env).group(1)
    L = open("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files/ABXIC_TRADE_ACCOUNT_V1.txt" % cid).read().splitlines()
    kv = {r.split("\t")[0]: r.split("\t")[1] for r in L if r.count("\t") == 1}
    eq = float(kv["EQUITY"])
    prisk = sum(float(r.split("\t")[2]) for r in L if r.startswith("PRISK\t") and r.split("\t")[3] == "1")
    room34 = eq * 0.34 - prisk
    print("IC %s equity %.2f open_stop_risk %.2f (%.1f%%) room_to_34%% %.2f" % (a, eq, prisk, prisk * 100 / eq, room34))
    for r in L:
        if not r.startswith("SPEC\t"): continue
        x = r.split("\t"); sym = x[1]; ts, tvl, vmin, vmax, step = float(x[4]), float(x[5]), float(x[7]), float(x[8]), float(x[9])
        canon = sym.replace(".r", "")
        k = next((k for k in plans if k[0].startswith("ic") and k[1] in (sym, canon)), None)
        tag = ""
        if k:
            d, e, s = plans[k]
        elif canon in TYP:
            d, e = "BUY", float(x[13]); s = e - TYP[canon]; tag = " [typical stop, no live plan]"
        else:
            rows.append((a, eq, sym, None, None, None, "NO_STOP")); continue
        lpl = abs(e - s) / ts * tvl
        try:
            o = sz.size(eq, 2.0, lpl, vmin, min(vmax, IC_EA_MAX.get(canon, 0.0) or vmax), step, 7.0)
            note = ("MINLOT" if o["minlot_used"] else "") + (" CLAMP_MAX" if o["clamped_to_max"] else "")
            if o["risk_usd"] > room34: note += " OWNER_GUARD_WOULD_SHRINK/SKIP"
            rows.append((a, eq, sym, abs(e - s), o["volume"], o["risk_pct"], (note.strip() or "OK") + tag))
        except sz.SizerSkip as ex:
            rows.append((a, eq, sym, abs(e - s), 0, round(vmin * lpl * 100 / eq, 2), "SKIP " + str(ex) + tag))
EA = {"0512": 2.0, "1622": 0.20, "1636": 0.20, "2582": 0.20}
CIDS = {"0512": "35b81a287b6a030f2f46ff426b135e6c", "1622": "14eef404262094655b2040c8ced86a53", "1636": "80cf848587fcec6311dd93560c1c46c6", "2582": "6c396441ac5d4b76b2f1ffaf2951beb3"}
for a in ("0512", "1622", "1636", "2582"):
    SR = glob.glob("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files/ABUTRON_FP_POSITION_STOP_RISK_V1_*.txt" % CIDS[a])[0]
    SL = open(SR).read().splitlines()
    eq = float(SL[8]); openrisk = sum(float(l.split("\t")[8]) for l in SL if l.startswith("P\t"))
    os.environ.update(ABUTRON_SIZER="1", ABUTRON_SIZER_RISK_PCT="2.0", ABUTRON_ROS_RISK_PCT="2.0", ABUTRON_ROS_CAP_HEADROOM="0.95",
                      ABUTRON_MACROSS_EA_CAP_PCT=str(EA[a]), ABUTRON_NO_OWNER_AGG_CAP="1", ABUTRON_FP_OPEN_RISK_GUARD_PCT="34")
    cap, info = ros.trade_cap(0.02)
    print("FP %s equity %.2f open_stop_risk %.2f (%.1f%%) trade_cap %.4f limited_by %s" % (a, eq, openrisk, openrisk * 100 / eq, cap, info["limited_by"]))
    spec = json.load(open("/var/lib/abutron-v9-production-fp-%s/native-cost-report.json" % a)).get("instruments", {})
    for sym, s in sorted(spec.items()):
        canon = sym.replace(".r", "")
        k = next((k for k in plans if k[0].startswith("fp") and k[1] in (sym, canon)), None)
        tag = ""
        if k:
            d = plans[k][0]; dist = abs(plans[k][1] - plans[k][2])
        elif canon in TYP:
            d, dist, tag = "BUY", TYP[canon], " [typical stop, no live plan]"
        else:
            rows.append((a, eq, sym, None, None, None, "NO_STOP")); continue
        e = s["ask"] if d == "BUY" else s["bid"]   # entry at the last broker quote, plan stop distance kept
        st = e - dist if d == "BUY" else e + dist
        nspec = dict(s, min_lots=s["volume_min"], max_lots=s["volume_max"], stops_level_points=s["stops_level"],
                     freeze_level_points=s["freeze_level"], pnl_probe_displacement_ticks=s["probe_ticks"],
                     broker_tick_value_loss=s["tick_value_loss"], tick_age_ms=0, recent_quote_range=0)
        c = SimpleNamespace(symbol=sym, direction=d, price=e, stop_loss=st, risk_fraction=1.0)
        try:
            p = nas.plan_native_agentic_order(c, nspec, equity_usd=eq, owner_open_risk_usd=openrisk, owner_equity_usd=eq,
                                              per_trade_risk_pct=cap, rr=3.0)
            rows.append((a, eq, sym, round(abs(p["price"] - p["stop_loss"]), 5), p["volume"], round(p["estimated_stop_risk_usd"] * 100 / eq, 3),
                         "OK" + (" (EA cap %.2f%%)" % EA[a] if EA[a] < 2 else "") + tag))
        except Exception as ex:
            rows.append((a, eq, sym, dist, 0, None, "SKIP " + str(ex) + tag))
print("%-5s %10s %-9s %12s %7s %7s  %s" % ("acct", "equity", "symbol", "stop_dist", "lots", "risk%", "note"))
for r in rows:
    print("%-5s %10.2f %-9s %12s %7s %7s  %s" % (r[0], r[1], r[2], r[3] if r[3] is None else round(r[3], 5), r[4], r[5], r[6]))
