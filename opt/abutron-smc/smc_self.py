"""ABUTRON SMC self-signal core ("Version B", David Walker 9 Dec 2026 pt508u: run on own analysis, DEMO accounts only).
Rules = /workspace/self-bot-research/engine.py replay (ob_limit, k=1, bias h1, news block30, exit zone15, no BE, max 3/day, 1 open):
  setup  : every M5 CHoCH (smc_core structure rules, internal fractal k=1) -> OB (lo, hi); ATR = mean M5 true range(14) at the CHoCH bar
  entry  : limit at the OB near edge (buy = OB hi, sell = OB lo); SL = OB far edge -/+ max(0.5, 0.3 x ATR); skip if risk < 1 or > 25
  life   : M5 bars CHoCH+1 .. min(CHoCH+36, next CHoCH) (3 h); dead if price runs 1R away before the fill
  at fill: H1 structure trend (k=2) must agree; no high-impact USD event within +-30 min; TP = M15 opposite confirmed swing (fractal k=3), must be >= 1R away
  limits : one trade at a time (logical, bar-simulated), max 3 fills per UTC day, time stop 1440 M1 bars, no break-even
The logical state machine below runs on CLOSED broker bars exactly like the replay (spread 0.25 for touch/exit tests); smc_bot mirrors it at the broker."""
import numpy as np, datetime as dt, os
SPR = 0.25; W5 = 36; MAXHOLD = 1440; K = 1; MAXDAY = 3; NEWS_PAD = 1800; MINR, MAXR = 1.0, 25.0

def structure(b, k=2):
    h, l, o, c = b['h'], b['l'], b['o'], b['c']; n = len(h)
    trend = np.zeros(n, int); ob_lo = np.full(n, np.nan); ob_hi = np.full(n, np.nan)
    sh = sl = None; sh_i = sl_i = None; tr = 0; last = (np.nan, np.nan)
    for i in range(n):
        j = i - k
        if j >= k:
            if h[j] == max(h[j - k:j + k + 1]): sh, sh_i = h[j], j
            if l[j] == min(l[j - k:j + k + 1]): sl, sl_i = l[j], j
        if sh is not None and c[i] > sh and tr != 1:
            lo_i = min(range(sh_i, i + 1), key=lambda x: l[x])
            ob = next((x for x in range(lo_i, max(lo_i - 6, 0), -1) if c[x] < o[x]), lo_i)
            tr = 1; last = (l[ob], max(o[ob], c[ob]) if c[ob] < o[ob] else h[ob]); sh = None
        elif sl is not None and c[i] < sl and tr != -1:
            hi_i = max(range(sl_i, i + 1), key=lambda x: h[x])
            ob = next((x for x in range(hi_i, max(hi_i - 6, 0), -1) if c[x] > o[x]), hi_i)
            tr = -1; last = (min(o[ob], c[ob]) if c[ob] > o[ob] else l[ob], h[ob]); sl = None
        elif sh is not None and c[i] > sh: sh = None
        elif sl is not None and c[i] < sl: sl = None
        trend[i] = tr; ob_lo[i], ob_hi[i] = last
    return trend, ob_lo, ob_hi

def swings_asof(b, k=3):
    h, l = b['h'], b['l']; n = len(h); SH = np.full(n, np.nan); SL = np.full(n, np.nan); sh = sl = np.nan
    for i in range(n):
        j = i - k
        if j >= k:
            if h[j] == h[j - k:j + k + 1].max(): sh = h[j]
            if l[j] == l[j - k:j + k + 1].min(): sl = l[j]
        SH[i], SL[i] = sh, sl
    return SH, SL

def atr(b, n=14):
    if len(b['c']) == 0: return np.zeros(0)
    pc = np.r_[b['c'][0], b['c'][:-1]]; tr = np.maximum(b['h'] - b['l'], np.maximum(abs(b['h'] - pc), abs(b['l'] - pc)))
    return np.convolve(tr, np.ones(n) / n)[:len(tr)]

def h1_from_m15(b15, now):
    t = b15['t']
    if len(t) == 0: return dict(t=np.zeros(0, np.int64), o=np.zeros(0), h=np.zeros(0), l=np.zeros(0), c=np.zeros(0), sec=3600)
    k = t // 3600; idx = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]); end = np.r_[idx[1:], len(k)]
    H = dict(t=k[idx] * 3600, o=b15['o'][idx], h=np.maximum.reduceat(b15['h'], idx), l=np.minimum.reduceat(b15['l'], idx), c=b15['c'][end - 1], sec=3600)
    m = H['t'] + 3600 <= now
    return {x: (v[m] if isinstance(v, np.ndarray) else v) for x, v in H.items()}

