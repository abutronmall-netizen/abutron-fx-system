"""ABUTRON learner HARD limits (phase 1). The learner cannot change these: every write goes through validate_layer().
Changing this file is a human (CEO/David) action, never a learner action."""
import datetime as dt, re
from zoneinfo import ZoneInfo

SAST = ZoneInfo("Africa/Johannesburg")
LIVE_SUFFIXES = ("5274", "9392", "0322", "6310", "5176")          # never touched, never read for writing
RISK_MIN, RISK_MAX = 0.25, 3.0                                     # % per trade
DAILY_CAP_PCT = 4.0                                                # fixed, learner never writes it
MAX_TRADES_DAY_RANGE = (1, 18)
PAUSE_MUST_COVER = ("22:00", "07:00")                              # learner may only widen the overnight pause
STOP_MODES = ("recent_swing", "swing20", "fixed20")
# Keys the learner layer may contain. Anything else = refused (news filter, daily cap, max open, concurrency,
# EA allow lists, demo locks, CIDs, paths, PYTHONPATH ... are NOT here on purpose).
WHITELIST = {
    "ABUTRON_MACROSS_RISK_PCT", "ABUTRON_FP_PER_TRADE_PCT", "ABUTRON_MACROSS_EA_CAP_PCT",
    "ABUTRON_MACROSS_H1_AGREE_SYMBOLS", "ABUTRON_EQ_MAX_TRADES_DAY", "ABUTRON_ENTRY_PAUSE_SAST",
    "ABUTRON_MACROSS_SYMBOLS", "ABUTRON_MACROSS_SHADOW_SYMBOLS", "ABUTRON_MACROSS_STOP_MODE",
}
FORBIDDEN = {"ABUTRON_NEWS_FILTER", "ABUTRON_EQ_DAILY_LOSS_CAP_PCT", "ABUTRON_MACROSS_MAX_OPEN",
             "ABUTRON_EQ_MAX_CONCURRENT", "ABUTRON_EQ_CORE_MAX_CONCURRENT", "ABUTRON_EQ_FX_MAX_CONCURRENT"}


class LimitViolation(Exception):
    pass


def blocked_window(now_utc=None):
    """HH:55-HH:05, 22:50-23:05 SAST, H4+30 (02/06/10/14/18/22:00-22:30 SAST). Returns reason or None."""
    n = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(SAST)
    h, m = n.hour, n.minute
    if m >= 55 or m < 5:
        return "HH55_HH05"
    if (h == 22 and m >= 50) or (h == 23 and m < 5):
        return "2250_2305"
    if h in (2, 6, 10, 14, 18, 22) and m <= 30:
        return "H4_PLUS_30"
    return None


def _mins(s):
    hh, mm = s.split(":"); return int(hh) * 60 + int(mm)


def pause_covers_overnight(spec):
    """True if [start,end) (wrapping) contains every minute of 22:00-07:00."""
    m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$", spec or "")
    if not m:
        return False
    s, e = _mins(spec[:5]), _mins(spec[6:])
    def paused(x):
        return (s <= x < e) if s < e else (x >= s or x < e)
    a, b = _mins(PAUSE_MUST_COVER[0]), _mins(PAUSE_MUST_COVER[1])
    x = a
    while True:
        if not paused(x):
            return False
        x = (x + 1) % 1440
        if x == b:
            return True


def validate_layer(acct, layer, baseline, ea_cap_loaded, kind):
    """Raise LimitViolation unless the learner layer respects every hard limit."""
    if acct in LIVE_SUFFIXES or any(s in acct for s in LIVE_SUFFIXES):
        raise LimitViolation("LIVE_ACCOUNT_REFUSED")
    for k, v in layer.items():
        if k in FORBIDDEN or k not in WHITELIST:
            raise LimitViolation("KEY_NOT_ALLOWED:" + k)
        if any(c in str(v) for c in "\n\r\"'$`;=\\ "):
            raise LimitViolation("BAD_VALUE:" + k)
    if "ABUTRON_MACROSS_RISK_PCT" in layer:
        r = float(layer["ABUTRON_MACROSS_RISK_PCT"])
        if not (RISK_MIN <= r <= RISK_MAX):
            raise LimitViolation("RISK_OUT_OF_RANGE:%s" % r)
        if r > ea_cap_loaded + 1e-9:
            raise LimitViolation("RISK_ABOVE_LOADED_EA_CAP:%s>%s" % (r, ea_cap_loaded))
    for k in ("ABUTRON_FP_PER_TRADE_PCT", "ABUTRON_MACROSS_EA_CAP_PCT"):
        if k in layer:
            v = float(layer[k])
            if not (RISK_MIN <= v <= RISK_MAX) or v > ea_cap_loaded + 1e-9:
                raise LimitViolation("CAP_OUT_OF_RANGE:%s=%s (loaded EA cap %s)" % (k, v, ea_cap_loaded))
    if "ABUTRON_EQ_MAX_TRADES_DAY" in layer:
        n = int(layer["ABUTRON_EQ_MAX_TRADES_DAY"])
        lo, hi = MAX_TRADES_DAY_RANGE
        if not (lo <= n <= hi):
            raise LimitViolation("MAX_TRADES_DAY_OUT_OF_RANGE:%s" % n)
    if "ABUTRON_ENTRY_PAUSE_SAST" in layer and not pause_covers_overnight(layer["ABUTRON_ENTRY_PAUSE_SAST"]):
        raise LimitViolation("PAUSE_MUST_COVER_22_07")
    if "ABUTRON_MACROSS_STOP_MODE" in layer and layer["ABUTRON_MACROSS_STOP_MODE"] not in STOP_MODES:
        raise LimitViolation("STOP_MODE_INVALID")
    base_syms = set(filter(None, baseline.get("ABUTRON_MACROSS_SYMBOLS", "").split(",")))
    base_sh = set(filter(None, baseline.get("ABUTRON_MACROSS_SHADOW_SYMBOLS", "").split(",")))
    universe = base_syms | base_sh
    if "ABUTRON_MACROSS_SYMBOLS" in layer:
        s = set(filter(None, layer["ABUTRON_MACROSS_SYMBOLS"].split(",")))
        if not s or not s <= base_syms:     # only disable (subset of the human-set live symbols), never add
            raise LimitViolation("SYMBOLS_NOT_SUBSET_OF_BASELINE")
    if "ABUTRON_MACROSS_SHADOW_SYMBOLS" in layer:
        s = set(filter(None, layer["ABUTRON_MACROSS_SHADOW_SYMBOLS"].split(",")))
        if not s <= universe:
            raise LimitViolation("SHADOW_SYMBOLS_OUTSIDE_BASELINE")
    if "ABUTRON_MACROSS_H1_AGREE_SYMBOLS" in layer:
        s = set(filter(None, layer["ABUTRON_MACROSS_H1_AGREE_SYMBOLS"].split(",")))
        if not s <= universe:
            raise LimitViolation("H1_AGREE_OUTSIDE_BASELINE")
        if not set(filter(None, baseline.get("ABUTRON_MACROSS_H1_AGREE_SYMBOLS", "").split(","))) <= s:
            raise LimitViolation("H1_AGREE_MAY_NOT_DROP_HUMAN_SET_SYMBOLS")
    return True
