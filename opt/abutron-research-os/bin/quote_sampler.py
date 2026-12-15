#!/usr/bin/env python3
"""Abutron Research OS quote sampler. READ-ONLY: no trade functions, no terminal writes, no network.

Turns the live-gold bid/ask that the JustMarkets and Ultima terminals already publish in ABXVP_STATE_V1.txt
(SPEC XAUUSD line + UTC header epoch) into Research OS feed files, so no terminal restart and no new EA is needed.
Only the server name, gold symbol name, header epoch and the SPEC XAUUSD bid/ask are taken from that file; balance,
equity and every other line are never kept, logged or written.

Per feed it builds M1 bars from 2-second samples (bid based, so highs/lows are sampled, not tick exact), aggregates
M5/M15/H1/H4, and fills history that does not exist natively yet with IC Markets XAUUSD bars shifted by the measured
broker offset, flagged as seeded (9th column "S"). It also writes IC-basis M5 bars (broker price minus measured
offset vs IC) so the research cycle can use them as gap filler on a common price scale.
"""
import collections, csv, glob, json, os, statistics, sys, tempfile, time

CLIENTS = "/var/lib/private"
FILES = CLIENTS + "/abutron-client-mt5-*/terminal/MQL5/Files/"
ROOT = os.environ.get("ROS_FEEDS_DIR", "/var/lib/abutron-research-os/feeds")
NORM = os.environ.get("ROS_NORM_DIR", "/var/lib/abutron-research-os/bars-ic-basis")
FEEDS = {
    "justmarkets": {"prefix": "ABUTRON_JM_", "server": "JustMarkets-"},
    "ultima": {"prefix": "ABUTRON_UM_", "server": "UltimaMarkets-"},
}
TF = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400}
KEEP_BARS = 300
LOAD_DAYS = 14
STALE_STATE_S = 20      # header epoch older than this: the terminal EA is not writing, stop sampling
MOVING_S = 90           # sample only while the price changed within this many seconds (no flat weekend bars)
SLEEP_S = 2.0
WRITE_EVERY_S = 5.0
STOP = False


def utc_now():
    return time.time()


def read_lines(path, limit=300000):
    with open(path, "rb") as fh:
        raw = fh.read(limit)
    return raw.decode("utf-8", "ignore").replace("\0", "").replace("\r", "").split("\n")


def parse_state(path):
    """Return dict(server, symbol, written, bid, ask) or None. Everything else in the file is ignored."""
    try:
        lines = read_lines(path)
    except OSError:
        return None
    if not lines or lines[0].strip() != "ABXVP_STATE_V1" or len(lines) < 3:
        return None
    out = {"server": None, "symbol": None, "bid": None, "ask": None, "written": None}
    try:
        out["written"] = int(lines[2].strip())
    except ValueError:
        return None
    for ln in lines[5:]:
        c = ln.split("\t")
        k = c[0]
        if k == "SERVER" and len(c) > 1:
            out["server"] = c[1].strip()
        elif k == "GOLD_SYMBOL" and len(c) > 1:
            out["symbol"] = c[1].strip()
        elif k == "SPEC" and len(c) > 4 and c[1].startswith("XAUUSD"):
            try:
                out["bid"], out["ask"] = float(c[3]), float(c[4])
            except ValueError:
                pass
    if not out["server"] or out["bid"] is None or out["ask"] is None or out["bid"] <= 0 or out["ask"] < out["bid"]:
        return None if not out["server"] else dict(out, bid=None, ask=None)
    return out


class IC:
    """IC Markets XAUUSD quote (for the offset) and bars (for seeding), read from the IC feed EA files."""
    def __init__(self):
        self.qpath = None
        self.offset_s = 7200
        self.bars = {}
        self.bars_mtime = 0
        self.bars_path = None

    def _newest(self, name):
        c = sorted(glob.glob(FILES + name), key=lambda p: os.path.getmtime(p), reverse=True)
        return c[0] if c else None

    def quote(self, now):
        p = self._newest("ABUTRON_IC_QUOTES_V1.txt")
        if not p:
            return None
        try:
            lines = read_lines(p)
        except OSError:
            return None
        if len(lines) < 8 or not lines[0].startswith("ABUTRON_IC_"):
            return None
        try:
            written = int(lines[6].strip())
        except ValueError:
            return None
        best = None
        rows = []
        for ln in lines[7:]:
            c = ln.split("\t")
            if len(c) >= 5:
                try:
                    rows.append((c[1], int(c[2]), float(c[3]), float(c[4])))
                except ValueError:
                    pass
        if rows:
            hours = round((max(r[1] for r in rows) - written) / 3600)
            if -12 <= hours <= 14:
                self.offset_s = hours * 3600
        for sym, ts, bid, ask in rows:
            if sym == "XAUUSD":
                best = (ts - self.offset_s, bid, ask)
        if best is None or now - best[0] > 30 or now - written > 30:
            return None
        return best

    def load_bars(self):
        p = self._newest("ABUTRON_IC_BARS_V1.txt")
        if not p:
            return
        m = os.path.getmtime(p)
        if p == self.bars_path and m == self.bars_mtime:
            return
        try:
            lines = read_lines(p, <num>)
        except OSError:
            return
        if len(lines) < 8 or not lines[0].startswith("ABUTRON_IC_"):
            return
        got = {}
        for ln in lines[7:]:
            c = ln.split("\t")
            if len(c) >= 8 and c[1] == "XAUUSD" and c[2] in TF:
                try:
                    got.setdefault(c[2], {})[int(c[3]) - self.offset_s] = (float(c[4]), float(c[5]), float(c[6]), float(c[7]))
                except ValueError:
                    pass
        if got:
            self.bars, self.bars_path, self.bars_mtime = got, p, m


