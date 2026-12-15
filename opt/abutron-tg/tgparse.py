"""Signal + follow-up parser for the FXTV VIP / FXTradingVision Telegram channels (pure python, no deps)."""
import re
SYMMAP = {"XAUUSD": "XAUUSD", "GOLD": "XAUUSD", "XAU": "XAUUSD", "BTCUSD": "BTCUSD", "BTC": "BTCUSD", "BITCOIN": "BTCUSD",
          "EURUSD": "EURUSD", "GBPUSD": "GBPUSD", "AUDUSD": "AUDUSD", "NZDUSD": "NZDUSD",
          "US30": "US30", "DJ30": "US30", "DOW": "US30", "NAS100": "USTEC", "NASDAQ": "USTEC", "USTEC": "USTEC", "US100": "USTEC",
          "US500": "US500", "SPX500": "US500", "SP500": "US500", "GER40": "DE40", "DE40": "DE40", "DAX": "DE40", "GER30": "DE40",
          "USOIL": "XTIUSD", "WTI": "XTIUSD", "XTIUSD": "XTIUSD"}
OTHER_FX = re.compile(r"\b(USDJPY|GBPJPY|EURJPY|USDCAD|USDCHF|EURGBP|AUDJPY|CADJPY|CHFJPY|EURAUD|GBPAUD|EURCAD|GBPCAD|NZDJPY|ETHUSD|SOLUSD|XAGUSD)\b")
NUM = r"(\d+(?:[.,]\d+)?)"
def _f(x): return float(x.replace(",", "."))
SIG = re.compile(r"\b(XAUUSD|GOLD|XAU|BTCUSD|BTC|BITCOIN|EURUSD|GBPUSD|AUDUSD|NZDUSD|US30|DJ30|NAS100|NASDAQ|USTEC|US100|US500|SPX500|SP500|GER40|DE40|DAX|GER30|USOIL|WTI|XTIUSD|"
                 r"USDJPY|GBPJPY|EURJPY|USDCAD|USDCHF|EURGBP|AUDJPY|CADJPY|CHFJPY|EURAUD|GBPAUD|EURCAD|GBPCAD|NZDJPY|ETHUSD|SOLUSD|XAGUSD)\s*[:\-]?\s*(BUY|SELL|SEL|SLEL|SELLL|SEEL|BUUY|BYU)\b"
                 r"(?:\s+(?:LIMIT|STOP|NOW))?\s*(?:@|AT)?\s*" + NUM + r"(?:\s*[-/]\s*" + NUM + r")?", re.I)
SIG2 = re.compile(r"\b(BUY|SELL)\s+(XAUUSD|GOLD|BTCUSD|BTC|EURUSD|GBPUSD|AUDUSD|NZDUSD|US30|NAS100|US500|GER40|USOIL)(?:\s+(?:LIMIT|STOP|NOW))?\s*(?:@|AT)?\s*" + NUM + r"(?:\s*[-/]\s*" + NUM + r")?", re.I)
TP = re.compile(r"\bTP\s*\.?\s*(?:(\d)\s*[:@\-]\s*|(\d)\s+)?" + NUM + r"(?!\d)", re.I)
SL = re.compile(r"\bS\s*/?\s*L\b\s*[:@\-]?\s*@?\s*" + NUM, re.I)

def parse_signal(text):
    """-> dict(symbol, side, entry, entry_hi, tps[], sl, now, raw_symbol) or None; 'invalid' key lists dropped TPs."""
    if not text: return None
    t = text.replace("\u00a0", " ")
    m = SIG.search(t) or None
    if m: rs, side, e1, e2 = m.group(1), m.group(2), m.group(3), m.group(4)
    else:
        m = SIG2.search(t)
        if not m: return None
        side, rs, e1, e2 = m.group(1), m.group(2), m.group(3), m.group(4)
    side = side.upper(); rs = rs.upper()
    side = "BUY" if side.startswith("B") else "SELL"
    sym = SYMMAP.get(rs, rs)
    entry = _f(e1); hi = _f(e2) if e2 else None
    rest = t[m.end():]
    tps = []
    for k1, k2, v in TP.findall(rest):
        tps.append(_f(v))
    ms = SL.search(rest)
    if not ms or not tps: return None
    sl = _f(ms.group(1))
    if hi is not None:   # zone: use the edge nearest the SL side? -> use midpoint
        if abs(hi - entry) > 0.02 * entry: hi = None   # "3783-85" style shorthand not handled -> ignore second number
    e = entry if hi is None else (entry + hi) / 2
    sgn = 1 if side == "BUY" else -1
    if sgn * (e - sl) <= 0: return dict(symbol=sym, side=side, entry=e, tps=tps, sl=sl, error="SL_WRONG_SIDE")
    sld = abs(e - sl)
    good = [x for x in tps if 0 < sgn * (x - e) <= 2.5 * sld]; bad = [x for x in tps if x not in good]   # wrong side or > 2.5x SL distance = typo
    now = bool(re.search(r"\b(NOW|MARKET|CMP)\b", t, re.I))
    return dict(symbol=sym, raw_symbol=rs, side=side, entry=round(e, 5), entry_lo=entry, entry_hi=hi, tps=good, tps_posted=tps,
                invalid_tps=bad, sl=sl, now=now, supported=sym in SYMMAP.values())

