#!/usr/bin/env python3
"""Read-only: log broker TP/SL distances of new FP demo positions (v1.15 check). Never touches orders."""
import glob, os, time, json
from datetime import datetime, timezone
C = {"0512": "35b81a287b6a030f2f46ff426b135e6c", "1622": "14eef404262094655b2040c8ced86a53",
     "1636": "80cf848587fcec6311dd93560c1c46c6", "2582": "6c396441ac5d4b76b2f1ffaf2951beb3"}
OUT = os.path.join(open("/root/.ea115_backup").read().strip(), "rr-receipts.log")
seen = {}
end = time.time() + 10 * 3600
while time.time() < end:
    for a, c in C.items():
        for p in glob.glob("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files/ABUTRON_FP_POSITION_STOP_RISK_V1_*.txt" % c):
            try: lines = open(p, encoding="utf-8-sig").read().splitlines()
            except OSError: continue
            for l in lines:
                if not l.startswith("P\t"): continue
                f = l.split("\t")
                try: t, sym, side, e, sl, tp = f[1], f[2], f[3], float(f[5]), float(f[6]), float(f[7])
                except (IndexError, ValueError): continue
                key = (a, t)
                sd, td = abs(e - sl), abs(tp - e)
                rr = round(td / sd, 3) if sd > 0 else None
                st = (sl, tp)
                if seen.get(key) != st:
                    first = key not in seen
                    seen[key] = st
                    with open(OUT, "a") as o:
                        o.write("%s %s acct=%s ticket=%s %s side=%s entry=%s sl=%s tp=%s sl_dist=%.5f tp_dist=%.5f rr=%s\n" % (
                            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "NEW" if first else "CHANGED",
                            a, t, sym, side, e, sl, tp, sd, td, rr))
    time.sleep(3)