def atomic_write(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def align(ts, tf, ic_off):
    sec = TF[tf]
    if tf == "H4":
        return ((ts + ic_off) // sec) * sec - ic_off
    return (ts // sec) * sec


class Feed:
    def __init__(self, key, cfg):
        self.key, self.cfg = key, cfg
        self.dir = os.path.join(ROOT, key)
        self.norm_dir = os.path.join(NORM, key)
        self.path = None
        self.sym = "XAUUSD"
        self.last = None          # (bid, ask)
        self.last_change = 0
        self.last_written = 0
        self.cur = None           # forming M1: dict
        self.rows = {}            # minute -> (o,h,l,c,n,first_delay,off or None)
        self.last_off = None
        self.recent_offs = collections.deque(maxlen=300)   # last ~10 min of raw bid offsets vs IC
        self.norm_tail = 0
        self.state_ok = False
        self._load()

    def csv_path(self):
        return os.path.join(self.dir, "XAUUSD-M1.csv")

    def _load(self):
        os.makedirs(self.dir, exist_ok=True)
        cutoff = utc_now() - LOAD_DAYS * 86400
        try:
            with open(self.csv_path(), newline="") as fh:
                for r in csv.reader(fh):
                    try:
                        ts = int(r[0])
                        if ts >= cutoff:
                            self.rows[ts] = (float(r[1]), float(r[2]), float(r[3]), float(r[4]), int(r[5]), int(r[6]), float(r[7]) if r[7] != "" else None)
                    except (ValueError, IndexError):
                        pass
        except OSError:
            pass
        try:
            with open(os.path.join(self.norm_dir, "XAUUSD-M5.csv")) as fh:
                for ln in fh:
                    try:
                        self.norm_tail = max(self.norm_tail, int(ln.split(",", 1)[0]))
                    except ValueError:
                        pass
        except OSError:
            pass

    def find_state(self):
        for p in glob.glob(FILES + "ABXVP_STATE_V1.txt"):
            st = parse_state(p)
            if st and st["server"] and st["server"].startswith(self.cfg["server"]):
                self.path = p
                return st
        self.path = None
        return None

    def sample(self, now, ic_q):
        st = parse_state(self.path) if self.path else None
        if st is None or not (st["server"] or "").startswith(self.cfg["server"]):
            st = self.find_state()
        self.state_ok = bool(st and st["bid"] is not None and now - st["written"] <= STALE_STATE_S)
        if not self.state_ok:
            return
        if st["symbol"]:
            self.sym = st["symbol"]
        self.last_written = st["written"]
        px = (st["bid"], st["ask"])
        if px != self.last:
            self.last, self.last_change = px, st["written"]
        if now - self.last_change > MOVING_S:
            return                      # market closed / frozen price: no bar activity
        minute = (st["written"] // 60) * 60
        if self.cur and self.cur["ts"] != minute:
            self._finalize()
        off = None
        if ic_q is not None:
            off = st["bid"] - ic_q[1]
            self.last_off = (st["written"], off)
            self.recent_offs.append(off)
        if self.cur is None:
            self.cur = {"ts": minute, "o": st["bid"], "h": st["bid"], "l": st["bid"], "c": st["bid"], "n": 0,
                        "fd": max(0, int(st["written"] - minute)), "offs": []}
        c = self.cur
        c["h"], c["l"], c["c"] = max(c["h"], st["bid"]), min(c["l"], st["bid"]), st["bid"]
        c["n"] += 1
        if off is not None:
            c["offs"].append(off)

    def _finalize(self):
        c, self.cur = self.cur, None
        if not c:
            return
        off = round(statistics.median(c["offs"]), 4) if c["offs"] else None
        row = (c["o"], c["h"], c["l"], c["c"], c["n"], c["fd"], off)
        self.rows[c["ts"]] = row
        with open(self.csv_path(), "a") as fh:
            fh.write("%d,%s,%s,%s,%s,%d,%d,%s\n" % (c["ts"], c["o"], c["h"], c["l"], c["c"], c["n"], c["fd"], "" if off is None else off))

    def aggregate(self, tf, now, ic_off):
        sec = TF[tf]
        groups = {}
        for ts in sorted(self.rows):
            groups.setdefault(align(ts, tf, ic_off), []).append(ts)
        out = {}
        for op, tss in groups.items():
            if op + sec > now - 2:
                continue                                  # forming bar is not exported
            if tss[0] - op > max(60, int(0.05 * sec)):
                continue                                  # sampler joined mid-bar: not trustworthy, seed fills it
            r = [self.rows[t] for t in tss]
            out[op] = (r[0][0], max(x[1] for x in r), min(x[2] for x in r), r[-1][3])
        return out

    def seed_offset(self, now):
        vals = [r[6] for t, r in self.rows.items() if now - t <= 3600 and r[6] is not None]
        if len(vals) >= 5:
            return statistics.median(vals), len(vals)
        if len(self.recent_offs) >= 10 and self.last_off and now - self.last_off[0] <= 600:
            return statistics.median(self.recent_offs), len(self.recent_offs)
        return None, 0

    def write_files(self, now, ic):
        ic_off = ic.offset_s
        so, sn = self.seed_offset(now)
        bars_lines, nat_counts, seed_counts = [], {}, {}
        for tf in TF:
            nat = self.aggregate(tf, now, ic_off)
            seeded = {}
            if so is not None:
                for op, (o, h, l, c) in (ic.bars.get(tf) or {}).items():
                    if op not in nat and op + TF[tf] <= now - 2:
                        seeded[op] = (o + so, h + so, l + so, c + so)
            allk = sorted(set(nat) | set(seeded))[-KEEP_BARS:]
            nat_counts[tf] = sum(1 for k in allk if k in nat)
            seed_counts[tf] = sum(1 for k in allk if k not in nat)
            for k in allk:
                v = nat.get(k) or seeded[k]
                bars_lines.append("XAUUSD\t%s\t%s\t%d\t%.5f\t%.5f\t%.5f\t%.5f%s" % (self.sym, tf, k, v[0], v[1], v[2], v[3], "" if k in nat else "\tS"))
        pre = self.cfg["prefix"]
        head = lambda name: "%s%s\n%s\n-\n-\n-\nLIVE\n%d\n" % (pre, name, int(now), int(now))
        if self.last:
            q = "XAUUSD\t%s\t%d\t%.5f\t%.5f\nEND\t1\n" % (self.sym, int(self.last_change), self.last[0], self.last[1])
        else:
            q = "END\t0\n"
        atomic_write(os.path.join(self.dir, pre + "QUOTES_V1.txt"), head("QUOTES_V1") + q)
        atomic_write(os.path.join(self.dir, pre + "BARS_V1.txt"), head("BARS_V1") + "\n".join(bars_lines) + ("\n" if bars_lines else "") + "END\t%d\n" % len(bars_lines))
        norm = {"reference": "ic_markets", "price_basis": "broker native (bars and quotes)",
                "offset_bid_vs_ic_median_1h": None if so is None else round(so, 4), "offset_samples_1h": sn,
                "offset_bid_vs_ic_latest": None if not self.last_off else round(self.last_off[1], 4),
                "seeded_bars": seed_counts, "native_bars": nat_counts, "m1_rows": len(self.rows),
                "sampling": "2s samples of the terminal's published gold bid/ask; bars are sampled (not tick exact)",
                "state_ok": self.state_ok, "asof": int(now)}
        atomic_write(os.path.join(self.dir, "norm.json"), json.dumps(norm))
        self.write_norm_m5(ic_off)

    def write_norm_m5(self, ic_off):
        """Append closed native M5 bars shifted onto the IC price scale (broker - measured offset)."""
        offs = {}
        for ts, r in self.rows.items():
            if r[6] is not None:
                offs.setdefault((ts // 300) * 300, []).append(r[6])
        nat = self.aggregate("M5", utc_now(), ic_off)
        add = []
        for op in sorted(nat):
            if op <= self.norm_tail or op not in offs:
                continue
            o = statistics.median(offs[op])
            v = nat[op]
            add.append("%d,%.5f,%.5f,%.5f,%.5f\n" % (op, v[0] - o, v[1] - o, v[2] - o, v[3] - o))
            self.norm_tail = op
        if add:
            os.makedirs(self.norm_dir, exist_ok=True)
            with open(os.path.join(self.norm_dir, "XAUUSD-M5.csv"), "a") as fh:
                fh.writelines(add)


def main():
    import signal
    def stop(*_):
        global STOP
        STOP = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    once = "--once" in sys.argv
    ic = IC()
    feeds = [Feed(k, v) for k, v in FEEDS.items()]
    last_write = 0.0
    last_bars_load = 0.0
    while not STOP:
        now = utc_now()
        try:
            ic_q = ic.quote(now)
            if now - last_bars_load > 60 or not ic.bars:
                ic.load_bars(); last_bars_load = now
            for f in feeds:
                try:
                    f.sample(now, ic_q)
                except Exception as exc:  # one feed failing never stops the other
                    print("sample error", f.key, type(exc).__name__, flush=True)
            if now - last_write >= WRITE_EVERY_S:
                for f in feeds:
                    try:
                        f.write_files(now, ic)
                    except Exception as exc:
                        print("write error", f.key, type(exc).__name__, flush=True)
                last_write = now
        except Exception as exc:
            print("loop error", type(exc).__name__, flush=True)
        if once:
            break
        time.sleep(SLEEP_S)
    for f in feeds:
        try:
            f._finalize()
        except Exception:
            pass


if __name__ == "__main__":
    main()
