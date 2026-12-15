import importlib.util, sqlite3, sys, time, tempfile, os
from pathlib import Path
sys.path[:0] = ["/opt/apex-client-portal", "/opt/apex-signup"]
spec = importlib.util.spec_from_file_location("mgr", "/opt/abutron-v9-native-runtime/mt5_session_manager.py")
mgr = importlib.util.module_from_spec(spec); spec.loader.exec_module(mgr)

JM = mgr.JM_CID
ULT = mgr.ULTIMA_CID
OWNER = mgr.ULTIMA_OWNER
OTHER = "0"*32

SCHEMA = """
CREATE TABLE apex_mt5_connections(id TEXT PRIMARY KEY, account_id TEXT NOT NULL, broker TEXT NOT NULL, environment TEXT NOT NULL,
 account_reference TEXT NOT NULL, broker_server TEXT NOT NULL, status TEXT NOT NULL, broker_verified_at INTEGER, worker_binding TEXT,
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE apex_trade_controls(connection_id TEXT PRIMARY KEY, desired_enabled INTEGER NOT NULL DEFAULT 0,
 effective_enabled INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL, last_error TEXT);
CREATE TABLE apex_trade_control_audit(id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, connection_id TEXT NOT NULL,
 requested_enabled INTEGER NOT NULL, outcome TEXT NOT NULL, occurred_at INTEGER NOT NULL);
CREATE TABLE apex_mt5_connection_events(id INTEGER PRIMARY KEY AUTOINCREMENT, connection_id TEXT NOT NULL, account_id TEXT NOT NULL,
 event TEXT NOT NULL, occurred_at INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT '');
"""

def make(cid=JM, owner=OWNER, broker="JustMarkets", env="LIVE", server="JustMarkets-LIVE7", status="CONNECTED",
         verified=True, binding=None, des=1, eff=0, err="MT5_WORKER_NOT_RUNNING", paused_age=60):
    now = int(time.time())
    c = sqlite3.connect(":memory:", isolation_level=None)
    c.executescript(SCHEMA)
    if binding is None: binding = mgr.unit(cid)
    c.execute("INSERT INTO apex_mt5_connections VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (cid, owner, broker, env, "ref", server, status, now if verified else None, binding, now, now))
    c.execute("INSERT INTO apex_trade_controls VALUES(?,?,?,?,?)", (cid, des, eff, now - paused_age, err))
    return c

def ctl(c, cid=JM):
    return c.execute("SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?", (cid,)).fetchone()

def audits(c, cid=JM):
    return [r[0] for r in c.execute("SELECT outcome FROM apex_trade_control_audit WHERE connection_id=? ORDER BY id", (cid,))]

def run(c, cid=JM, owner=OWNER, broker="JustMarkets", server="JustMarkets-LIVE7"):
    mgr._jm_auto_resume(c, cid, owner, broker, server, int(time.time()))

import pytest

@pytest.fixture(autouse=True)
def no_kill(tmp_path, monkeypatch):
    monkeypatch.setattr(mgr, "JM_COPIER_KILL", tmp_path / "tg-copier-JM.kill")

def test_resume_after_worker_restart():
    c = make(err="MT5_WORKER_NOT_RUNNING"); run(c)
    assert ctl(c) == (1, 1)
    assert "JM_SWITCH_ON_COPIER_SMC" in audits(c)
    assert "JM_AUTO_RESUME_AFTER_WORKER_RESTART_OR_HEARTBEAT_PAUSE" in audits(c)
    assert c.execute("SELECT COUNT(*) FROM apex_mt5_connection_events WHERE event='JM_AUTO_RESUME'").fetchone()[0] == 1

def test_resume_after_heartbeat_pause():
    c = make(err="BROKER_HEARTBEAT_TEMPORARILY_MISSING"); run(c)
    assert ctl(c) == (1, 1)

def test_no_resume_desired_off():
    c = make(des=0, eff=0); run(c)
    assert ctl(c) == (0, 0) and audits(c) == []

def test_no_change_when_already_effective():
    c = make(eff=1, err=None); run(c)
    assert ctl(c) == (1, 1) and audits(c) == []

def test_no_resume_other_pause_reason():
    for err in ("BROKER_HEARTBEAT_TIMEOUT", "STOP_REQUESTED_AWAITING_NATIVE_ACK", None):
        c = make(err=err); run(c)
        assert ctl(c) == (1, 0), err
        assert audits(c) == []

def test_no_resume_not_connected():
    for st in ("CONNECTING", "ERROR", "DISCONNECTED"):
        c = make(status=st); run(c)
        assert ctl(c) == (1, 0), st

def test_no_resume_not_verified():
    c = make(verified=False); run(c)
    assert ctl(c) == (1, 0)

def test_no_resume_binding_mismatch():
    c = make(binding="something-else"); run(c)
    assert ctl(c) == (1, 0)

def test_no_resume_wrong_server():
    c = make(server="JustMarkets-Live"); run(c)
    assert ctl(c) == (1, 0)
    c = make(); run(c, server="JustMarkets-Live2")
    assert ctl(c) == (1, 0)

def test_no_resume_demo_env():
    c = make(env="DEMO"); run(c)
    assert ctl(c) == (1, 0)

def test_no_resume_kill_file(tmp_path):
    mgr.JM_COPIER_KILL.write_text("")
    c = make(); run(c)
    assert ctl(c) == (1, 0) and audits(c) == []

def test_no_resume_pause_older_than_4h():
    c = make(paused_age=4*3600 + 120); run(c)
    assert ctl(c) == (1, 0)

def test_resume_pause_just_under_4h():
    c = make(paused_age=4*3600 - 120); run(c)
    assert ctl(c) == (1, 1)

def test_no_resume_other_connection():
    other = "a"*32
    c = make(cid=other); run(c, cid=other)
    assert ctl(c, other) == (1, 0)

def test_no_resume_ultima_connection():
    c = make(cid=ULT, broker="Ultima Markets", server="UltimaMarkets-Live 1"); run(c, cid=ULT, broker="Ultima Markets", server="UltimaMarkets-Live 1")
    assert ctl(c, ULT) == (1, 0)

def test_no_resume_wrong_owner():
    c = make(owner=OTHER); run(c, owner=OTHER)
    assert ctl(c) == (1, 0)
    assert "DENIED_JM_OWNER_ONLY" in audits(c)

def test_no_resume_other_broker_arg():
    c = make(); run(c, broker="Ultima Markets")
    assert ctl(c) == (1, 0)
