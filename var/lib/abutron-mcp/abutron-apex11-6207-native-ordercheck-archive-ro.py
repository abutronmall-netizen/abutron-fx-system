#!/usr/bin/python3
"""Archive independently verified real MQL5 DEMO 6207 no-send OrderCheck receipts.

Historical evidence ONLY. It is NEVER current order authorization and never
changes the EA, terminal, orders, activation, CRM, or risk gate.
"""
from __future__ import annotations
import datetime as dt
import hashlib
import importlib.util
import json
import os
import stat
import tempfile
import time
from pathlib import Path

AUDIT_MODULE = Path("/var/lib/abutron-mcp/abutron-apex11-6207-native-ordercheck-audit-ro.py")
DRAFT = Path("/var/lib/abutron-apex11-6207/exact-order-draft-latest.json")
NATIVE = Path("/var/lib/private/abutron-client-mt5-d6fc2524ec373b8d1bc278a8be3ec635/terminal/MQL5/Files/ABUTRON/execution-audit")
HEALTH = Path("/var/lib/private/abutron-client-mt5-d6fc2524ec373b8d1bc278a8be3ec635/worker-health.json")
ARCHIVE = Path("/var/lib/abutron-apex11-6207/native-check-archive")
LATEST = ARCHIVE/"latest.json"
SCHEMA = "abutron.apex11.6207.independent_original_ordercheck_archive.readonly.v1"
MAX_ORIGINAL_AGE = 900

spec=importlib.util.spec_from_file_location("native_check_audit_readonly",str(AUDIT_MODULE))
if spec is None or spec.loader is None: raise RuntimeError("NATIVE_AUDIT_MODULE_UNAVAILABLE")
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def trusted_dir(p:Path):
    if p.is_symlink():raise RuntimeError("OUTPUT_SYMLINK_DENIED")
    p.mkdir(mode=0o700,parents=True,exist_ok=True)
    st=p.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode&0o077:
        raise RuntimeError("UNTRUSTED_OUTPUT_DIR")


def create_immutable(path:Path, data:bytes) -> bool:
    if path.exists():
        existing,st=read_archived(path,len(data)+100)
        if existing!=data: raise RuntimeError("ORIGINAL_ARCHIVE_IMMUTABILITY_VIOLATION")
        return False
    tmp=path.with_name("."+path.name+"-"+str(os.getpid()))
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        try:
            os.link(tmp,path,follow_symlinks=False)
        except FileExistsError:
            return create_immutable(path,data)
        dfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try: os.fsync(dfd)
        finally:os.close(dfd)
    finally:
        tmp.unlink(missing_ok=True)
    return True


def read_archived(p:Path,limit=5000):
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=0 or st.st_mode&0o077 or not 1<st.st_size<=limit:
            raise RuntimeError("UNTRUSTED_ARCHIVED_FILE")
        raw=os.read(fd,limit+1)
        if len(raw)!=st.st_size:raise RuntimeError("ARCHIVED_FILE_CHANGED")
        return raw,st
    finally:
        os.close(fd)


def proof_at_receipt_time(lines,draft,now):
    if len(lines)!=24 or not lines[12].isdigit():
        return "UNVERIFIED_NATIVE_RECEIPT_SCHEMA"
    stamp=int(lines[12])
    if not 0<=now-stamp<=MAX_ORIGINAL_AGE:
        return "UNVERIFIED_ORIGINAL_RECEIPT_STALE_OR_FUTURE"
    if stamp < int(draft["source_bar_closed_utc"])-2 or stamp > int(draft["expires_utc"])+2:
        return "UNVERIFIED_RECEIPT_OUTSIDE_SIGNAL_BAR"
    # Use original issuance time to prove a historical event. This
    # must NEVER be reused as fresh OrderCheck for the present moment.
    return audit.verify_receipt(lines,draft,lines[1],stamp)


