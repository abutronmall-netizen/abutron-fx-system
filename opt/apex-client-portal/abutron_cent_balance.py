"""Cent-account balance for the portal (David Walker 10 Dec 2026): only accounts whose terminal reports a CENT currency (e.g. USC).
Values are shown as the terminal shows them (66.08 USC), never converted. Non-cent accounts return None and stay unchanged."""
import json, re, time
DIR = "/var/lib/abutron-account-status/"
def cent_balance(cid, max_age=180):
    if not isinstance(cid, str) or not re.fullmatch(r"[0-9a-f]{32}", cid): return None
    try:
        with open(DIR + cid + ".json", encoding="utf-8") as fh: r = json.load(fh)
    except (OSError, ValueError): return None
    if r.get("cent") is not True or r.get("connection_id") != cid: return None
    fresh = time.time() - int(r.get("observed_at", 0)) <= max_age
    cur = str(r.get("currency", ""))[:8]
    return {"balance": r.get("balance"), "equity": r.get("equity"), "floating": r.get("floating"), "currency": cur,
            "cent_account": True, "balance_fresh": fresh, "balance_observed_at": r.get("observed_at"),
            "balance_display": "Balance %.2f %s | Equity %.2f %s" % (r.get("balance") or 0, cur, r.get("equity") or 0, cur)}
