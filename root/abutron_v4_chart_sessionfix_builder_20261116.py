#!/usr/bin/python3
"""Repair native V4 read-only chart audit to follow the real MT5 process session.

No inputs, CRM, broker orders, EA binaries or credentials modified.
"""
from pathlib import Path
import ast
import difflib

SRC=Path('/usr/local/sbin/abutron-v4-readonly-chart-attest-6207')
OUT=Path('/var/tmp/abutron-v4-readonly-chart-attest-6207-sessionfix-20261116.py')
src=SRC.read_text()

def rep(old,new):
    global src
    count=src.count(old)
    if count!=1:
        raise ValueError("UNEXPECTED_SOURCE_CONTRACT "+str(count)+" "+old[:110])
    src=src.replace(old,new)

rep('from datetime import datetime, timezone','from datetime import datetime, timezone, timedelta')
helper=r'''
def _active_terminal_session(now: float):
    """Identify the exact live account-bound terminal64.exe from /proc.

    Only an OnInit AFTER this process start plus CURRENT capability/EA output
    can attest the running chart. Old logs from other sessions cannot qualify.
    """
    matching=[]
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            command=(proc/"cmdline").read_bytes()
            if not command.split(b"\0",1)[0].lower().endswith(b"terminal64.exe"):
                continue
            if (CID.encode() not in command
                or b"terminal64.exe" not in command
                or b"/portable" not in command):
                continue
            fields=(proc/"stat").read_text().rsplit(")",1)[1].split()
            ticks=int(fields[19])
            uptime=float(Path("/proc/uptime").read_text().split()[0])
            started=time.time()-uptime+ticks/os.sysconf("SC_CLK_TCK")
            matching.append((int(proc.name),started))
        except (OSError,ValueError,IndexError):
            continue
    if len(matching)!=1:
        raise ValueError("CURRENT_MT5_PROCESS_NOT_UNIQUE")
    pid,started=matching[0]
    if not 5<=now-started<=8*86400:
        raise ValueError("MT5_PROCESS_START_NOT_VALID")
    start_date=datetime.fromtimestamp(started,timezone.utc).date()
    last_date=datetime.fromtimestamp(now,timezone.utc).date()
    dates=[start_date+timedelta(days=i)
           for i in range((last_date-start_date).days+1)]
    return pid,started,dates


def _entry_epoch(day, text: str):
    # MetaTrader UTF-16 journals use: tag,priority,HH:MM:SS.mmm,message
    stamp=text.split("\t",3)[2]
    clock=datetime.strptime(stamp,"%H:%M:%S.%f").time()
    return datetime.combine(day,clock,timezone.utc).timestamp()


def _session_has_attached_chart(journal, started, name, chart):
    """Terminal load must be after actual process start, with no later unload."""
    target="expert "+name+" ("+chart+") loaded successfully"
    marker=name+" ("+chart+")"
    load=[]
    removed=[]
    for seq,(day,line) in enumerate(journal):
        if marker not in line and target not in line:
            continue
        epoch=_entry_epoch(day,line)
        if epoch<started-4:
            continue
        if target in line:
            load.append(seq)
        if marker in line and any(
                w in line.lower() for w in (
                    "removed","unloaded","failed to load")):
            removed.append(seq)
    return bool(load) and (not removed or load[-1]>removed[-1])


def _current_v4_capability(nonce,now):
    path=TERMINAL/"MQL5/Files"/(
        "ABUTRON_APEX_NATIVE_V4_CAPABILITY_"+nonce+".txt")
    raw,modified=read_consistent(path,2048)
    lines=raw.decode("utf-8-sig").splitlines()
    return (len(lines)==10 and
            lines[:5]==[
                "APEX_NATIVE_REVISION_FENCED_CAPABILITY_V4",
                nonce,LOGIN,"Deriv-Demo","DEMO"] and
            lines[5].isdigit() and lines[6].isdigit() and
            lines[7:]==[
                "0.15","OFF_REVISION_CHECK_AT_CONSUME","LIVE_FORBIDDEN"] and
            -2<=now-modified<=18)

'''
rep('\n\ndef audit() -> dict:', '\n\n'+helper+'def audit() -> dict:')
# Verify current terminal session once and use same session identity for both charts.
rep('''    metrics={}
    def check(key, valid, reason):''','''    metrics={}
    try:
        terminal_pid,started,session_dates=_active_terminal_session(now)
        metrics["current_terminal_pid"]=terminal_pid
        metrics["terminal_process_started_utc"]=datetime.fromtimestamp(
            started,timezone.utc).isoformat()
    except (OSError,ValueError,IndexError,TypeError):
        started=now+1
        session_dates=[]
    def check(key, valid, reason):''')