def verify_and_archive(now=None):
    now=time.time() if now is None else float(now)
    audit.verify_native_ea_pin()
    trusted_dir(ARCHIVE)
    worker=json.loads(audit.safe_read(HEALTH,audit.STATE.stat().st_uid,size=30000,max_age=25))
    if (worker.get("status")!="CONNECTED" or worker.get("id")!=audit.CID
        or worker.get("mode")!="DEMO" or worker.get("server")!="Deriv-Demo"
        or worker.get("heartbeat_fresh") is not True):
        raise RuntimeError("CURRENT_DEMO_WORKER_NOT_VERIFIED")
    draft_doc=json.loads(audit.safe_read(DRAFT,0,size=30000,max_age=80))
    if (draft_doc.get("schema")!="abutron.apex11.6207.order_draft_inspection.ro.v1"
        or draft_doc.get("state")!="DRAFT_ONLY_NO_BROKER_ORDER_CHECK_OR_EXECUTION_AUTHORITY"
        or draft_doc.get("orders_submitted")!=0):
        raise RuntimeError("CURRENT_APEX_DRAFT_UNTRUSTED")
    out={
        "schema":SCHEMA,
        "checked_utc":dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat(),
        "status":"NO_MATCHING_NATIVE_RECEIPT",
        "account_masked":"••••6207",
        "broker":"Deriv",
        "environment":"DEMO",
        "no_send_preflight_only":True,
        "current_new_order_authorized":False,
        "broker_deal_verified":False,
        "broker_sl_tp_execution_verified":False,
        "one_lot_contract_sizing_certified":False,
        "live_modified":False,
        "crm_modified":False,
        "orders_submitted_by_archive":0,
        "verified_receipts":[],
        "unverified_reason_codes":[],
    }
    for d in draft_doc.get("drafts",[]):
        key=d.get("signal_id","")
        if not isinstance(key,str) or not audit.HEX64.fullmatch(key):
            continue
        source=NATIVE/("apex11-check-"+key+".txt")
        if not source.is_file():
            continue
        try:
            raw=audit.safe_read(source,audit.STATE.stat().st_uid,size=4000,max_age=MAX_ORIGINAL_AGE)
            st=source.stat()
            lines=raw.decode("utf-8-sig").splitlines()
            # The receipt must have been written at its claimed native time.
            if len(lines)!=24 or not lines[12].isdigit() or abs(st.st_mtime-int(lines[12]))>20:
                raise ValueError("NATIVE_FILE_TIMESTAMP_DOES_NOT_MATCH_RECEIPT")
            if lines[1] != worker.get("nonce"):
                raise ValueError("NATIVE_RECEIPT_WORKER_NONCE_NOT_CURRENT")
            reason=proof_at_receipt_time(lines,d,now)
            if reason!="NATIVE_EXACT_ORDERCHECK_PROVEN_NO_SEND":
                raise ValueError(reason)
            rawsha=sha(raw)
            filename=key+"."+rawsha
            original=ARCHIVE/(filename+".original-mt5.txt")
            metadata=ARCHIVE/(filename+".verified.json")
            evidence={
                "schema":"abutron.apex11.6207.verified_original_no_send_ordercheck.v1",
                "account_masked":"••••6207",
                "broker":"Deriv",
                "environment":"DEMO",
                "symbol":d["symbol"],
                "direction":d["side"],
                "signal_key_sha256":sha(key.encode()),
                "source_decision_sha256":sha(d["source_decision_id"].encode()),
                "original_native_receipt_sha256":rawsha,
                "original_native_receipt_utc":dt.datetime.fromtimestamp(int(lines[12]),dt.timezone.utc).isoformat(),
                "source_bar_closed_utc":dt.datetime.fromtimestamp(int(d["source_bar_closed_utc"]),dt.timezone.utc).isoformat(),
                "native_preflight_status":"NATIVE_EXACT_ORDERCHECK_PROVEN_NO_SEND",
                "original_native_status":lines[13],
                "original_native_provenance":lines[14],
                "native_order_calc_profit_for_actual_lots_verified":True,
                "one_lot_contract_sizing_certified":False,
                "pinned_native_ea_sha256":audit.EXPECTED_SHA,
                "historical_only":True,
                "current_order_authority":False,
                "native_order_sent":False,
                "broker_fill_certified":False,
                "trailing_modification_certified":False,
            }
            meta_raw=(json.dumps(evidence,sort_keys=True,separators=(",",":"))+"\n").encode()
            a=create_immutable(original,raw)
            b=create_immutable(metadata,meta_raw)
            out["verified_receipts"].append({"symbol":d["symbol"],"direction":d["side"],"native_receipt_sha256":rawsha,"native_receipt_timestamp":evidence["original_native_receipt_utc"],"newly_preserved":a or b})
        except (OSError,ValueError,RuntimeError,UnicodeError,KeyError,TypeError) as exc:
            out["unverified_reason_codes"].append({"symbol":d.get("symbol"),"reason":str(exc)[:95] if isinstance(exc,(RuntimeError,ValueError)) else type(exc).__name__})
    out["historical_original_preflight_receipts_preserved_total"]=len(list(ARCHIVE.glob("*.original-mt5.txt")))
    if out["verified_receipts"]:
        out["status"]="ORIGINAL_NATIVE_ORDERCHECK_ARCHIVED_HISTORICAL_NO_SEND"
    # Latest is a monitoring summary, NOT permission/contract certification.
    fd,tmp=tempfile.mkstemp(prefix=".ordercheck-",dir=ARCHIVE)
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,"w") as f:
            json.dump(out,f,sort_keys=True,separators=(",",":"))
            f.write("\n");f.flush();os.fsync(f.fileno())
        os.replace(tmp,LATEST)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    print("NATIVE_NO_SEND_ARCHIVE",out["status"],"verified",len(out["verified_receipts"]),"orders",0)
    return out


if __name__=="__main__":
    verify_and_archive()
