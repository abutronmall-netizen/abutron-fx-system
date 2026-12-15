"""ABUTRON client portal: trade history (READ-ONLY, owner-scoped). IC Markets and JustMarkets accounts of the signed-in client only.
Reads the root exporter's per-connection JSON (/var/lib/apex-signup/client-trade-history/<cid>.json). The connection must belong to the
signed-in account in the CRM; the account is masked to the last 4 digits; only whitelisted fields are passed on. No mutations."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import json, os, re, stat, time

DIR = Path('/var/lib/apex-signup/client-trade-history')
SCHEMA = 'abutron.client.trade_history.portal.v1'
CID = re.compile(r'^[0-9a-f]{32}$')
POS_KEYS = ('symbol', 'side', 'volume', 'open_price', 'stop_loss', 'take_profit', 'floating_pnl', 'opened_at_utc')
ORD_KEYS = ('symbol', 'order_type', 'side', 'volume', 'price', 'stop_loss', 'take_profit')
DEAL_KEYS = ('time_utc', 'symbol', 'side', 'action', 'volume', 'price', 'profit', 'costs', 'net')
CONF_KEYS = ('time_utc', 'symbol', 'side', 'order_type', 'volume', 'price', 'stop_loss', 'take_profit', 'status', 'source')


def _read(path, max_size=3_000_000):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 20 <= st.st_size <= max_size:
        raise ValueError('UNTRUSTED_FILE')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        body = os.read(fd, max_size + 1)
    finally:
        os.close(fd)
    d = json.loads(body)
    if not isinstance(d, dict):
        raise ValueError('UNTRUSTED_FILE')
    return d


def _pick(rows, keys, limit):
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            out.append({k: (r.get(k) if isinstance(r.get(k), (int, float, str, type(None))) else None) for k in keys})
        if len(out) >= limit:
            break
    return out


def client_snapshot(connect, owner, now=None):
    now = time.time() if now is None else float(now)
    with connect() as c:
        c.execute('PRAGMA query_only=ON')
        rows = c.execute("""SELECT id,broker,environment,account_reference,status FROM apex_mt5_connections
                            WHERE account_id=? AND broker IN ('IC Markets','JustMarkets','Ultima Markets') ORDER BY broker, created_at LIMIT 20""", (owner,)).fetchall()
    out = []
    for cid, broker, env, ref, status in rows:
        if not (isinstance(cid, str) and CID.fullmatch(cid)):
            continue
        ref = str(ref or '')
        masked = '\u2022\u2022\u2022\u2022' + ref[-4:] if len(ref) >= 4 else '\u2022\u2022\u2022\u2022'
        item = {'broker': broker, 'environment': env, 'account_masked': masked, 'connection_status': status, 'available': False,
                'reason': 'Trade data for this account is not available right now.'}
        try:
            d = _read(DIR / (cid + '.json'))
            if d.get('schema') != 'abutron.client.trade_history.v1' or d.get('connection_id') != cid or d.get('account_masked') != masked:
                raise ValueError('MISMATCH')
        except (OSError, ValueError):
            out.append(item)
            continue
        if d.get('available') is not True:
            out.append(item)
            continue
        cur = d.get('currency') if isinstance(d.get('currency'), str) and len(d['currency']) <= 4 else None
        item.update({
            'available': True, 'reason': None, 'stale': d.get('stale') is True, 'currency': cur,
            'source_synced_at_utc': d.get('source_synced_at_utc'), 'window_days': 90,
            'balance': d.get('balance'), 'equity': d.get('equity'),
            'positions': _pick(d.get('positions'), POS_KEYS, 100),
            'pending_count': d.get('pending_count') if isinstance(d.get('pending_count'), int) else None,
            'pending_orders': _pick(d.get('pending_orders'), ORD_KEYS, 100),
            'pending_detail_available': d.get('pending_detail_available') is True,
            'pending_note': d.get('pending_note') if isinstance(d.get('pending_note'), str) else None,
            'deals_available': d.get('deals_available') is True,
            'deals_note': d.get('deals_note') if isinstance(d.get('deals_note'), str) else None,
            'deals': _pick(d.get('deals'), DEAL_KEYS, 500),
            'confirmations_available': d.get('confirmations_available') is True,
            'confirmations': _pick(d.get('confirmations'), CONF_KEYS, 200),
        })
        out.append(item)
    return {'schema': SCHEMA, 'checked_at_utc': datetime.fromtimestamp(now, timezone.utc).replace(microsecond=0).isoformat(),
            'scope': 'AUTHENTICATED_CLIENT_ACCOUNTS_ONLY', 'read_only': True, 'accounts': out}
