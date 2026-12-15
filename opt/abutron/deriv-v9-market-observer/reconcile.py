"""Match account-bound native deal IDs and HMAC-signed protections even on a risk hold."""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from abutron import db
from abutron.agent.production_deriv_demo import CRM_DB, resolve_crm_demo_connection, _account_paths
from abutron.reconciliation.native_crm_6207 import reconcile_engine_receipts, _source
suffix=sys.argv[1]
assert suffix in ("6207","7593","9244")
cid=resolve_crm_demo_connection(suffix)
paths=_account_paths(suffix)
with sqlite3.connect("file:"+CRM_DB+"?mode=ro",uri=True) as crm:
    login,server=crm.execute("SELECT account_reference,broker_server FROM apex_mt5_connections WHERE id=?",(cid,)).fetchone()
root=Path(paths["data_root"])
snapshot=root/"deriv-native-market.json"
j=json.loads(_source(snapshot))
if (snapshot.stat().st_uid or j["schema"]!=1 or j["connection_id"]!=cid or not j["connected"] or
        j["login"]!=int(login) or j["server"]!=server or not -1<=time.time()-j["sample_epoch"]<=30):
    raise ValueError("BROKER_DEAL_SOURCE_BINDING_OR_FRESHNESS_INVALID")
if not any(r["execution_state"]=="ACK" and r.get("reconciled_state")!="PROTECTED"
           for r in db.engine_db.list_receipts(cid,limit=500)):
    sys.exit(0)
r=reconcile_engine_receipts(engine_db=db.engine_db,crm_db=CRM_DB,cid=cid,login=int(login),server=server,
    files_dir=str(paths["qa_root"]/"terminal/MQL5/Files"),tick_sizes={s:v["tick_size"] for s,v in j["instruments"].items()},
    native_deals=tuple(j.get("recent_agentic_deals",[])))
print("DEMO",suffix,r)
