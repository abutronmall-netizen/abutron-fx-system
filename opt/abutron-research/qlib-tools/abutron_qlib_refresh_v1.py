#!/usr/bin/python3
"""Isolated RD-Agent(Q)/Qlib broker data-pipeline activation.
FIXED code path only. Never runs generated factors/models or sends orders.
"""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from datetime import datetime,timezone

BASE=Path("/var/lib/abutron-quant-first/rdagent-qlib")
EXPORT=Path("/opt/abutron-research/qlib-tools/broker_ohlc_exporter_v1.py")
DUMP=Path("/opt/abutron-research/qlib-tools/qlib_dump_bin_pinned.py")
VALIDATE=Path("/opt/abutron-research/qlib-tools/qlib_validate_pinned.py")
IMAGE_ID_FILE=Path("/opt/abutron-research/qlib-tools/image-id.txt")
SCHEMA="abutron.apex.rdagent.qlib.isolated_handoff.v1"
def load_image():
 raw=IMAGE_ID_FILE.read_text().strip()
 if not re.fullmatch(r"sha256:[0-9a-f]{64}",raw):raise ValueError("UNVERIFIED_IMAGE_ID")
 got=subprocess.run(["/usr/bin/docker","image","inspect","--format","{{.Id}}",raw],
                    capture_output=True,text=True,timeout=8,check=True).stdout.strip()
 if got!=raw:raise ValueError("IMAGE_ID_MISMATCH")
 return raw
def guarded_csv_export(path):
 if EXPORT.is_symlink() or not EXPORT.is_file():raise ValueError("EXPORT_SOURCE_UNTRUSTED")
 spec=importlib.util.spec_from_file_location("abutron_qlib_trusted_export",str(EXPORT))
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 data=module.run(path)
 if data.get("symbols")!=29 or data.get("orders_enabled") is not False:
  raise ValueError("BROKER_COVERAGE_OR_AUTHORITY_MISMATCH")
 if len(list(path.glob("*.csv")))!=29:raise ValueError("CSV_UNIVERSE_UNVERIFIED")
 for p in path.iterdir():
  if p.is_symlink():raise ValueError("BAD_CSV_SYMLINK")
  if p.is_file():p.chmod(0o644)
 path.chmod(0o755)
 return data
def cmd(image,manifest_dir,output_dir,args):
 base=[
 "/usr/bin/docker","run","--rm","--pull=never",
 "--network=none","--read-only","--workdir=/tmp","--user","65534:65534",
 "--cpus=2","--memory=6g","--memory-swap=6g",
 "--pids-limit=64","--cap-drop=ALL",
 "--security-opt=no-new-privileges",
 "--tmpfs","/tmp:rw,nosuid,nodev,size=128m",
 "--env","HOME=/tmp","--env","XDG_CACHE_HOME=/tmp/cache",
 "--env","OPENBLAS_NUM_THREADS=2","--env","OMP_NUM_THREADS=2",
 "--mount",f"type=bind,source={manifest_dir},target=/research/in,readonly",
 "--mount",f"type=bind,source={output_dir},target=/research/out",
 "--mount",f"type=bind,source={DUMP},target=/research/dump.py,readonly",
 "--mount",f"type=bind,source={VALIDATE},target=/research/validate.py,readonly",
 image,*args]
 r=subprocess.run(base,capture_output=True,text=True,timeout=130,check=False)
 if r.returncode!=0:raise RuntimeError("SANDBOX_STEP_FAILED "+str(r.returncode)+" "+
                  (r.stderr or r.stdout)[-600:])
 return (r.stdout or "").strip()
def publish(path,data):
 path.parent.mkdir(exist_ok=True,parents=True)
 if path.is_symlink():raise ValueError("REPORT_SYMLINK")
 fd,temp=tempfile.mkstemp(dir=str(path.parent),prefix=".rdagent-qlib-")
 try:
  with os.fdopen(fd,"w") as f:
   json.dump(data,f,sort_keys=True,indent=2,allow_nan=False)
   f.flush();os.fsync(f.fileno())
  os.chmod(temp,0o640);os.replace(temp,path)
 finally:
  if os.path.exists(temp):os.unlink(temp)
def main():
 if BASE.is_symlink():raise ValueError("RESEARCH_ROOT_SYMLINK")
 BASE.mkdir(parents=True,exist_ok=True,mode=0o750)
 with (BASE/"refresh.lock").open("a") as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  image=load_image()
  stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
  run_dir=BASE/("run-"+stamp)
  run_dir.mkdir(mode=0o750)
  input_dir=run_dir/"csv"
  provider=run_dir/"provider"
  input_dir.mkdir(mode=0o755)
  provider.mkdir(mode=0o750)
  dataset=guarded_csv_export(input_dir)
  os.chown(provider,65534,65534)
  provider.chmod(0o750)
  cmd(image,input_dir,provider,[
    "/research/dump.py","dump_all","--data_path","/research/in",
    "--qlib_dir","/research/out","--freq","day",
    "--date_field_name","datetime","--symbol_field_name","instrument",
    "--include_fields","open,high,low,close"
  ])
  txt=cmd(image,input_dir,provider,["/research/validate.py"])
  proof=json.loads((provider/"verified.json").read_text())
  if proof["status"]!="QLIB_BROKER_DATA_PROVIDER_VERIFIED" or proof["broker_series"]!=29:
   raise ValueError("QLIB_PROVIDER_NOT_VERIFIED")
  if any(proof[k] is not False for k in (
    "orders_enabled","execution_authorized",
    "rdagent_fin_quant_autonomous_loop_enabled","model_approved_for_trading",
    "net_profitability_verified")):
   raise ValueError("RESEARCH_CODE_GAINED_TRADE_AUTHORITY")
  report={
    "schema":SCHEMA,"status":"ISOLATED_QLIB_NATIVE_BROKER_DATA_READY",
    "verified_at_utc":datetime.now(timezone.utc).isoformat(),
    "runtime_image_sha256":image,"dataset_series":dataset["symbols"],
    "deriv_series":dataset["deriv_series"],"fp_account_series":dataset["fp_account_series"],
    "provider_dir":str(provider),
    "qlib_check":proof,"orders_enabled":False,
    "rdagent_agent_loop_active":False,"strategy_promotion_eligible":False,
    "broker_cost_adjusted_edge_verified":False,
    "production_order_router_modified":False,"position_or_risk_modified":False
  }
  publish(BASE/"latest.json",report)
  print(json.dumps({"status":report["status"],"series":report["dataset_series"],
    "qlib_rows":proof["qlib_v75_query_rows"],"image":image[:22],
    "orders_enabled":False,"rdagent_agent_loop_active":False},sort_keys=True))
if __name__=="__main__":
 main()
