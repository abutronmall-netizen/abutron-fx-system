"""ABUTRON client portal: per-account health panel (READ-ONLY, owner-scoped).

Since 11 Dec 2026 the exporter also covers JustMarkets/Ultima LIVE (Research OS runners) and IC DEMO
accounts (engine status, last price, broker session sync, open-risk pause), and a switch that is ON but
held OFF by a safety/risk check is shown with its real reason instead of "change pending".
Combines, for the signed-in client's OWN MT5 connections only:
  * CRM connection state + trading switch state (apex_mt5_connections / apex_trade_controls)
  * last quote age from the FP market snapshot (/var/lib/apex-signup/fp-market-ui/<cid>.json)
  * last broker sync from native history (/var/lib/apex-signup/fp-native-history/<cid>.json)
  * plain-language "why no trade" summary exported by the root read-only exporter
    (/var/lib/apex-signup/fp-account-health/<cid>.json)
No mutations, no thresholds or strategy internals, no logins (masked to last 4 digits).
"""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import json, os, re, stat, time

STATE = Path('/var/lib/apex-signup')
MARKET = STATE / 'fp-market-ui'
HISTORY = STATE / 'fp-native-history'
HEALTH = STATE / 'fp-account-health'
SCHEMA = 'abutron.client.account_health.portal.v1'
HEALTH_SCHEMA = 'abutron.client.account_health.readonly.v1'
CID = re.compile(r'^[0-9a-f]{32}$')
QUOTE_FRESH_S = 180
ENGINE_FRESH_S = 300
CATS = {'DAILY_TRADE_LIMIT', 'DAILY_LOSS_LIMIT', 'SESSION_BLOCK', 'WATCH_ONLY', 'MAX_OPEN_TRADES',
        'COOLING_DOWN', 'FILTER_BLOCKED', 'WAITING_FOR_DATA'}


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _read(path: Path, max_size=2_000_000):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 20 <= st.st_size <= max_size:
        raise ValueError('UNTRUSTED_FILE')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        body = os.read(fd, max_size + 1)
    finally:
        os.close(fd)
    doc = json.loads(body)
    if not isinstance(doc, dict):
        raise ValueError('UNTRUSTED_FILE')
    return doc


def _quote(cid, masked, now):
    try:
        d = _read(MARKET / (cid + '.json'))
    except (OSError, ValueError):
        return None
    if d.get('account_masked') != masked or d.get('environment') != 'DEMO':
        return None
    newest = None
    for s in d.get('symbols') or []:
        if isinstance(s, dict):
            t = _ts(s.get('quote_timestamp_utc'))
            if t and (newest is None or t > newest):
                newest = t
    if newest is None:
        return None
    return {'last_quote_at_utc': datetime.fromtimestamp(newest, timezone.utc).replace(microsecond=0).isoformat(),
            'last_quote_age_seconds': max(0, int(now - newest))}


def _quote_from_engine(engine, now):
    t = _ts(engine.get('price_at_utc')) if engine else None
    if not t:
        return None
    return {'last_quote_at_utc': datetime.fromtimestamp(t, timezone.utc).replace(microsecond=0).isoformat(),
            'last_quote_age_seconds': max(0, int(now - t))}


def _history_sync(cid, masked):
    try:
        d = _read(HISTORY / (cid + '.json'))
    except (OSError, ValueError):
        return None
    if d.get('account_masked') != masked:
        return None
    return d.get('generated_at_utc')


def _engine(cid, now):
    try:
        d = _read(HEALTH / (cid + '.json'), 200_000)
    except (OSError, ValueError):
        return None
    if d.get('schema') != HEALTH_SCHEMA or d.get('connection_id') != cid:
        return None
    gen = _ts(d.get('generated_at_utc'))
    chk = _ts(d.get('engine_checked_at_utc'))
    fresh = bool(gen and now - gen <= ENGINE_FRESH_S and chk and now - chk <= ENGINE_FRESH_S)
    def clean(b, keys):
        return {k: b.get(k) for k in keys}
    reasons = [clean(b, ('category', 'label', 'count', 'last_at_utc'))
               for b in d.get('blocked_reasons') or [] if isinstance(b, dict) and b.get('category') in CATS]
    recent = [clean(b, ('at_utc', 'symbol', 'category', 'label'))
              for b in d.get('recent_blocked') or [] if isinstance(b, dict) and b.get('category') in CATS][:6]
    primary = d.get('primary_reason') if d.get('primary_reason') in CATS else None
    rp = d.get('risk_pause') if isinstance(d.get('risk_pause'), dict) else None
    if rp is not None:
        rp = {k: rp.get(k) for k in ('limit_pct', 'open_risk_pct', 'above_limit')}
    def _num(x):
        return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None
    if rp is not None:
        rp['limit_pct'], rp['open_risk_pct'] = _num(rp['limit_pct']), _num(rp['open_risk_pct'])
        rp['above_limit'] = rp['above_limit'] is True
    return {'engine_ok': d.get('engine_ok', True) is not False,
            'blocked_known': d.get('blocked_known', True) is not False,
            'price_at_utc': d.get('price_at_utc'), 'broker_synced_at_utc': d.get('broker_synced_at_utc'),
            'risk_pause': rp,
            'engine_fresh': fresh, 'engine_checked_at_utc': d.get('engine_checked_at_utc'),
            'window_minutes': d.get('window_minutes'), 'primary_reason': primary,
            'primary_label': d.get('primary_label') if primary else None,
            'blocked_reasons': reasons, 'recent_blocked': recent}