def parse_followup(text):
    """-> dict(kind=..., ...) or None. kinds: BE, SL_TO(price), CLOSE_ALL, CLOSE_TP(n), CANCEL, TP_HIT(ns), SL_HIT, OPEN_MORE(side)."""
    if not text: return None
    t = text.lower().replace("\u00a0", " ")
    out = []
    m = re.search(r"(move|keep|put|set)\s+(all\s+)?(your\s+)?(gold\s+)?(sl|stop\s*loss(es)?|stoploss(es)?|stops?)\s+(back\s+)?(to|at|@)\s*" + NUM, t)
    if m: out.append(dict(kind="SL_TO", price=_f(m.group(10))))
    elif re.search(r"(sl|stop\s*loss|stoploss)\s*(back\s+)?(to\s+)?(entry|break\s*even|breakeven|be\b)", t) or "risk free" in t:
        out.append(dict(kind="BE"))
    m = re.search(r"close\s+tp\s*(\d)", t) or re.search(r"tp\s*(\d)\s+close", t)
    if m: out.append(dict(kind="CLOSE_TP", n=int(m.group(1))))
    elif re.search(r"\bclose\b.*\b(here|now|all|at entry|around entry|everything|trades?|positions?|gold)\b", t) or re.fullmatch(r"\s*close\s*[.!]*\s*", t) \
            or re.search(r"\bclose (here|now)\b|\bexit (now|here|all)\b", t):
        out.append(dict(kind="CLOSE_ALL"))
    if re.search(r"\b(cancel|delete|remove)\b.*\b(order|limit|trade|signal|pending|it)\b", t): out.append(dict(kind="CANCEL"))
    m = re.findall(r"tp\s*(\d)", t)
    if re.search(r"\bhit\b", t) and m and not any(o["kind"] == "CLOSE_TP" for o in out): out.append(dict(kind="TP_HIT", n=sorted({int(x) for x in m})))
    if re.search(r"\b(sl|stop\s*loss|stoploss)\s+(is\s+)?hit\b", t): out.append(dict(kind="SL_HIT"))
    m = re.search(r"open\s+(new|extra|more|one more|again new|again)?\s*gold\s+(buy|sell)s?", t)
    if m: out.append(dict(kind="OPEN_MORE", side=m.group(2).upper()))
    return out or None


# ====================================================================== PRICE ACTION TRADER ("pat") source (David 8 Dec 2026 16:19 SAST)
import unicodedata as _ud
def pat_norm(text):
    """NFKC folds superscript numerals (TP:¹ -> TP:1) and math-bold letters (#𝗫𝗔𝗨𝗨𝗦𝗗 -> #XAUUSD); NBSP -> space."""
    return _ud.normalize("NFKC", text or "").replace("\u00a0", " ")
PAT_HEAD = re.compile(r"(?:^|[^A-Z0-9])(XAUUSD|GOLD)\W{0,4}(BUY|SELL)\b\W{0,3}(?:LIMIT|STOP)?\W{0,3}", re.I)
PAT_ZONE = re.compile(r"(\d{3,5})\s*(?:[/\-]|\.{1,6})\s*(\d{3,5})(?!\d)")     # 4326/4328, 4190-4192, 4130.4133, 3776...3779
PAT_ONE = re.compile(r"(\d{3,5}(?:\.\d{1,2})?)(?!\d)")
PAT_TP = re.compile(r"\bTP\s*:?\s*(?:(\d{1,2})\s*[:.\-]?\s+)?(\d{3,5}(?:\.\d{1,2})?)(?!\d)", re.I)
PAT_SL = re.compile(r"\bSL\s*[:\-]?\s*(\d{3,5}(?:\.\d{1,2})?)(?!\d)", re.I)

