#!/usr/bin/python3
"""One-account FP DEMO 0512 PR41 controlled promotion with fail-closed rollback.

Only replaces the root-owned FP0512 restager, then restarts that single DEMO
worker. The existing restager installs the signed EX5 and its existing approved
chart profiles at startup. No CRM, risk policy, source history or LIVE action.
"""
from __future__ import annotations
import datetime as dt
import hashlib,json,os,sqlite3,stat,subprocess,sys,time
from pathlib import Path

CID="35b81a287b6a030f2f46ff426b135e6c"
UNIT=f"abutron-client-mt5-{CID}.service"
WORKER=Path("/opt/apex-client-mt5/worker_feed_v8_fp_handoff.py")
NEW=Path("/usr/local/lib/abutron-fp0512-issue39-native-immutable-v118/worker_feed_v8_fp_handoff.py.candidate")
RELEASE=Path("/usr/local/lib/abutron-fp0512-issue39-native-immutable-v118/AbutronFPNativeOrderBridgeV101.ex5")
BACKUP=Path("/var/backups/abutron-fp0512-issue39-promotion-20261119T113059Z")
OLD=BACKUP/"worker-feed.before.py"
OLD_SHA="74f4f26ad6f4c1be33ea73ccad6340caa8888c<num>f<num>f70236ac5"
NEW_WORKER_SHA="<num>b7e517d0edda7d7e48768a68489d3374b77f9b7a87af7bb61dd2fd600"
OLD_EX5_SHA="998e112c3682e503efe45ed870e3d662c1b7ccf2b4c69b121bc3d870cccdcacf"
NEW_EX5_SHA="cd2d30714beea560f128b<num>b34b2c57eaa937e8abb3723d656e03b3693"
CHART_SHA="909c9ad70f9bddace<num>d6d9e9fae2b9bde96225c52054080533012a0c6"
ROOT=Path("/var/lib/private/abutron-client-mt5-"+CID)
TERMINAL=ROOT/"terminal"
EX5=TERMINAL/"MQL5/Experts/ABUTRON/AbutronFPNativeOrderBridgeV101.ex5"
CHART=TERMINAL/"MQL5/Profiles/Charts/Default/chart01.chr"
HEALTH=ROOT/"worker-health.json"
HISTORY=Path("/var/lib/apex-signup/fp-native-history/"+CID+".json")
NATIVE=TERMINAL/"MQL5/Files"
STATUS=BACKUP/"promotion-status.json"
PORTFOLIO=Path("/var/lib/abutron-v4-broker-crm-supervisor-6207/customer-wide-risk-evidence.json")
DEPS=Path("/usr/local/lib/abutron-fp0512-issue39-native-immutable-v118/dependents-promotion-manifest.json")
MANAGER=Path("/opt/apex-client-mt5/manager.py")
MANAGER_SHA="2a73e45a97b6ef51773af1dede7fcb750d535d14c1f72ea089f270691becc69b"
RECOVERY_TIMER="abutron-fp0512-demo-sealed-session-recovery.timer"

def sha(p):
    st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
        raise RuntimeError("UNTRUSTED_REGULAR_PATH_"+p.name)
    return hashlib.sha256(p.read_bytes()).hexdigest()

def write_status(state,**fields):
    d={"schema":"abutron.fp0512.issue39.demo_promotion.verified.v1",
      "utc":dt.datetime.now(dt.timezone.utc).isoformat(),
      "account_masked":"••••0512","environment":"DEMO",
      "status":state,"source_head":"5d05f62e70945fb83247a6d4f2c0f6d99aa8f848",
      "production_rollback_backup":str(BACKUP),
      "risk_cap_modified":False,"crm_modified":False,"live_modified":False,
      "worker_expected_sha256":NEW_WORKER_SHA,"new_ex5_sha256":NEW_EX5_SHA,
      "original_ex5_sha256":OLD_EX5_SHA,**fields}
    tmp=BACKUP/(".promotion-"+str(os.getpid())+".tmp")
    fd=os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w") as f:
        json.dump(d,f,sort_keys=True,indent=2);f.write("\n");f.flush();os.fsync(f.fileno())
    os.replace(tmp,STATUS)

