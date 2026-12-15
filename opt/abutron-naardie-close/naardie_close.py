#!/usr/bin/env python3
"""ABUTRON Naardie "close gold in profit" trigger (David Walker approval 15 Dec 2026 23:42 SAST; Ultima EXCLUDED per David 15 Dec 2026 23:44 SAST).
Tails the READ-ONLY WhatsApp reader output (messages.jsonl). On a message from the target group "Naardie FX LF Gold Signals 2" containing
"close gold in profit(s)" (case/whitespace-insensitive) it closes every open gold position it can reach on every MT5 account the copier runs
EXCEPT Ultima, using the platform's existing ABXVP_ORDER_REQ_V1 CLOSE request (EA closes own-VP-magic tickets only).
Never touches WhatsApp (read of a local file only). Never touches Ultima. Disable: touch /etc/abutron/naardie-close.disable or systemctl stop."""
import os, re, sys, json, time, uuid, sqlite3, unicodedata, datetime as dt
from pathlib import Path

WA_DIR = Path("/var/lib/abutron-whatsapp"); MSGS = WA_DIR / "messages.jsonl"; WA_STATUS = WA_DIR / "status.json"
TARGET_GROUP = "Naardie FX LF Gold Signals 2"
PHRASE = re.compile(r"close\s+gold\s+in\s+profits?")
ENV = Path("/etc/abutron/tg-copier.env"); CRM_DB = "/var/lib/apex-signup/accounts.sqlite3"
STATE_DIR = Path("/var/lib/abutron-naardie-close"); STATE = STATE_DIR / "state.json"
LOG = Path("/var/log/abutron/naardie-close.log"); DISABLE = Path("/etc/abutron/naardie-close.disable")
MAX_AGE = 600; REQ_TTL = 60; ACK_WAIT = 20; PASSES = 3
# Ultima is OUT OF SCOPE and must never be touched: label / kind / server / broker / pinned connection id are all checked.
ULTIMA_CID_DENY = {"f5cc65f382154bf915ffcfd3238c1c60"}

def now(): return time.time()
def mask(s): 
    for _ in range(2): s = re.sub(r"(^|[^0-9])[0-9]{7,8}([^0-9]|$)", r"\1<num>\2", s)
    return s
def jlog(kind, **kw):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    rec = dict(t_utc=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), kind=kind, **kw)
    line = mask(json.dumps(rec, ensure_ascii=False))
    with open(LOG, "a") as f: f.write(line + "\n")
    print(line, flush=True)
def norm(s): return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s or ""))).strip().lower()

def load_env():
    d = {}
    for ln in ENV.read_text().splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln: continue
        k, v = ln.split("=", 1); d[k.strip()] = v.strip().strip('"').strip("'")
    return d