def parse_pat_signal(text):
    """PRICE ACTION TRADER signal -> dict(symbol, side, entry (zone mid or single), entry_lo, entry_hi, tps[], sl, zone, source_fmt) | None | dict(error=...).
    Handles: GOLD SELL 4326/4328 | XAUUSD SELL 3777.3780 (zone, NOT a decimal) | XAUUSD SELL 4190-4192 | single price; 'TP:¹ x' / 'TP: x' / 'TP x' / 'TP1 x.🔥'; 'SL: x' / 'SL x'.
    'XAUUSD SELL NOW 3777' (heads-up with no SL/TP) is NOT a signal (returns None)."""
    t = pat_norm(text)
    if not t.strip(): return None
    m = PAT_HEAD.search(t)
    if not m: return None
    side = "BUY" if m.group(2).upper() == "BUY" else "SELL"
    rest = t[m.end():]
    ms = PAT_SL.search(rest)
    tps_raw = [float(v) for _, v in PAT_TP.findall(rest)]
    if not ms or not tps_raw: return None
    head = rest[:rest.upper().find("TP")] if "TP" in rest.upper() else rest
    zm = PAT_ZONE.match(head.strip()) or PAT_ZONE.search(head)
    if zm:
        a, b = float(zm.group(1)), float(zm.group(2)); lo, hi = min(a, b), max(a, b); zone = True
        if hi - lo > 15: return dict(symbol="XAUUSD", side=side, error="ZONE_TOO_WIDE", entry_lo=lo, entry_hi=hi)
    else:
        om = PAT_ONE.search(head)
        if not om: return None
        lo = hi = float(om.group(1)); zone = False
    e = (lo + hi) / 2; sl = float(ms.group(1)); sgn = 1 if side == "BUY" else -1
    if sgn * (e - sl) <= 0: return dict(symbol="XAUUSD", side=side, entry=e, entry_lo=lo, entry_hi=hi, tps=tps_raw, sl=sl, error="SL_WRONG_SIDE")
    sld = abs(e - sl)
    good = []; prev = None
    for x in tps_raw:                       # right side of entry, strictly progressing, not absurdly far (typo guard: > 4x SL distance)
        if 0 < sgn * (x - e) <= 4 * sld and (prev is None or sgn * (x - prev) > 0): good.append(x); prev = x
    return dict(symbol="XAUUSD", raw_symbol=m.group(1).upper(), side=side, entry=round(e, 5), entry_lo=lo, entry_hi=hi, zone=zone, tps=good, tps_posted=tps_raw,
                invalid_tps=[x for x in tps_raw if x not in good], sl=sl, now=False, supported=True)

def parse_pat_followup(text):
    """Status posts of the PAT channel: TP_HIT(n), SL_HIT, ALL_TARGETS, CLOSE_ALL ('BUY FULL CLOSE'), HEADS_UP (XAUUSD SELL NOW 3777). It never posts SL-move instructions.
    Only CLOSE_ALL acts; everything else is logged."""
    t = pat_norm(text); u = t.upper()
    out = []
    m = re.search(r"\bTP\s*(\d{1,2})\s*H[I1L]T\b", u) or re.search(r"\bTP\s*(\d{1,2})\s*(?:HIT|TOUCH)", u)
    if m: out.append(dict(kind="TP_HIT", n=[int(m.group(1))]))
    elif re.search(r"^\s*\d{1,2}\.?\s*TOUCH", u): out.append(dict(kind="TP_HIT", n=[int(re.match(r"\s*(\d{1,2})", u).group(1))]))
    if re.search(r"ALL\s+TARGETS?\b.*(HIT|DONE|COMPLETE)|ALL\s+TARGETS?\s+(COMPLETE|COMPLETED|SUCCESSFULLY)|ALL TARGET\b", u): out.append(dict(kind="ALL_TARGETS"))
    if re.search(r"\bSL\s*HIT\b|HIT\s+SL\b|HIT\s+STOP", u): out.append(dict(kind="SL_HIT"))
    if re.search(r"\b(FULL\s+CLOSE|CLOSE\s+(ALL|NOW|HERE|FULL))\b", u): out.append(dict(kind="CLOSE_ALL"))
    m = re.match(r"^\W*(?:XAUUSD|GOLD)?\s*(?:AGAIN\s+)?(BUY|SELL)\s+NOW\s*(\d{3,5}(?:\.\d+)?)?\s*$", u)
    if m: out.append(dict(kind="HEADS_UP", side=m.group(1), price=float(m.group(2)) if m.group(2) else None))
    return out or None


# ====================================================================== "double lot" (David 8 Dec 2026 16:52 SAST: "double the lot on the next signal when the 3.0 group says double lot")
_DBL = r"(?:z\s*)?dou?b+l?e?\s*(?:the\s+)?(?:lot\s*(?:t*|s[io]?z?e?|sixe)?|size)"   # double lot / zdouble lot / double lotsize / double the lotsize / DOUBLE LOTTT
_DBL_INSTR_LINE = re.compile(r"^\W*(?:(?:and|ok|yes|next\s+trade(?:\s+open)?|use|please|go\s+for)\W+)*" + _DBL + r"\W*(?:ok|aswell|please|be\s+ready)?\W*$", re.I)
_DBL_OPEN_LINE = re.compile(r"\b(?:open|enter)\s+(?:new\s+|extra\s+|more\s+|one\s+more\s+)?(?:gold\s+)?(?:buy|sell)s?\b", re.I)
_DBL_HAS = re.compile(r"\b" + _DBL + r"\b", re.I)
_DBL_NEG = re.compile(r"\b(?:if|was|were|used|hit|pips?|profit|when\s+i\s+say|right\?|lol|recover|losses|these)\b|\?", re.I)