def atomic_install(source,target,expected,mode=0o755):
    if sha(source)!=expected:raise RuntimeError("INSTALL_SOURCE_DIGEST_INVALID_"+source.name)
    dst=target.parent/(".promotion-"+str(os.getpid()))
    if dst.exists():raise RuntimeError("PROMOTION_TMP_PATH_ALREADY_PRESENT")
    fd=os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(source.read_bytes());f.flush();os.fsync(f.fileno())
        assert sha(dst)==expected
        if target.is_symlink() or not target.is_file():
            raise RuntimeError("TARGET_IS_NOT_SAFE_REGULAR")
        os.replace(dst,target)
        assert sha(target)==expected
        dirfd=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(dirfd)
        finally:os.close(dirfd)
    finally:
        if dst.exists():dst.unlink()

def unit_state():
    return subprocess.run(["systemctl","is-active",UNIT],
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=8).stdout.strip()

def systemctl(command):
    subprocess.run(["systemctl",command,UNIT],
      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=110,check=True)

def load_deps():
    data=json.loads(DEPS.read_text())
    if data.get("schema")!="abutron.fp0512.issue39.scoped_consumer_pins.v1":
        raise RuntimeError("DEPENDENCY_STAGING_SCHEMA_INVALID")
    return data["consumers"]

def validate_deps(state):
    for key,files in load_deps().items():
        if sha(Path(files["backup"]))!=files["old_sha256"]:
            raise RuntimeError("DEPENDENCY_ROLLBACK_SHA_INVALID_"+key)
        if sha(Path(files["candidate"]))!=files["new_sha256"]:
            raise RuntimeError("DEPENDENCY_CANDIDATE_SHA_INVALID_"+key)
        if sha(Path(files["current"]))!=files[state+"_sha256"]:
            raise RuntimeError("DEPENDENCY_LIVE_SHA_MISMATCH_"+key)

def install_deps(state):
    for key,files in load_deps().items():
        src=Path(files["candidate"] if state=="new" else files["backup"])
        expected=files["new_sha256"] if state=="new" else files["old_sha256"]
        atomic_install(src,Path(files["current"]),expected,0o755)

def launch_worker():
    # These workers are transient systemd-run units, NOT persistent units.
    # Never use 'systemctl start' after a stop; it cannot create the unit.
    if sha(MANAGER)!=MANAGER_SHA:raise RuntimeError("MANAGER_SOURCE_PIN_MISMATCH")
    import importlib.util
    spec=importlib.util.spec_from_file_location("abutron_verified_fp_manager",str(MANAGER))
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj)
    if obj.service_active(CID):raise RuntimeError("REFUSE_DUPLICATE_FP0512_BROKER_SESSION")
    if not obj.sealed_available(CID):raise RuntimeError("SEALED_FP_DEMO_CREDENTIAL_MISSING")
    obj.launch_worker(CID,"FP Markets","DEMO",obj.sealed_path(CID))

