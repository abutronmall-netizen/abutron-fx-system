"""Eddi premium/discount zone filter (David 11 Dec 2026 04:53 SAST, pt626u "run it together").
Study: /root/eddi-ros-study (zone check on H1, last 24 closed bars). SELL only if the entry price is ABOVE the midpoint of the
24-bar high/low range (premium); BUY only if BELOW it (discount). Exactly midpoint = skip. Eddi signals only (copier.py hook).
Pure python, no numpy (copier venv has none). Fail safe: any problem reading bars -> decision NO_DATA -> signal skipped.
Bars: M5 archive of the Research OS (ic_markets XAUUSD-M5.csv: epoch_open_utc,o,h,l,c) aggregated into UTC-hour H1 bars."""
import os
H1 = 3600
ARCH = os.environ.get("TG_EDDI_ZONE_BARS", "/var/lib/abutron-research-os/bars/ic_markets/XAUUSD-M5.csv")
NBARS = 24
MAX_GAP_S = 3 * 3600          # newest closed H1 bar must have closed within 3 h of the signal time (market-hours sanity / stale-feed guard)

def read_m5(path=ARCH, tail_bytes=200000):
    rows = []
    with open(path, "rb") as fh:
        fh.seek(0, 2); size = fh.tell(); fh.seek(max(0, size - tail_bytes))
        data = fh.read().decode("ascii", "replace")
    for line in data.splitlines()[1:] if size > tail_bytes else data.splitlines():
        x = line.strip().split(",")
        if len(x) < 5: continue
        try: rows.append((int(x[0]), float(x[2]), float(x[3])))     # open_time, high, low
        except ValueError: continue
    return rows

def h1_bars(rows, t):
    """-> list of (bucket_start, hi, lo) for H1 buckets CLOSED at or before t (bucket_start + 3600 <= t), ascending."""
    b = {}
    for ot, hi, lo in rows:
        k = ot - ot % H1
        if k + H1 > t: continue
        v = b.get(k)
        if v is None: b[k] = [hi, lo, 1, ot]
        else:
            if hi > v[0]: v[0] = hi
            if lo < v[1]: v[1] = lo
            v[2] += 1
            if ot > v[3]: v[3] = ot
    return [(k, v[0], v[1], v[2], v[3]) for k, v in sorted(b.items())]

def zone_decision(rows, t, side, price, nbars=NBARS):
    """-> dict(decision=OK|SKIP_ZONE_DISCOUNT|SKIP_ZONE_PREMIUM|SKIP_ZONE_NO_DATA, mid, hi, lo, ...)
    SKIP_ZONE_DISCOUNT = a SELL whose entry is not in premium (at/below the midpoint). SKIP_ZONE_PREMIUM = a BUY whose entry is not in discount."""
    out = dict(side=side, price=price, nbars=nbars)
    try:
        if side not in ("BUY", "SELL") or price is None or not (price > 0): out.update(decision="SKIP_ZONE_NO_DATA", why="BAD_INPUT"); return out
        bars = h1_bars(rows, int(t))
        if len(bars) < nbars: out.update(decision="SKIP_ZONE_NO_DATA", why="ONLY_%d_H1_BARS" % len(bars)); return out
        w = bars[-nbars:]
        if int(t) - (w[-1][0] + H1) > MAX_GAP_S: out.update(decision="SKIP_ZONE_NO_DATA", why="STALE_LAST_H1_CLOSED_%ds_BEFORE_SIGNAL" % (int(t) - (w[-1][0] + H1))); return out
        if w[-1][4] < w[-1][0] + 2700: out.update(decision="SKIP_ZONE_NO_DATA", why="LAST_H1_BAR_INCOMPLETE"); return out
        hi = max(x[1] for x in w); lo = min(x[2] for x in w)
        if not (hi > lo): out.update(decision="SKIP_ZONE_NO_DATA", why="DEGENERATE_RANGE"); return out
        mid = (hi + lo) / 2.0
        out.update(hi=round(hi, 3), lo=round(lo, 3), mid=round(mid, 3), range_pos=round((price - lo) / (hi - lo), 3), last_h1_close_utc=w[-1][0] + H1)
        if side == "SELL": out["decision"] = "OK" if price > mid else "SKIP_ZONE_DISCOUNT"
        else: out["decision"] = "OK" if price < mid else "SKIP_ZONE_PREMIUM"
        return out
    except Exception as ex:   # fail safe
        out.update(decision="SKIP_ZONE_NO_DATA", why="ERROR_%s:%s" % (type(ex).__name__, str(ex)[:80])); return out

def prepare(t, path=ARCH):
    """Read the archive once per signal. -> rows or None (unreadable)."""
    try:
        rows = read_m5(path)
        return rows or None
    except Exception:
        return None