def parse_double_lot(text):
    """-> 'ARM' (instruction to use double lot on the next NEW TRADE IDEA), 'SELF' (a NEW TRADE IDEA post that itself says DOUBLE LOTSIZE), or None.
    Conservative: retrospective / commentary posts ("as we used double lotsize", "with double lot", "when I say so", questions, conditionals "IF ...") are None."""
    if not text: return None
    t = pat_norm(text)
    if not _DBL_HAS.search(t): return None
    if parse_signal(t): return "SELF" if not _DBL_NEG.search(t) else None
    lines = [x.strip() for x in t.split("\n") if x.strip()]
    if any(re.match(r"^\W*(if|when|unless)\b", ln, re.I) for ln in lines): return None   # conditional ("IF IT HITS SL OPEN GOLD BUYS DOUBLE LOT")
    for ln in lines:
        if _DBL_INSTR_LINE.match(ln): return "ARM"
    if _DBL_OPEN_LINE.search(t) and not _DBL_NEG.search(t): return "ARM"
    if re.search(r"next\s+trade\b.*\b(?:use\s+)?" + _DBL, t, re.I) and "?" not in t: return "ARM"
    return None

# ---- David 9 Dec 2026: @eddigoldtrader ("FOREX MIND MASTER") signal parser = the backtest parser (new_channels/ncparse.py), ported verbatim so live parsing matches the backtest
# (all 4+ TPs incl. far ones, zone entries as lo/hi, 'MORE BUY/SELL' layer ignored, bad SL rejected when SL distance not in 1..60, gold only). Output converted to the copier's signal dict.
import unicodedata
EDDI_OTHER = re.compile(r'\b(us30|us100|nas|nasdaq|btc|bitcoin|eth|eur|gbp|jpy|usoil|oil|wti|silver|xag|cad|aud|nzd|chf|dj30|spx|ger|dax)', re.I)
EDDI_NUM = r'(\d{4}(?:[.,]\d+)?)'
def eddi_norm(t):
    t = unicodedata.normalize('NFKC', t or '')
    t = re.sub(r'[^\x00-\x7f]', ' ', t)
    return re.sub(r'[ \t]+', ' ', t).lower()
def parse_eddi_signal(text):
    """-> copier signal dict | dict(error=...) | None. Mirrors ncparse.parse_signal."""
    t = eddi_norm(text)
    if not re.search(r'gold|xau', t): return None
    if EDDI_OTHER.search(t.replace('xauusd', '').replace('xau/usd', '')): return None
    ms = re.search(r'\b(buy|sell)', t)
    if not ms: return None
    side = ms.group(1).upper()
    msl = re.search(r'(?:\bsl\b|\bs/l\b|stop\s*loss|stoploss|\bstop\b)[^0-9\n]{0,25}' + EDDI_NUM, t)
    if not msl: return None
    sl = _f(msl.group(1))
    tps = [_f(x) for x in re.findall(r'(?:\bt/p|\btp\s*(?:[1-9](?!\d))?|take\s*profit|\btarget(?:s)?(?:\s*[1-9](?!\d))?)[^0-9\n]{0,15}' + EDDI_NUM, t)]
    tps += [_f(x) for x in re.findall(r'\b[1-9]\s*target\s*' + EDDI_NUM, t)]
    pips = re.search(r'\btp[^0-9\n]{0,6}(\d{2,3})\s*(?:/\s*(\d{2,3}))?\s*(?:/\s*(\d{2,3}))?\s*pips', t)
    open_tp = bool(re.search(r'tp\s*:?\s*open', t))
    kw = re.search(r'\btp|\bsl\b|stop|take\s*profit|target', t[ms.end():])
    seg = t[ms.end(): ms.end() + kw.start()] if kw else t[ms.end():]
    me = re.search(r'entry[^0-9\n]{0,10}' + EDDI_NUM + r'(?:\s*(?:-|/|to|=)\s*(\d{2,4}(?:[.,]\d+)?))?', t)
    nums = re.findall(r'(\d{4}(?:[.,]\d+)?)(?:\s*(?:-|/|to|=|and)\s*(\d{2,4}(?:[.,]\d+)?))?', seg)
    if nums: a, b = nums[0]
    elif me: a, b = me.group(1), me.group(2)
    else: return None
    lo = _f(a); hi = lo
    if b:
        bb = _f(b)
        if bb < 100: bb = float(str(int(lo))[:-len(str(int(bb)))] + str(int(bb)))
        if abs(bb - lo) <= 25: lo, hi = min(lo, bb), max(lo, bb)
    e = (lo + hi) / 2; sd = 1 if side == 'BUY' else -1
    if pips and not tps:
        ref = hi if sd == 1 else lo
        tps = [ref + sd * int(x) / 10 for x in pips.groups() if x]
    if sd * (e - sl) <= 0 or not (1.0 <= abs(e - sl) <= 60): return dict(symbol="XAUUSD", side=side, error='bad_sl')
    tps = sorted({round(x, 2) for x in tps if 0.5 <= sd * (x - e) <= 80}, key=lambda x: sd * (x - e))
    if not tps: return dict(symbol="XAUUSD", side=side, error='open_tp' if open_tp else 'no_tp')
    zone = hi > lo
    return dict(symbol="XAUUSD", raw_symbol="XAUUSD", side=side, entry=round(e, 5), entry_lo=lo, entry_hi=(hi if zone else None), zone=zone, tps=tps[:8], tps_posted=tps[:8],
                invalid_tps=[], sl=sl, now=bool(re.search(r'\bnow\b|market|instant', t)), supported=True, parser="eddi")