rep('''        # An attached EA persists across midnight UTC without another OnInit.
        # Inspect both adjacent terminal journal dates in chronological order.
        journal=[]
        for stamp in (now-86400,now):
            path=TERMINAL / "logs" / (datetime.fromtimestamp(stamp,timezone.utc).strftime("%Y%m%d")+".log")
            if path.is_file():
                raw,_=read_consistent(path,5_000_000)
                journal.append(raw)
        if not journal:raise ValueError("CURRENT_SESSION_JOURNAL_MISSING")
        lines=[line for raw in journal for line in raw.decode("utf-16").splitlines()]
        start="expert "+NAME+" ("+CHART+") loaded successfully"
        load=[i for i,s in enumerate(lines) if start in s]
        removal=[i for i,s in enumerate(lines)
                 if NAME+" ("+CHART+")" in s and
                 any(word in s.lower() for word in ("removed","unloaded","failed to load"))]
        attached=bool(load) and (not removal or load[-1]>removal[-1])
        check("independent_native_mt5_chart_load",attached,
              "CURRENT_SESSION_V4_LOAD_NOT_PROVEN")
        if attached:
            metrics["chart"]="Volatility 10 Index.0 / M1"
            metrics["terminal_journal_sha256"]=hashlib.sha256(b"".join(journal)).hexdigest()
''','''        # Persistent EA attached on Nov 13 must still be identifiable from
        # the LIVE process start, not only from the last 48h of journals.
        journal=[]
        for day in session_dates:
            path=TERMINAL/"logs"/(day.strftime("%Y%m%d")+".log")
            if path.is_file():
                raw,_=read_consistent(path,5_000_000)
                journal.append((day,raw))
        if not journal:raise ValueError("CURRENT_SESSION_JOURNAL_MISSING")
        lines=[(day,line) for day,raw in journal
               for line in raw.decode("utf-16").splitlines()]
        attached=_session_has_attached_chart(lines,started,NAME,CHART)
        # A current nonce/account-bound V4 capability proves the old OnInit
        # remains attached NOW; historical journal lines alone are insufficient.
        capability=bool(nonce) and _current_v4_capability(nonce,now)
        check("independent_native_mt5_chart_load",attached and capability,
              "CURRENT_SESSION_V4_LOAD_OR_CAPABILITY_NOT_PROVEN")
        if attached and capability:
            metrics["chart"]="Volatility 10 Index.0 / M1"
            metrics["terminal_journal_sha256"]=hashlib.sha256(
                b"".join(raw for _,raw in journal)).hexdigest()
''')
rep('''        expert_logs=[]
        for stamp in (now-86400,now):
            path=TERMINAL / "MQL5/logs" / (datetime.fromtimestamp(stamp,timezone.utc).strftime("%Y%m%d")+".log")
            if path.is_file():
                raw,_=read_consistent(path,5_000_000)
                expert_logs.append(raw.decode("utf-16"))
        if not expert_logs:raise ValueError("CURRENT_SESSION_EXPERT_LOG_MISSING")
        log="\\n".join(expert_logs)
        marker=NAME+" ("+CHART+")"
        init=[s for s in log.splitlines() if marker in s and
              "APEX_V2_BRIDGE_READY; automatic order submission input is " in s]
        check("v4_expert_native_oninit_proven",bool(init),
              "CURRENT_SESSION_EXPERT_ONINIT_NOT_PROVEN")
        if init:
            metrics["automatic_order_input_enabled_at_last_init"]=init[-1].rstrip().endswith("true")
            metrics["expert_init_reported_off"]=init[-1].rstrip().endswith("false")
''','''        expert_logs=[]
        for day in session_dates:
            path=TERMINAL/"MQL5/logs"/(day.strftime("%Y%m%d")+".log")
            if path.is_file():
                raw,_=read_consistent(path,5_000_000)
                expert_logs.extend((day,line)
                    for line in raw.decode("utf-16").splitlines())
        if not expert_logs:raise ValueError("CURRENT_SESSION_EXPERT_LOG_MISSING")
        marker=NAME+" ("+CHART+")"
        init=[s for day,s in expert_logs
              if marker in s and
              "APEX_V2_BRIDGE_READY; automatic order submission input is " in s
              and _entry_epoch(day,s)>=started-4]
        # Both native process-session OnInit and CURRENT nonce-bound capability
        # must be present. This report never claims broker order ACK.
        capability=bool(nonce) and _current_v4_capability(nonce,now)
        check("v4_expert_native_oninit_proven",bool(init) and capability,
              "CURRENT_SESSION_EXPERT_ONINIT_OR_CAPABILITY_NOT_PROVEN")
        if init and capability:
            metrics["automatic_order_input_enabled_at_last_init"]=init[-1].rstrip().endswith("true")
            metrics["expert_init_reported_off"]=init[-1].rstrip().endswith("false")
''')
rep('''    metrics["v4_revision_capability_file_present"] = bool(
        nonce and (TERMINAL / "MQL5/Files" /
                   ("ABUTRON_APEX_NATIVE_V4_CAPABILITY_"+nonce+".txt")).is_file())''','''    try:
        metrics["v4_revision_capability_file_present"] = bool(
            nonce and _current_v4_capability(nonce,now))
    except (OSError,ValueError,UnicodeError,IndexError):
        metrics["v4_revision_capability_file_present"] = False''')
# Source can be touched while the reader starts; fail closed on errors.
rep('''    except (OSError,ValueError,UnicodeError):
        check("independent_native_mt5_chart_load",False,''','''    except (OSError,ValueError,UnicodeError,IndexError):
        check("independent_native_mt5_chart_load",False,''')
rep('''    except (OSError,ValueError,UnicodeError):
        check("v4_expert_native_oninit_proven",False,''','''    except (OSError,ValueError,UnicodeError,IndexError):
        check("v4_expert_native_oninit_proven",False,''')
ast.parse(src)
OUT.write_text(src)
OUT.chmod(0o600)
print("READ_ONLY_V4_SESSION_REPAIR_STAGED",OUT,len(src))
print("UNMODIFIED_HEAD_SHA",__import__('hashlib').sha256(
    SRC.read_bytes()[:850]).hexdigest()[:18])
