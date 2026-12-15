#!/usr/bin/python3
"""ABUTRON isolated Qlib binary data-integrity smoke test. NEVER authorizes orders."""
import hashlib
import json
from pathlib import Path
import qlib
from qlib.data import D

home=Path("/research/in")
binary=Path("/research/out")
m=json.loads((home/"manifest.json").read_text())
assert m["schema"]=="abutron.apex.rdagent.qlib.daily_ohlc_handoff.v1"
assert m["symbols"]==29
assert m["orders_enabled"] is False
assert m["RD_Agent_autonomous_factor_discovery_enabled"] is False
assert not m["Qlib_binary_provider_created"]
for row in m["source_trajectories"]:
    p=home/(row["instrument"]+".csv")
    assert p.is_file() and p.stat().st_size>100
    assert hashlib.sha256(p.read_bytes()).hexdigest()==row["sha256"], row["instrument"]
qlib.init(provider_uri=str(binary),region="us")
symbols=sorted(D.list_instruments(D.instruments(market="all"),freq="day",as_list=True))
assert len(symbols)==29, len(symbols)
assert "DERIV_V75" in symbols
sample=D.features(["DERIV_V75"],["$open","$high","$low","$close"],start_time="2026-10-01",end_time="2026-11-05",freq="day")
assert len(sample)>=30,len(sample)
assert sample.notnull().all().all()
assert (sample["$high"]>=sample[["$open","$close"]].max(axis=1)).all()
assert (sample["$low"]<=sample[["$open","$close"]].min(axis=1)).all()
proof={
    "schema":"abutron.rdagent.qlib.sandbox.provider_verified.v1",
    "status":"QLIB_BROKER_DATA_PROVIDER_VERIFIED",
    "qlib_version":qlib.__version__,
    "broker_series":len(symbols),
    "deriv_m5_execution_enabled":False,
    "rdagent_source_import_enabled":True,
    "rdagent_fin_quant_autonomous_loop_enabled":False,
    "model_approved_for_trading":False,
    "orders_enabled":False,
    "execution_authorized":False,
    "qlib_v75_query_rows":len(sample),
    "provider_contains_only_price_fields":True,
    "net_profitability_verified":False,
    "broker_costs_verified":False,
    "fp_duplicate_feeds_not_independent_samples":True,
}
f=binary/"verified.json"
f.write_text(json.dumps(proof,sort_keys=True,indent=2))
print(json.dumps(proof,sort_keys=True))