# ====================================================================== NOW heads-ups (David Walker 9 Dec 2026 pt452u "YES BUY NOW OR SELL NOW")
# Real wordings seen: PAT "XAUUSD BUY NOW 3754" / "XAUUSD SELL NOW 3777"; eddi "Xauusd buy now 4440", "GOLD SELL NOW\n\nTP & SL POSTED SOON.";
# FXTV "OPEN GOLD SELLS NOW", "OK!\n\nOPEN GOLD BUYS NOW!", "Enter gold buys now", "OPEN GOLD BUYS BABY!\n\nNOW", "OPEN NEW GOLD SELLS\n\nTRIPLE LOT NOW",
# "OPEN NOW\n\nMORE GOLD BUYS\n\nDOUBLE LOT", "OPEN MORE GOLD SELLS NOW". Not heads-ups: "NOW WE SWITCH TO SELLS", "OPEN GOLD SELLS" (no NOW), anything with SL/TP numbers (full signal).
_NOW_OTHER = re.compile(r"\b(US30|US100|NAS|NASDAQ|BTC|BITCOIN|ETH|EURUSD|GBPUSD|USDJPY|GBPJPY|AUDUSD|NZDUSD|USOIL|OIL|WTI|SILVER|XAG|DJ30|SPX|GER40|DAX)\b")
_NOW_HEAD = re.compile(r"^\W*(?:#\s*)?(?:XAUUSD|XAU/USD|GOLD|XAU)\W{0,3}(?:AGAIN\s+)?(BUY|SELL)\s+NOW\b\W{0,3}(\d{4}(?:\.\d{1,2})?)?(?!\d)")
_NOW_OPEN = re.compile(r"\b(?:OPEN|ENTER|TAKE)\s+(?:NOW\s+)?(?:(?:NEW|MORE|EXTRA|SOME)\s+)?(?:GOLD|XAUUSD)\s+(BUY|SELL)S?\b")
_NOW_PLAIN = re.compile(r"^\W*(BUY|SELL)\s+(?:GOLD|XAUUSD)\s+NOW\b\W{0,3}(\d{4}(?:\.\d{1,2})?)?(?!\d)")
def parse_now_headsup(text):
    """-> dict(symbol='XAUUSD', side, price|None, fmt) for a gold BUY NOW / SELL NOW heads-up, else None. Conservative: needs the word NOW, gold, one side, no SL/TP numbers, no question/conditional/negation."""
    t = " ".join(pat_norm(text).upper().split())
    if not t or len(t) > 200 or not re.search(r"\bNOW\b", t): return None
    if re.search(r"\b(TP\d?|SL|S/L|STOP\s*LOSS|TAKE\s*PROFIT)\b\s*[:@\-]?\s*\d", t): return None
    if "?" in t or re.search(r"\b(IF|WHEN|UNLESS|DON'?T|DONT|NOT|NO|WAIT|AVOID|CLOSE|CANCEL)\b", t): return None
    if _NOW_OTHER.search(t.replace("XAUUSD", "")): return None
    if len(set(re.findall(r"\b(BUY|SELL)S?\b", t))) != 1: return None
    m = _NOW_HEAD.search(t) or _NOW_PLAIN.search(t)
    if m: return dict(symbol="XAUUSD", side=m.group(1), price=float(m.group(2)) if m.group(2) else None, fmt="HEAD")
    m = _NOW_OPEN.search(t)
    if m: return dict(symbol="XAUUSD", side=m.group(1), price=None, fmt="OPEN")
    return None