def timer(name,operation):
    subprocess.run(["systemctl",operation,name],check=True,timeout=25,
         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def preflight():
    assert os.geteuid()==0
    validate_deps("old")
    if sha(MANAGER)!=MANAGER_SHA:raise RuntimeError("EXACT_MANAGER_SHA_INVALID")
    if sha(WORKER)!=OLD_SHA or sha(OLD)!=OLD_SHA:
        raise RuntimeError("ORIGINAL_RESTAGER_SHA_NOT_BASELINE")
    if sha(NEW)!=NEW_WORKER_SHA or sha(RELEASE)!=NEW_EX5_SHA:
        raise RuntimeError("NEW_SOURCE_OR_BINARY_NOT_VERIFIED")
    if sha(EX5)!=OLD_EX5_SHA or sha(CHART)!=CHART_SHA:
        raise RuntimeError("CURRENT_PRODUCTION_EX5_OR_CHART_CHANGED")
    if sha(BACKUP/"production-ex5.before")!=OLD_EX5_SHA or sha(BACKUP/"chart01.before")!=CHART_SHA:
        raise RuntimeError("ROLLBACK_PRIMARY_BACKUP_SHA_INVALID")
    if unit_state()!="active":
        raise RuntimeError("DEMOWORKER_NOT_CURRENTLY_ACTIVE")
    source=json.loads(HEALTH.read_text())
    if (source.get("broker")!="FP Markets" or source.get("mode")!="DEMO"
       or source.get("server")!="FPMarketsSC-Demo"
       or source.get("status")!="CONNECTED" or source.get("heartbeat_fresh") is not True
       or time.time()-HEALTH.stat().st_mtime>45):
        raise RuntimeError("FRESH_BROKER_ACCOUNT_IDENTITY_NOT_ATTESTED")
    h=json.loads(HISTORY.read_text())
    if (h.get("history_verified_from_mt5") is not True
        or h.get("environment")!="DEMO"
        or h.get("broker")!="FP Markets"
        or h.get("open_positions_count")!=0
        or h.get("pending_orders_count")!=0
        or time.time()-HISTORY.stat().st_mtime>45):
        raise RuntimeError("DEMO_HISTORY_NOT_FRESH_OR_PENDING_OPEN_POSITIONS")
    risk=json.loads(PORTFOLIO.read_text())
    if (risk.get("linked_accounts")!=8 or risk.get("native_position_sets_verified")!=8
        or risk.get("unknown_connected_position_sets")!=0
        or risk.get("native_current_open_stop_risk_usd")!=0):
        raise RuntimeError("CURRENT_OWNER_POSITIONS_OR_NATIVE_RISK_UNVERIFIED")
    if (NATIVE/"ABUTRON_FP/APEX_FP_NATIVE_ORDER_V1.req").exists():
        raise RuntimeError("CURRENT_NATIVE_PENDING_REQUEST_EXISTS")
    with sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro",uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        rows=db.execute("""SELECT x.environment,x.broker,t.desired_enabled,t.effective_enabled
            FROM apex_mt5_connections x JOIN apex_trade_controls t ON t.connection_id=x.id
            WHERE x.id=?""",(CID,)).fetchall()
        live=db.execute("""SELECT count(*) FROM apex_mt5_connections x JOIN apex_trade_controls t
            ON t.connection_id=x.id WHERE x.environment='LIVE' and t.effective_enabled=1""").fetchone()[0]
    if len(rows)!=1 or rows[0]!=("DEMO","FP Markets",1,1) or live!=0:
        raise RuntimeError("CRM_IDENTITY_FLAGS_OR_LIVE_NOT_EXPECTED")
    return True

def verify_connected_after(started,timeout=170):
    deadline=time.monotonic()+timeout
    last="BOOTING"
    while time.monotonic()<deadline:
        if unit_state()!="active":
            last="SERVICE_NOT_ACTIVE"
            time.sleep(4)
            continue
        try:
            if sha(EX5)!=NEW_EX5_SHA: last="NEW_NATIVE_EX5_NOT_STAGED";time.sleep(4);continue
            if sha(CHART)!=CHART_SHA:last="ORIGINAL_ACCOUNT_CHART_CHANGED";time.sleep(4);continue
            state=json.loads(HEALTH.read_text())
            if (HEALTH.stat().st_mtime < started or state.get("status")!="CONNECTED"
                or state.get("server")!="FPMarketsSC-Demo" or state.get("mode")!="DEMO"
                or not state.get("heartbeat_fresh")):
                last="BROKER_WORKER_NOT_CONNECTED";time.sleep(4);continue
            files=NATIVE
            readiness=list(files.glob("ABUTRON_FP_BRIDGE_READY_V2_*.txt"))
            latest=[f for f in readiness if f.stat().st_mtime>=started-5]
            if not latest: last="FRESH_NATIVE_READINESS_PENDING";time.sleep(4);continue
            rows=latest[-1].read_text(encoding="utf-8-sig").splitlines()
            if len(rows)!=11 or rows[0]!="FP_NATIVE_BRIDGE_READY_V2":
                last="NATIVE_READINESS_INCOMPLETE";time.sleep(4);continue
            if rows[-1] not in ("1","0"):
                last="UNKNOWN_NATIVE_ORDER_INPUT";time.sleep(4);continue
            # Chart01 input was intentionally preserved, never toggled.
            if rows[-1]!="1":
                last="PREEXISTING_NATIVE_DEMO_INPUT_CHANGED";time.sleep(4);continue
            events=list((files/"ABUTRON_FP/evidence_events").glob("*.txt"))
            verified=0
            for f in events:
                if f.is_symlink() or f.stat().st_size>10000:continue
                l=f.read_text(encoding="utf-8-sig").splitlines()
                if len(l)==19 and l[0]=="APEX_FP_BROKER_POSITION_V1" and l[4]=="FPMarketsSC-Demo":
                    verified+=1
            # The production worker legitimately has no original historical
            # ACK receipts immediately after a profile recreation. New binary
            # and broker readiness prove attachment; only a future native ACK
            # can create a new immutable event. Do not fabricate one here.
            return {"native_event_files_observed":verified,
               "ready_demo_orders_input_preserved":True,
               "no_crm_or_live_change":True}
        except (OSError,ValueError,TypeError,KeyError,UnicodeError):
            last="NATIVE_PROOF_READ_FAILED"
        time.sleep(4)
    raise RuntimeError("PROMOTION_HEALTH_PROOF_TIMEOUT_"+last)

def rollback(reason):
    print("ROLLBACK_REASON",reason,flush=True)
    try:
        systemctl("stop")
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
        print("ROLLBACK_STOP_ERROR_NEEDS_MANUAL_REVIEW",flush=True)
    install_deps("old")
    atomic_install(OLD,WORKER,OLD_SHA)
    # Keep native broker data and chart profile; old restager restores pinned
    # binary + approved charts when this DEMO worker starts.
    launch_worker()
    deadline=time.monotonic()+135
    while time.monotonic()<deadline:
        try:
            if (unit_state()=="active" and sha(EX5)==OLD_EX5_SHA and
                json.loads(HEALTH.read_text()).get("status")=="CONNECTED"):
                write_status("ROLLED_BACK_VERIFIED",
                    rollback_reason=reason,
                    production_ex5_sha256=OLD_EX5_SHA)
                print("ROLLBACK_VERIFIED_OLD_EX5_AND_CONNECTED",flush=True)
                return
        except (ValueError,OSError,TypeError):
            pass
        time.sleep(4)
    write_status("ROLLBACK_RESTAGER_RESTORED_CONNECTION_PENDING",rollback_reason=reason)
    raise RuntimeError("ROLLBACK_NOT_YET_CONFIRMED")

def run():
    if sys.argv[1:] not in (["--dry-run"],["--promote"],["--rollback"]):
        raise SystemExit("Usage: --dry-run | --promote | --rollback")
    action=sys.argv[1]
    if action=="--rollback":
        rollback("EXPLICIT_ROLLBACK_REQUEST")
        return
    preflight()
    write_status("PRECHECK_PASSED_UNMODIFIED")
    print("PRECHECK_PASSED_DERIV_LIVE_UNTOUCHED",flush=True)
    if action=="--dry-run":
        return
    started_change=False
    recovery_was_active=subprocess.run(["systemctl","is-active","--quiet",RECOVERY_TIMER],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8).returncode==0
    if recovery_was_active:
        timer(RECOVERY_TIMER,"stop")
    try:
        print("STOPPING_SINGLE_FP_DEMO_0512_WORKER_FOR_PINNED_RELEASE",flush=True)
        systemctl("stop")
        started_change=True
        print("WORKER_STOPPED_INSTALLING_SHA_PINNED_RESTAGER",flush=True)
        install_deps("new")
        atomic_install(NEW,WORKER,NEW_WORKER_SHA)
        assert sha(WORKER)==NEW_WORKER_SHA
        print("PINNED_RESTAGER_INSTALLED_RESTARTING_SINGLE_DEMO_WORKER",flush=True)
        t0=time.time()
        launch_worker()
        proof=verify_connected_after(t0)
        assert sha(EX5)==NEW_EX5_SHA and sha(CHART)==CHART_SHA
        validate_deps("new")
        # Independently rerun existing read-only reconciliation then exact
        # activation ACK. Neither script may invent a broker order.
        for unitname in ("fp-native-reconcile-readonly.service",
                         "fp-demo-native-activation-ack.service"):
            subprocess.run(["systemctl","start",unitname],timeout=35,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        end=time.monotonic()+245
        crm_status=None
        while time.monotonic()<end:
            with sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro",uri=True) as db:
                db.execute("PRAGMA query_only=ON")
                crm_status=db.execute("""SELECT a.status,t.desired_enabled,t.effective_enabled,t.last_error
                    FROM apex_mt5_connections a JOIN apex_trade_controls t ON t.connection_id=a.id
                    WHERE a.id=?""",(CID,)).fetchone()
            if crm_status is not None and crm_status[:3]==("CONNECTED",1,1):
                break
            time.sleep(4)
        if not crm_status or crm_status[:3]!=("CONNECTED",1,1):
            raise RuntimeError("BROKER_RECONNECTED_BUT_CRM_NATIVE_RECERTIFICATION_PENDING")
        write_status("PROMOTED_SHA_AND_NATIVE_BROKER_PROOF_VERIFIED",
            production_ex5_sha256=NEW_EX5_SHA,**proof,
            owner_historical_risk_certified=False,
            new_broker_order_lifecycle_certified=False,
            actual_broker_orders_sent_by_this_promotion=0)
        print("PROMOTION_VERIFIED_NEW_EX5_DEMO_CONNECTION_AND_CRM",proof,flush=True)
    except BaseException as exc:
        if started_change:
            rollback(type(exc).__name__+":"+str(exc)[:140])
        raise
    finally:
        if recovery_was_active:
            timer(RECOVERY_TIMER,"start")

if __name__=="__main__":
    run()