class Ctx:
    """Per-loop derived arrays (cached on the last closed bar times)."""
    _c = {}
    def __init__(self, b1, b5, b15, now):
        self.b1, self.b5, self.b15 = b1, b5, b15
        k5 = (len(b5['t']), int(b5['t'][-1]) if len(b5['t']) else 0, int(b5['t'][0]) if len(b5['t']) else 0)
        if Ctx._c.get('k5') != k5:
            tr, lo, hi = structure(b5, K); a = atr(b5)
            flips = np.flatnonzero((tr != 0) & (np.r_[0, tr[:-1]] != tr))
            Ctx._c.update(k5=k5, flips=[dict(i=int(i), t5=int(b5['t'][i]), end=int(b5['t'][i]) + 300, sd=int(tr[i]), lo=float(lo[i]), hi=float(hi[i]), atr=float(a[i])) for i in flips])
        k15 = (len(b15['t']), int(b15['t'][-1]) if len(b15['t']) else 0, int(b15['t'][0]) if len(b15['t']) else 0)
        if Ctx._c.get('k15') != k15:
            H = h1_from_m15(b15, int(b15['t'][-1]) + 900 if len(b15['t']) else 0)
            Ctx._c.update(k15=k15, h1=H, trh1=structure(H, 2)[0] if len(H['t']) else np.zeros(0, int), sw15=swings_asof(b15, 3))
        self.flips = Ctx._c['flips']; self.h1 = Ctx._c['h1']; self.trh1 = Ctx._c['trh1']; self.sw15 = Ctx._c['sw15']
    def h1_trend(self, t):
        i = int(np.searchsorted(self.h1['t'] + 3600, t, side='right') - 1)
        return int(self.trh1[i]) if i >= 0 else 0
    def target(self, t, sd):
        i = int(np.searchsorted(self.b15['t'] + 900, t, side='right') - 1)
        if i < 0: return None
        hi, lo = self.sw15[0][i], self.sw15[1][i]
        if np.isnan(hi) or np.isnan(lo) or not hi > lo: return None
        return float(hi if sd == 1 else lo)
    def pd15_ok(self, t, sd, price):
        """= engine.features pd15: entry below EQ for buys / above EQ for sells; False if there is no valid M15 range."""
        i = int(np.searchsorted(self.b15['t'] + 900, t, side='right') - 1)
        if i < 0: return False
        hi, lo = self.sw15[0][i], self.sw15[1][i]
        if np.isnan(hi) or np.isnan(lo) or not hi > lo: return False
        eq = (hi + lo) / 2; E_ = price
        return bool(E_ < eq) if sd == 1 else bool(E_ > eq)

def pd_m15_on():
    """SMC_SELF_PD_M15=1 (David Walker 9 Dec 2026 pt517u): buy only in M15 discount, sell only in M15 premium (M15 k=3 swing range 50% EQ)."""
    return os.environ.get("SMC_SELF_PD_M15", "0").strip() == "1"
def news_near(events, t, pad=NEWS_PAD):
    return next((e for e in events if abs(e['t'] - t) <= pad), None)

def new_state(): return dict(last_m1=0, last_flip_end=0, setup=None, trade=None, perday={}, done=[])