# ====================================================================== UNITED KINGS (@unitedkings1) source "unitedkings" (David Walker 9 Dec 2026 13:02 SAST pt489u "ADD UNITED KINGS TO THE OTHER GROUPS")
# Real formats (Nov-Dec 2026 history): "Buy Gold @3781-3771 / Sl :3767 / Tp1: 3785 / Tp2: 3789 / Enter Slowly-Layer ..."  and  "Gold Short Zone:3733-3743 / Stop: 3748 / Target 1: 3729 / Target 2: 3725 / Ease in ...".
# Always a zone (entry range), SL and TP lines each on their own line. Heads-up "Scalping Buy Gold slowly HIGH RISK" (no levels), promos, SMC write-ups ("GOLD BUY - SMC breakdown", has "Stop hunt:" but no levels line)
# and result posts ("FREE SETUP ... CLOSE our trade now") are NOT signals. SL/TP/entry are only read from line starts, so prose can never be mistaken for levels.
_UK_HEAD = re.compile(r"^\W{0,4}(?:(buy|sell)\s+(?:gold|xauusd)\b|(?:gold|xauusd)\s+(short|long|buy|sell)\b)\s*(?:@|zone|at|limit|stop|now)?\s*:?\s*@?\s*(\d{4}(?:\.\d+)?)(?:\s*(?:-|to|/)\s*(\d{2,4}(?:\.\d+)?))?", re.I | re.M)
_UK_SL = re.compile(r"^\W{0,3}(?:sl|s/l|stop(?:\s*loss)?)\s*[:@\-]?\s*(\d{4}(?:\.\d+)?)", re.I | re.M)
_UK_TP = re.compile(r"^\W{0,3}(?:tp|target)\s*\d?\s*[:@\-]?\s*(\d{4}(?:\.\d+)?)", re.I | re.M)
def _uk_norm(text):
    t = unicodedata.normalize("NFKC", text or "").replace("\u00a0", " ")
    return re.sub(r"[\u2012\u2013\u2014\u2212]", "-", t)
def parse_uk_signal(text):
    """-> copier signal dict | dict(error=...) | None (not a signal). Zone entry -> entry = zone mid, entry_lo/entry_hi, zone=True (same shape as parse_eddi_signal)."""
    t = _uk_norm(text)
    if not t.strip(): return None
    mh = _UK_HEAD.search(t)
    if not mh: return None
    rest = t[mh.end():]
    ms = _UK_SL.search(rest)
    tps_raw = [float(x) for x in _UK_TP.findall(rest)]
    if not ms or not tps_raw: return None
    sw = (mh.group(1) or mh.group(2)).lower(); side = "BUY" if sw in ("buy", "long") else "SELL"
    lo = float(mh.group(3)); hi = lo
    if mh.group(4):
        bb = float(mh.group(4))
        if bb < 100: bb = float(str(int(lo))[:-len(str(int(bb)))] + str(int(bb)))   # "3783-85" shorthand
        lo, hi = min(lo, bb), max(lo, bb)
    if hi - lo > 25: return dict(symbol="XAUUSD", side=side, error="ZONE_TOO_WIDE", entry_lo=lo, entry_hi=hi)
    e = (lo + hi) / 2; sl = float(ms.group(1)); sgn = 1 if side == "BUY" else -1
    if sgn * (e - sl) <= 0 or not (1.0 <= abs(e - sl) <= 60): return dict(symbol="XAUUSD", side=side, entry=e, entry_lo=lo, entry_hi=hi, tps=tps_raw, sl=sl, error="SL_WRONG_SIDE" if sgn * (e - sl) <= 0 else "bad_sl")
    sld = abs(e - sl); good = []; prev = None
    for x in tps_raw:   # right side of the zone mid, strictly progressing, not absurdly far (typo guard > 4x SL distance)
        if 0 < sgn * (x - e) <= 4 * sld and (prev is None or sgn * (x - prev) > 0): good.append(x); prev = x
    zone = hi > lo
    head = t[mh.start():mh.end()]
    return dict(symbol="XAUUSD", raw_symbol="XAUUSD", side=side, entry=round(e, 5), entry_lo=lo, entry_hi=(hi if zone else None), zone=zone, tps=good, tps_posted=tps_raw,
                invalid_tps=[x for x in tps_raw if x not in good], sl=sl, now=bool(re.search(r"\bnow\b", head, re.I)), supported=True, parser="uk")
def parse_uk_followup(text):
    """Non-signal posts of the channel, LOGGED ONLY by the copier: HEADS_UP ('Scalping Buy Gold slowly HIGH RISK'), CLOSE_CALL ('CLOSE our trade now'), BE ('set breakeven'), TP_HIT (n)."""
    t = _uk_norm(text).lower(); out = []
    m = re.match(r"^\W*(?:scalping\s+)?(buy|sell)\s+gold\s+slowly", t)
    if m: out.append(dict(kind="HEADS_UP", side=m.group(1).upper()))
    if re.search(r"\bclose\s+(?:our|the|this)\s+trade\b", t): out.append(dict(kind="CLOSE_CALL"))
    if re.search(r"\bset\s+(?:a\s+)?break\s*even\b|\btrail\s+your\s+sl\s+to\s+(?:the\s+)?entry", t): out.append(dict(kind="BE"))
    m = re.search(r"\btp\s*(\d)\b", t)
    if m and re.search(r"pips|free setup|bonus", t): out.append(dict(kind="TP_HIT", n=[int(m.group(1))]))
    return out or None