def _summary(conn_status, switch_on, pending, quote, engine, env, reason=None):
    """Plain-language one-liners. Never exposes thresholds."""
    if conn_status != 'CONNECTED':
        return ('NOT_CONNECTED', 'Not connected', 'The broker session is not connected. Reconnect the account to resume.')
    if not switch_on:
        if pending and reason == 'RISK':
            rp = (engine or {}).get('risk_pause') or {}
            lim, cur = rp.get('limit_pct'), rp.get('open_risk_pct')
            if rp.get('above_limit') and lim:
                txt = 'Paused by risk check: open risk is above %g%% of the account' % lim
                if cur:
                    txt += ' (now about %g%%)' % cur
                txt += '. New trades resume automatically once the open trade closes or the risk falls back under the limit.'
            else:
                txt = ('Paused by risk check: open risk on this account is above its limit or still being verified. '
                       'New trades resume automatically once the check passes.')
            return ('RISK_PAUSED', 'Connected, paused by risk check', txt)
        if pending and reason == 'SAFETY':
            return ('SAFETY_CHECK', 'Connected, waiting for safety check',
                    'Your trading switch is on. New trades start automatically once the account passes its safety checks (broker data, prices and engine all current).')
        if pending:
            return ('SWITCH_PENDING', 'Connected, trading switch pending', 'Your trading switch change is being applied.')
        return ('CONNECTED_TRADING_OFF', 'Connected, trading off',
                'Your account is connected but automatic trading is switched off, so no new trades are opened.')
    if engine is None:
        return ('CONNECTED_NO_ENGINE', 'Connected, waiting for trading engine',
                'Trading is switched on; the trading engine has not reported for this account yet.')
    if engine.get('engine_ok') is False:
        return ('ENGINE_BLOCKED', 'Connected, engine paused',
                'The trading engine is holding this account on a safety check, so no new trades open until it clears.')
    if not engine['engine_fresh']:
        return ('ENGINE_STALE', 'Connected, engine status delayed',
                'The trading engine has not reported recently. New trades may be delayed.')
    if quote is None or quote['last_quote_age_seconds'] > QUOTE_FRESH_S:
        return ('PRICES_STALE', 'Connected, prices not updating',
                'No fresh broker prices right now (the market may be closed). Trades open only on live prices.')
    if engine['primary_label']:
        return ('TRADING_ON_WAITING', 'Connected, trading on', engine['primary_label'])
    return ('TRADING_ON', 'Connected, trading on', 'Live prices are flowing and the engine is scanning for setups.')


def client_snapshot(connect, owner, now=None):
    now = time.time() if now is None else float(now)
    with connect() as c:
        c.execute('PRAGMA query_only=ON')
        rows = c.execute("""SELECT x.id,x.broker,x.environment,x.account_reference,x.broker_server,x.status,
              x.updated_at,COALESCE(t.desired_enabled,0),COALESCE(t.effective_enabled,0),COALESCE(t.last_error,'')
              FROM apex_mt5_connections x LEFT JOIN apex_trade_controls t ON t.connection_id=x.id
              WHERE x.account_id=? ORDER BY x.created_at DESC LIMIT 20""", (owner,)).fetchall()
    out = []
    for cid, broker, env, ref, server, status, updated, desired, effective, last_error in rows:
        if not (isinstance(cid, str) and CID.fullmatch(cid)):
            continue
        ref = str(ref or '')
        masked = '••••' + ref[-4:] if len(ref) >= 4 else '••••'
        fp_demo = broker == 'FP Markets' and env == 'DEMO'
        engine = _engine(cid, now)
        quote = _quote(cid, masked, now) if fp_demo else _quote_from_engine(engine, now)
        switch_on = int(effective) == 1
        pending = int(desired) != int(effective)
        reason = None
        if pending and int(desired) == 1:
            le = str(last_error or '')
            if le == 'IC_OWNER_RISK_UNRECONCILED':
                reason = 'RISK'
            elif le.startswith('IC_'):
                reason = 'SAFETY'
        state, label, explain = _summary(status, switch_on, pending, quote, engine, env, reason)
        out.append({
            'connection_id': cid, 'broker': broker, 'environment': env, 'account_masked': masked,
            'broker_server': server, 'connection_status': status,
            'connection_updated_at': updated,
            'trading_switch': 'ON' if switch_on else 'OFF',
            'trading_switch_pending': pending and reason is None,
            'trading_switch_reason': {'RISK': 'RISK_CHECK', 'SAFETY': 'SAFETY_CHECK'}.get(reason),
            'quote': quote,
            'broker_history_synced_at_utc': _history_sync(cid, masked) if fp_demo else (engine or {}).get('broker_synced_at_utc'),
            'engine': engine,
            'state': state, 'state_label': label, 'explanation': explain,
        })
    return {'schema': SCHEMA, 'checked_at_utc': datetime.fromtimestamp(now, timezone.utc).replace(microsecond=0).isoformat(),
            'scope': 'AUTHENTICATED_CLIENT_ACCOUNTS_ONLY', 'read_only': True, 'accounts': out}
