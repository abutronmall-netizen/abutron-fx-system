"""APEX Deriv MT5 bridge: official MetaQuotes Python library, DEMO reads only.

Invoked as an unprivileged Windows Python process under Wine; JSON on stdin.
No trading, order_send, pending orders, or account credentials are persisted by
this script. MT5 itself may retain account state per its own configuration.
"""
import json
import sys

def result(ok, error="", data=None):
    print(json.dumps({"ok": bool(ok), "error": error, "data": data or {}}, separators=(",", ":")), flush=True)

def main():
    try:
        incoming = json.loads(sys.stdin.readline())
        if not isinstance(incoming, dict):
            raise ValueError("invalid request")
        action = incoming.get("action")
        if action not in ("connect", "status", "history"):
            result(False, "Unsupported action")
            return
        days = incoming.get("days", 30)
        if action == "history" and (type(days) is not int or days not in (7, 30, 90)):
            result(False, "Invalid history interval")
            return
        import MetaTrader5 as mt5
        import re
        server = str(incoming.get("server") or "").strip()
        login = incoming.get("login")
        password = incoming.get("password")
        if action == "connect":
            if not isinstance(login, int) or isinstance(login, bool) or not 1000 <= login < 10**16:
                result(False, "Invalid MT5 account number")
                return
            if not isinstance(password, str) or not 1 <= len(password) <= 160:
                result(False, "MT5 password required")
                return
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,79}", server):
                result(False, "Invalid broker server name")
                return
            if "deriv" not in server.lower() or "demo" not in server.lower():
                result(False, "Only Deriv DEMO servers are allowed")
                return
        path = r"C:\Program Files\MetaTrader 5\terminal64.exe"
        if action == "connect":
            ready = mt5.initialize(path, login=login, password=password,
                                   server=server, timeout=25000)
        else:
            ready = mt5.initialize(path, timeout=8000)
        if not ready:
            result(False, "MT5 terminal connection unavailable. Verify terminal and Deriv DEMO details.")
            return
        try:
            info = mt5.account_info()
            terminal = mt5.terminal_info()
            if info is None or terminal is None or not terminal.connected:
                result(False, "MT5 has no connected account")
                return
            if (int(info.trade_mode) != mt5.ACCOUNT_TRADE_MODE_DEMO
                    or "deriv" not in str(info.company).lower()
                    or "demo" not in str(info.server).lower()):
                result(False, "Account rejected: only verified Deriv DEMO accounts are allowed")
                return
            if action == "connect" and int(info.login) != login:
                result(False, "MT5 returned a different account; connection rejected")
                return
            if action == "history":
                from datetime import datetime, timedelta, timezone
                now = datetime.now(timezone.utc)
                from_date = now - timedelta(days=days)
                deals = mt5.history_deals_get(from_date, now)
                if deals is None:
                    result(False, "MT5 trade history temporarily unavailable")
                    return
                trade_types = (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL)
                closing_entries = (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_INOUT,
                                   mt5.DEAL_ENTRY_OUT_BY)
                trades = [d for d in deals if int(d.type) in trade_types]
                closed = [d for d in trades if int(d.entry) in closing_entries]
                trades.sort(key=lambda d: (int(getattr(d, "time_msc", 0)),
                                           int(d.ticket)), reverse=True)
                deal_rows = []
                for deal in trades[:250]:
                    entry = int(deal.entry)
                    deal_rows.append({
                        "ticket": str(deal.ticket),
                        "position_id": str(deal.position_id),
                        "time_utc": datetime.fromtimestamp(
                            int(deal.time), tz=timezone.utc).isoformat(),
                        "symbol": str(deal.symbol),
                        "side": "BUY" if int(deal.type) == mt5.DEAL_TYPE_BUY else "SELL",
                        "entry": (
                            "CLOSE" if entry == mt5.DEAL_ENTRY_OUT
                            else "REVERSE" if entry == mt5.DEAL_ENTRY_INOUT
                            else "CLOSE BY" if entry == mt5.DEAL_ENTRY_OUT_BY
                            else "OPEN"),
                        "volume": float(deal.volume),
                        "price": float(deal.price),
                        "profit": float(deal.profit),
                        "commission": float(deal.commission),
                        "swap": float(deal.swap),
                        "fee": float(deal.fee),
                        "net": float(deal.profit + deal.commission +
                                     deal.swap + deal.fee),
                    })
                gross = sum(float(d.profit) for d in trades)
                commission = sum(float(d.commission) for d in trades)
                swaps = sum(float(d.swap) for d in trades)
                fees = sum(float(d.fee) for d in trades)
                result(True, data={
                    "login": int(info.login), "server": str(info.server),
                    "company": str(info.company), "mode": "DEMO",
                    "currency": str(info.currency),
                    "days": days,
                    "trade_executions": len(trades),
                    "closing_executions": len(closed),
                    "gross_realized_profit": round(gross, 2),
                    "commissions": round(commission, 2),
                    "swaps": round(swaps, 2),
                    "fees": round(fees, 2),
                    "net_trading_pnl": round(gross + commission + swaps + fees, 2),
                    "deals": deal_rows,
                    "truncated": len(trades) > 250,
                    "period_start_utc": from_date.isoformat(),
                    "period_end_utc": now.isoformat(),
                    "trading_execution_enabled": False,
                })
                return
            positions = mt5.positions_get()  # Official read-only MT5 API.
            if positions is None:
                result(False, "Could not retrieve current MT5 positions")
                return
            symbols = mt5.symbols_total()
            if symbols is None:
                result(False, "Could not retrieve current MT5 symbols")
                return
            position_rows = []
            for position in positions[:50]:
                position_rows.append({
                    "ticket": int(position.ticket),
                    "symbol": str(position.symbol),
                    "side": "BUY" if int(position.type) == mt5.POSITION_TYPE_BUY else "SELL",
                    "volume": float(position.volume),
                    "open_price": float(position.price_open),
                    "current_price": float(position.price_current),
                    "profit": float(position.profit),
                    "sl": float(position.sl),
                    "tp": float(position.tp),
                })
            data = {
                "login": int(info.login), "server": str(info.server),
                "company": str(info.company), "mode": "DEMO",
                "currency": str(info.currency), "balance": float(info.balance),
                "equity": float(info.equity), "free_margin": float(info.margin_free),
                "margin": float(info.margin), "profit": float(info.profit),
                "positions": len(positions), "position_rows": position_rows,
                "positions_truncated": len(positions) > 50,
                "symbols": int(symbols),
                "trading_execution_enabled": False,
            }
            result(True, data=data)
        finally:
            mt5.shutdown()
    except Exception:
        # Never put broker credentials or upstream exceptions in responses/logs.
        result(False, "MT5 connection failed. Check DEMO credentials, terminal and exact server name.")

if __name__ == "__main__":
    main()