# ====================================================================== REX Trading Signal
# David Walker 9 Dec 2026 16:54 SAST "THIS IS THE MAIN SIGNAL FROM NOW" + 16:56 SAST "JUST THE SIGNALS".
# Channel "REX Trading Signal" @REXTradingSignall, channel id 3910633036 (never the look-alikes @REXTradingSignal / @REXTradingSignalr).
# ONLY trade-setup posts are signals. Real format (all 42 setups, 16 Nov - 9 Dec 2026):
#   "🟡 XAU/USD – Trade Setup #5"  /  "🟢 XAUUSD BUY ZONE: 3770 - 3773"  /  "❌ Stoploss: 3765"  /  "✅ Take Profit: 3778 - 3783 - 3788 - OPEN"
# "OPEN" = open-ended runner, ignored (TP1..TP3 kept). Everything else (TP-hit/updates, daily reports, promos, pinned recovery pitch, chat) -> None.
_REX_SETUP = re.compile(r"trade\s*setup\s*#?\s*\d+", re.I)
_REX_ZONE = re.compile(r"^\W*(?:xau\s*/?\s*usd|gold|xau)\s+(buy|sell)\s+zone\s*:\s*(\d{4}(?:\.\d{1,2})?)\s*-\s*(\d{4}(?:\.\d{1,2})?)\s*$", re.I | re.M)
_REX_SL = re.compile(r"^\W*(?:stop\s*loss|stoploss|sl)\s*:\s*(\d{4}(?:\.\d{1,2})?)\s*$", re.I | re.M)
_REX_TP = re.compile(r"^\W*(?:take\s*profit|tp)\s*:\s*([^\n]*)$", re.I | re.M)
def _rex_norm(text):
    t = unicodedata.normalize("NFKC", text or "").replace("\u00a0", " ")
    return re.sub(r"[\u2012\u2013\u2014\u2212]", "-", t)
def parse_rex_signal(text):
    """-> copier signal dict (zone=True, entry = zone mid, entry_lo/entry_hi) | dict(error=...) | None (not a REX trade setup)."""
    t = _rex_norm(text)
    if not _REX_SETUP.search(t): return None
    mz = _REX_ZONE.search(t)
    if not mz: return None
    side = mz.group(1).upper(); lo, hi = sorted((float(mz.group(2)), float(mz.group(3))))
    if hi - lo > 25: return dict(symbol="XAUUSD", side=side, error="ZONE_TOO_WIDE", entry_lo=lo, entry_hi=hi)
    ms = _REX_SL.search(t, mz.end())
    mt = _REX_TP.search(t, mz.end())
    if not ms: return dict(symbol="XAUUSD", side=side, error="NO_SL")
    e = (lo + hi) / 2; sl = float(ms.group(1)); sgn = 1 if side == "BUY" else -1
    tps_raw = [float(x) for x in re.findall(r"\d{4}(?:\.\d{1,2})?", mt.group(1))] if mt else []
    if sgn * (e - sl) <= 0 or not (1.0 <= abs(e - sl) <= 60):
        return dict(symbol="XAUUSD", side=side, entry=e, entry_lo=lo, entry_hi=hi, sl=sl, tps=tps_raw, error="SL_WRONG_SIDE" if sgn * (e - sl) <= 0 else "bad_sl")
    sld = abs(e - sl); good = []
    for x in tps_raw:   # profit side of the zone, strictly progressing, typo guard 4x SL distance
        if 0 < sgn * (x - e) <= 4 * sld and (not good or sgn * (x - good[-1]) > 0): good.append(x)
    return dict(symbol="XAUUSD", raw_symbol="XAUUSD", side=side, entry=round(e, 5), entry_lo=lo, entry_hi=hi, zone=True, tps=good, tps_posted=tps_raw,
                invalid_tps=[x for x in tps_raw if x not in good], sl=sl, now=False, supported=True, parser="rex",
                open_tp=bool(mt and re.search(r"\bopen\b", mt.group(1), re.I)))
_REX_CANCEL = re.compile(r"\bcancel(?:l?ed|l?ing)?\b|\bno\s+longer\s+valid\b|\bnot\s+(?:valid|active)\s+any\s*more\b", re.I)
def parse_rex_cancel(text):
    """True if a REX post says cancel / no longer valid. The copier only acts on it when it is a REPLY to a REX trade setup."""
    t = _rex_norm(text)
    if _REX_SETUP.search(t) and _REX_ZONE.search(t): return False   # a setup itself is never a cancel
    return bool(_REX_CANCEL.search(t))