def accounts():
    e = load_env(); out = []
    for a in [x.strip() for x in e.get("ACCOUNTS", "").split(",") if x.strip()]:
        cid = e.get("ACCT_%s_CID" % a, ""); kind = e.get("ACCT_%s_KIND" % a, "IC").upper()
        if a.upper() in ("ULTIMA", "UM") or kind == "UM" or cid in ULTIMA_CID_DENY:
            out.append(dict(label=a, skip="ULTIMA_EXCLUDED")); continue
        if len(cid) != 32: out.append(dict(label=a, skip="NO_CID")); continue
        out.append(dict(label=a, cid=cid, kind=kind, vp_magic=e.get("ACCT_%s_MAGIC" % a) or e.get("VP_MAGIC", ""),
                        files=Path("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % cid)))
    return out
def crm_identity(cid):
    with sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        return db.execute("SELECT broker,broker_server,account_reference,status FROM apex_mt5_connections WHERE id=?", (cid,)).fetchone()
def read_rows(p, schema, cid, max_age=60):
    ln = p.read_text(errors="replace").replace("\r", "").split("\n")
    while ln and ln[-1] == "": ln.pop()
    if len(ln) < 5 or ln[0] != schema or ln[1] != cid or not ln[-1].startswith("END\t"): raise RuntimeError(schema + "_HEADER")
    age = now() - int(ln[2])
    if not -5 <= age <= max_age: raise RuntimeError(schema + "_STALE:%d" % age)
    return [x.split("\t") for x in ln[4:-1]]
def is_gold(sym): s = sym.upper(); return s.startswith("XAUUSD") or s.startswith("GOLD") or "XAU" in s

def gold_positions(a):
    """-> (closable VP-magic gold positions, other-magic gold positions that no close path can reach, notes)"""
    notes = []; closable = []; other = []
    vp = read_rows(a["files"] / "ABXVP_STATE_V1.txt", "ABXVP_STATE_V1", a["cid"])
    kv = {r[0]: r[1] for r in vp if len(r) == 2}
    if "ultima" in (kv.get("SERVER") or "").lower(): raise RuntimeError("ULTIMA_SERVER_REFUSED")
    notes.append("EA_ENABLED=%s KILLED=%s GUARD=%s" % (kv.get("ENABLED"), kv.get("KILLED"), kv.get("GUARD")))
    for r in vp:
        if r[0] == "POS" and len(r) >= 9 and is_gold(r[2]):
            closable.append(dict(ticket=r[1], sym=r[2], type=int(r[3]), vol=float(r[7]), profit=float(r[8]), magic="VP"))
    vp_t = {p["ticket"] for p in closable}
    ic = a["files"] / "ABXIC_TRADE_ACCOUNT_V1.txt"
    if ic.exists():
        try:
            for r in read_rows(ic, "ABXIC_TRADE_ACCOUNT_V1", a["cid"]):
                if r[0] == "POS" and len(r) >= 10 and is_gold(r[2]) and r[1] not in vp_t:
                    other.append(dict(ticket=r[1], sym=r[2], type=int(r[3]), vol=float(r[4]), profit=float(r[8]), magic=r[9]))
        except Exception as ex: notes.append("IC_ACCOUNT_FILE_%s" % ex)
    jm = a["files"] / "ABUTRON_JM_ACCOUNT_V1.txt"
    if jm.exists():
        try:
            k2 = {}
            for ln in jm.read_text(errors="replace").replace("\r", "").split("\n"):
                p = ln.split("\t")
                if len(p) == 2: k2[p[0]] = p[1]
            tot = int(k2.get("POSITIONS", "0"))
            vp_all = len([r for r in vp if r[0] == "POS"])
            if tot > vp_all: notes.append("JM_HAS_%d_POSITIONS_NOT_VISIBLE_TO_VP_PATH(other magics, symbols unknown)" % (tot - vp_all))
        except Exception as ex: notes.append("JM_ACCOUNT_FILE_%s" % ex)
    return closable, other, notes

def send_close(a, login, server, pos):
    rid = uuid.uuid4().hex; F = a["files"]; st = F.stat()
    body = "\r\n".join(["ABXVP_ORDER_REQ_V1", rid, a["cid"], login, server, "CLOSE", pos["sym"], "", "", "%.2f" % pos["vol"], "0.00", "0.00", "0.00",
                        str(pos["ticket"]), str(int(time.time()) + REQ_TTL), "0", "X", "END"]) + "\r\n"
    tmp = F / ("ABXVP_ORDER_TMP_" + rid + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh: fh.write(body); fh.flush(); os.fsync(fh.fileno())
    os.chown(tmp, st.st_uid, st.st_gid); os.replace(tmp, F / ("ABXVP_ORDER_REQ_V1_" + rid + ".txt"))
    dl = time.time() + ACK_WAIT
    while time.time() < dl:
        time.sleep(0.5); p = F / ("ABXVP_ORDER_ACK_V1_" + rid + ".txt")
        if p.exists():
            x = p.read_text(errors="replace").replace("\r", "").split("\n")
            if len(x) >= 10 and x[1] == rid: return dict(status=x[2], reason=x[3], retcode=x[4], deal=x[6], price=x[7])
    return dict(status="ACK_TIMEOUT")

def run_close(trigger, dry):
    total_closed = 0
    for a in accounts():
        if "skip" in a: jlog("account_skipped", account=a["label"], reason=a["skip"]); continue
        try:
            ident = crm_identity(a["cid"])
            if not ident: raise RuntimeError("CRM_ROW_MISSING")
            if "ultima" in (str(ident[0]) + str(ident[1])).lower(): jlog("account_skipped", account=a["label"], reason="ULTIMA_EXCLUDED"); continue
            login, server = str(ident[2]), str(ident[1])
            closed_t = set()
            for ps in range(1 if dry else PASSES):
                closable, other, notes = gold_positions(a)
                todo = [p for p in closable if p["ticket"] not in closed_t]
                if dry or ps == 0:
                    jlog("scan", account=a["label"], dry=dry, notes=notes, closable=[dict(ticket=p["ticket"], sym=p["sym"], vol=p["vol"], pl=p["profit"]) for p in closable],
                         unclosable_other_magic=[dict(ticket=p["ticket"], sym=p["sym"], vol=p["vol"], pl=p["profit"], magic=p["magic"]) for p in other])
                if dry or not todo: break
                for p in todo:
                    ack = send_close(a, login, server, p)
                    jlog("close", account=a["label"], ticket=p["ticket"], sym=p["sym"], vol=p["vol"], pl=p["profit"], trigger=trigger, ack=ack)
                    if ack.get("status") == "CLOSED": closed_t.add(p["ticket"]); total_closed += 1
                time.sleep(4)
        except Exception as ex: jlog("account_error", account=a["label"], error=type(ex).__name__ + ":" + str(ex)[:150])
    jlog("fire_done", trigger=trigger, dry=dry, closed=total_closed)

def matches(rec):
    if norm(rec.get("group")) != norm(TARGET_GROUP): return "WRONG_GROUP"
    if not PHRASE.search(norm(rec.get("text"))): return "NO_PHRASE"
    return None
def handle(rec, dry=False, state=None):
    why = matches(rec)
    if why: return why
    key = rec.get("wa_key") or "msg:%s" % rec.get("msg_id"); age = now() - float(rec.get("posted_ts") or 0)
    if age > MAX_AGE or age < -120: jlog("ignored", key=key, reason="STALE_OR_FUTURE", age_s=int(age)); return "STALE"
    if DISABLE.exists() and not dry: jlog("ignored", key=key, reason="DISABLED_FLAG"); return "DISABLED"
    if not dry:
        if key in state["fired"]: jlog("ignored", key=key, reason="DUPLICATE"); return "DUPLICATE"
        state["fired"].append(key); state["fired"] = state["fired"][-500:]; save_state(state)   # mark BEFORE closing: at most once per message
    jlog("fire", key=key, dry=dry, group=rec.get("group"), age_s=int(age), text=str(rec.get("text"))[:120])
    run_close("naardie:%s" % key, dry); return "FIRED"

def load_state():
    try: return json.loads(STATE.read_text())
    except Exception: return None
def save_state(s):
    STATE_DIR.mkdir(parents=True, exist_ok=True); os.chmod(STATE_DIR, 0o700)
    tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(s)); os.replace(tmp, STATE)
def watch():
    s = load_state()
    if s is None:
        s = dict(offset=MSGS.stat().st_size if MSGS.exists() else 0, fired=[]); save_state(s)
    jlog("watcher_started", offset=s["offset"], disabled=DISABLE.exists())
    while True:
        try:
            if MSGS.exists():
                size = MSGS.stat().st_size
                if size < s["offset"]: s["offset"] = 0
                if size > s["offset"]:
                    with open(MSGS, "rb") as f:
                        f.seek(s["offset"]); chunk = f.read(size - s["offset"])
                    end = chunk.rfind(b"\n")
                    if end >= 0:
                        s["offset"] += end + 1; save_state(s)
                        for ln in chunk[:end].decode("utf-8", "replace").split("\n"):
                            if not ln.strip(): continue
                            try: rec = json.loads(ln)
                            except Exception: continue
                            try: handle(rec, False, s)
                            except Exception as ex: jlog("handler_error", error=type(ex).__name__ + ":" + str(ex)[:150])
        except Exception as ex: jlog("loop_error", error=type(ex).__name__ + ":" + str(ex)[:150])
        time.sleep(1)

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "watch"
    if cmd == "watch": watch()
    elif cmd == "dry-run":   # feed a fake message through the real matching path; closes NOTHING
        txt = sys.argv[2] if len(sys.argv) > 2 else "If you are satisfied then you can close Gold IN profits"
        grp = sys.argv[3] if len(sys.argv) > 3 else TARGET_GROUP
        print("RESULT:", handle(dict(group=grp, text=txt, wa_key="DRYRUN/%s" % uuid.uuid4().hex, posted_ts=int(now()), msg_id="dry"), dry=True))
    elif cmd == "selftest":
        T = lambda g, t: matches(dict(group=g, text=t))
        print("target+phrase:", T(TARGET_GROUP, "If you are satisfied then you can close Gold IN profits"))
        print("spaced/case  :", T("naardie fx lf gold signals 2", "please  CLOSE\n GOLD   in   Profit"))
        print("other group  :", T("Some Other Group", "close gold in profits"))
        print("no phrase    :", T(TARGET_GROUP, "buy gold now"))