def advance(S, C, events, log, now):
    """Process closed M1 bars (t + 60 <= now) not yet seen, in time order, exactly like engine.setups + exit_sim + pick."""
    b1, b5 = C.b1, C.b5; out = []
    m = (b1['t'] > S['last_m1']) & (b1['t'] + 60 <= now)
    for j in np.flatnonzero(m):
        t = int(b1['t'][j]); o, h, l, c = (float(b1[x][j]) for x in ('o', 'h', 'l', 'c'))
        # 1) newest CHoCH whose M5 bar closed at or before this minute -> the (single) live setup
        fl = [f for f in C.flips if f['end'] <= t and f['end'] > S['last_flip_end']]
        if fl:
            f = fl[-1]; S['last_flip_end'] = f['end']
            old = S.get('setup')
            if old and old['status'] == 'armed': old['status'] = 'dead'; log(dict(kind='SELF_SETUP_DEAD', id=old['id'], why='next_choch'))
            sd = f['sd']; buf = max(0.5, 0.3 * f['atr']); E = f['hi'] if sd == 1 else f['lo']; SL = f['lo'] - buf if sd == 1 else f['hi'] + buf; risk = abs(E - SL)
            st = dict(id='B%d:%d' % (sd, f['end']), sd=sd, choch_end=f['end'], t5=f['t5'], ob_lo=round(f['lo'], 2), ob_hi=round(f['hi'], 2), atr=round(f['atr'], 3),
                      E=round(float(E), 2), SL=round(float(SL), 2), risk=round(float(risk), 2), status='armed', Er=float(E))   # Er = unrounded entry, only for the P/D comparison (= engine)
            if not (MINR <= risk <= MAXR) or not np.isfinite(risk): st['status'] = 'dead'; st['why'] = 'risk_out_of_range'
            S['setup'] = st; log(dict(kind='SELF_SETUP', **st))
        st = S.get('setup')
        # 2) setup lifetime: M5 buckets CHoCH+1 .. CHoCH+36 (by closed-bar count; the next CHoCH is handled above)
        if st and st['status'] == 'armed':
            bucket = t // 300 * 300
            nb = int(((b5['t'] > st['t5']) & (b5['t'] < bucket)).sum()) + 1
            if nb > W5: st['status'] = 'dead'; st['why'] = 'expired'; log(dict(kind='SELF_SETUP_DEAD', id=st['id'], why='expired'))
        # 3) logical trade exits (engine exit_sim: SL first, TP from the bar after the fill, time stop)
        tr = S.get('trade')
        if tr and tr.get('open'):
            sd = tr['sd']; hb, lb = (h, l) if sd == 1 else (h + SPR, l + SPR); tr['bars'] += 1; ex = None
            if (sd == 1 and lb <= tr['SL']) or (sd == -1 and hb >= tr['SL']): ex = ('SL', tr['SL'])
            elif tr['bars'] > 1 and ((sd == 1 and hb >= tr['TP']) or (sd == -1 and lb <= tr['TP'])): ex = ('TP', tr['TP'])
            elif tr['bars'] >= MAXHOLD: ex = ('TIME', c if sd == 1 else c + SPR)
            if ex:
                tr.update(open=False, exit=ex[0], exit_px=round(ex[1], 2), exit_t=t, R=round((ex[1] - tr['E']) * sd / tr['risk'], 3))
                log(dict(kind='SELF_EXIT', **tr)); out.append(('exit', dict(tr))); S['done'] = (S['done'] + [dict(tr)])[-50:]
        # 4) armed setup on this bar: run 1R without us -> dead; touch -> fill (then the at-fill filters decide)
        if st and st['status'] == 'armed':
            sd, E, risk = st['sd'], st['E'], st['risk']
            ran = (h >= E + risk) if sd == 1 else (l <= E - risk); fill = (l + SPR <= E) if sd == 1 else (h >= E)
            if ran: st['status'] = 'dead'; st['why'] = 'ran_1R'; log(dict(kind='SELF_SETUP_DEAD', id=st['id'], why='ran_1R'))
            elif fill:
                st['status'] = 'filled'; day = dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()
                why = None; tp = None
                if C.h1_trend(t) != sd: why = 'h1_trend_against'
                elif pd_m15_on() and not C.pd15_ok(t, sd, st.get('Er', E)): why = 'not_discount_m15' if sd == 1 else 'not_premium_m15'
                elif news_near(events, t): why = 'news30:' + str(news_near(events, t).get('title'))
                else:
                    tp = C.target(t, sd)
                    if tp is None or (tp - E) * sd < 1.0 * risk: why = 'zone_lt_1R'
                    elif S.get('trade') and (S['trade'].get('open') or t < S['trade'].get('exit_t', 0)): why = 'busy'
                    elif S['perday'].get(day, 0) >= MAXDAY: why = 'max_3_per_day'
                if why: st['why'] = why; log(dict(kind='SELF_FILL_SKIPPED', id=st['id'], t=t, why=why)); out.append(('skip', dict(st)))
                else:
                    S['perday'][day] = S['perday'].get(day, 0) + 1
                    S['trade'] = dict(id=st['id'], sd=sd, t=t, E=E, SL=st['SL'], TP=round(tp, 2), risk=risk, bars=1, open=True)
                    log(dict(kind='SELF_FILL', **S['trade'])); out.append(('fill', dict(S['trade'])))
                    # the fill bar itself can stop out (engine checks SL on the fill bar)
                    tr = S['trade']; hb, lb = (h, l) if sd == 1 else (h + SPR, l + SPR)
                    if (sd == 1 and lb <= tr['SL']) or (sd == -1 and hb >= tr['SL']):
                        tr.update(open=False, exit='SL', exit_px=tr['SL'], exit_t=t, R=round((tr['SL'] - E) * sd / risk, 3)); log(dict(kind='SELF_EXIT', **tr)); out.append(('exit', dict(tr)))
                        S['done'] = (S['done'] + [dict(tr)])[-50:]
        S['last_m1'] = t
    for d in [d for d in S['perday'] if d < (dt.date.fromtimestamp(now) - dt.timedelta(days=3)).isoformat()]: S['perday'].pop(d)
    return out

def intent(S, C, events, now):
    """What should be resting at the broker now: dict(limit order) or None, plus the reason (for logs/status)."""
    st = S.get('setup'); tr = S.get('trade')
    if not st or st['status'] != 'armed': return None, 'no_armed_setup'
    if tr and tr.get('open'): return None, 'busy_trade_open'
    day = dt.datetime.fromtimestamp(now, dt.timezone.utc).date().isoformat()
    if S['perday'].get(day, 0) >= MAXDAY: return None, 'max_3_per_day'
    if C.h1_trend(now) != st['sd']: return None, 'h1_trend_against'
    if pd_m15_on() and not C.pd15_ok(now, st['sd'], st.get('Er', st['E'])): return None, ('not_discount_m15' if st['sd'] == 1 else 'not_premium_m15')
    nn = news_near(events, now)
    if nn: return None, 'news30:' + str(nn.get('title'))
    tp = C.target(now, st['sd'])
    if tp is None or (tp - st['E']) * st['sd'] < st['risk']: return None, 'zone_lt_1R'
    return dict(id=st['id'], sd=st['sd'], limit=st['E'], sl=st['SL'], tp=round(tp, 2), risk=st['risk'], oexp=st['choch_end'] + (W5 + 1) * 300), 'place'