# ====================================================================== ADD2 (David approved 10 Dec 2026 20:23 SAST): "XAUUSD CHART ANALYSIS" @XAUUSD_CHART51 = source "chartanalysis",
# "Puprime Fx gold Trading" @sameerfxvip = source "puprime". Gold zone signals only. NFKC-normalised (superscript TP digits -> ASCII).
# CHART ANALYSIS format: "GOLD  SELL 3773 Limit 3777 / TP1 3770 / TP2 3767 / TP3 3764 / TP4. 3761 / TP5. 3758 / SL . 3784".
#   Heads-up "GOLD SELL NOW 3773" (posted ~1 min before the full signal) is NOT a signal here (no Limit/zone, no SL/TP) -> ignored, no NOW entry.
# PUPRIME format: "XAUUSD sell 3786/3788 / TP 1. 3782 / TP 2. 3778 / TP 3. 3775 / TP 4. 3770 / SL. 3795Target".
#   Heads-up "New entry sell 3786" is NOT a signal -> ignored.
# Result posts ("TP n Done Hit Successfully", "TP n HIT 60 PIPS"), promos and close posts are not signals.
def _add2_norm(text):
    t = unicodedata.normalize("NFKC", text or "").replace("\u00a0", " ")
    return re.sub(r"[\u2012\u2013\u2014\u2212]", "-", t)
_ADD2_P = r"(\d{3,5}(?:\.\d{1,2})?)"
_CA_HEAD = re.compile(r"^\W{0,6}(?:GOLD|XAUUSD|XAU)\s+(BUY|SELL)\s*(?:@|:)?\s*" + _ADD2_P + r"\s*(?:LIMIT|LIMT)?\s*(?:@|:|-|/)?\s*" + _ADD2_P, re.I | re.M)
_PP_HEAD = re.compile(r"^\W{0,6}(?:XAUUSD|GOLD|XAU)\s+(BUY|SELL|B\w{0,2}Y)\s*(?:@|:)?\s*" + _ADD2_P + r"\s*(?:/|-|LIMIT)\s*" + _ADD2_P, re.I | re.M)
_ADD2_TP = re.compile(r"\bTP\s*\.?\s*\d?\s*[.:)\-]?\s*" + _ADD2_P + r"(?!\d)", re.I)
_ADD2_SL = re.compile(r"\b(?:SL|S/L|STOP\s*LOSS|STOPLOSS)\s*[.:@\-]?\s*" + _ADD2_P + r"(?!\d)", re.I)
def _add2_parse(text, head_re, name):
    t = _add2_norm(text)
    if not t.strip(): return None
    mh = head_re.search(t)
    if not mh: return None
    rest = t[mh.end():]
    ms = _ADD2_SL.search(rest); tps_raw = [float(x) for x in _ADD2_TP.findall(rest)]
    if not ms or not tps_raw: return None
    side = "BUY" if mh.group(1).upper().startswith("B") else "SELL"
    a, b = float(mh.group(2)), float(mh.group(3)); lo, hi = min(a, b), max(a, b)
    if not (1500 <= lo <= 9000): return None
    if hi - lo > 25: return dict(symbol="XAUUSD", side=side, error="ZONE_TOO_WIDE", entry_lo=lo, entry_hi=hi)
    e = (lo + hi) / 2; sl = float(ms.group(1)); sgn = 1 if side == "BUY" else -1
    if sgn * (e - sl) <= 0 or not (1.0 <= abs(e - sl) <= 60):
        return dict(symbol="XAUUSD", side=side, entry=e, entry_lo=lo, entry_hi=hi, tps=tps_raw, sl=sl, error="SL_WRONG_SIDE" if sgn * (e - sl) <= 0 else "bad_sl")
    sld = abs(e - sl); good = []; prev = None
    for x in tps_raw:
        if 0 < sgn * (x - e) <= 4 * sld and (prev is None or sgn * (x - prev) > 0): good.append(x); prev = x
    zone = hi > lo
    return dict(symbol="XAUUSD", raw_symbol="XAUUSD", side=side, entry=round(e, 5), entry_lo=lo, entry_hi=(hi if zone else None), zone=zone, tps=good, tps_posted=tps_raw,
                invalid_tps=[x for x in tps_raw if x not in good], sl=sl, now=False, supported=True, parser=name)
def parse_chartanalysis_signal(text):
    """XAUUSD CHART ANALYSIS (@XAUUSD_CHART51) full signal -> copier signal dict (zone) | dict(error=...) | None."""
    return _add2_parse(text, _CA_HEAD, "chartanalysis")
def parse_puprime_signal(text):
    """Puprime Fx gold Trading (@sameerfxvip) full signal -> copier signal dict (zone) | dict(error=...) | None."""
    return _add2_parse(text, _PP_HEAD, "puprime")
