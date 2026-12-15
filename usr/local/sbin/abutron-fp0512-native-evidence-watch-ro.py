#!/usr/bin/python3
"""FP0512 DEMO: immediate, read-only native evidence-close archival observer.

This supplements the periodic immutable archive. It cannot certify every
version when its process is down or inotify overflows, nor broker executions.
Never alters MT5 files, trading permissions or the CRM.
"""
import ctypes
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import select
import stat
import struct
import sys
import tempfile
import time

CID = "35b81a287b6a030f2f46ff426b135e6c"
WORKER = Path("/var/lib/private/abutron-client-mt5-" + CID)
ARCHIVE = Path("/var/lib/abutron-fp0512-native-receipt-archive")
SRC = WORKER / "terminal/MQL5/Files/ABUTRON_FP"
ARCHIVIST = Path("/usr/local/sbin/abutron-fp0512-native-receipt-archive-ro")
ARCHIVIST_SHA = "09854e84f4ee2674c4c02ee4e96418b74ba12a623fe22c2da24420c4d9e894f5"
REPORT = ARCHIVE / "watch-latest.json"
GROUPS = ("receipts", "evidence", "evidence_events")
HEX = re.compile(r"^[0-9a-f]{64}\.txt$")
EVENT_NAME = re.compile(r"^([0-9a-f]{64})\.[0-9]{10}\.[0-9]{1,20}\.[0-9]{1,10}\.txt$")
NONCE = re.compile(r"^[0-9a-f]{32}$")
IN_CLOSE_WRITE = 0x<num>
IN_MOVED_TO = 0x<num>
IN_Q_OVERFLOW = 0x<num>
IN_IGNORED = 0x<num>
IN_ONLYDIR = 0x<num>
EVENT = struct.Struct("iIII")


def archived_helpers():
    st = ARCHIVIST.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0
            or st.st_mode & 0o022 or ARCHIVIST.is_symlink()
            or hashlib.sha256(ARCHIVIST.read_bytes()).hexdigest() != ARCHIVIST_SHA):
        raise ValueError("ARCHIVIST_PIN_OR_IDENTITY_MISMATCH")
    return runpy.run_path(str(ARCHIVIST), run_name="fp0512_watcher_import")


def trusted_dir(path: Path, *, create: bool = False):
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError("WATCH_ARCHIVE_DIR_UNSAFE")
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != 0
            or st.st_mode & 0o077):
        raise ValueError("WATCH_ARCHIVE_DIR_MODE")
    return path


def current_session(mod, health_path=WORKER / "worker-health.json"):
    raw = mod["secure_regular_bytes"](health_path, 30000)
    doc = json.loads(raw)
    nonce = doc.get("nonce")
    if (doc.get("id") != CID or doc.get("broker") != "FP Markets"
            or doc.get("mode") != "DEMO"
            or doc.get("server") != "FPMarketsSC-Demo"
            or doc.get("status") != "CONNECTED"
            or not isinstance(nonce, str) or NONCE.fullmatch(nonce) is None):
        raise ValueError("WATCH_DEMO_BROKER_IDENTITY_MISMATCH")
    return nonce


def native_schema(blob, group, name, nonce):
    lines = blob.decode("utf-8-sig").splitlines()
    if group == "receipts":
        if (len(lines) != 10 or lines[:2] != ["APEX_FP_NATIVE_V1", name[:-4]]
                or lines[2] not in ("ACK", "BLOCKED", "UNKNOWN")
                or lines[7:] != [nonce, "<num>", "FPMarketsSC-Demo"]
                or not all(s.isdecimal() for s in lines[4:7])):
            raise ValueError("WATCH_NATIVE_RECEIPT_SCHEMA_INVALID")
    elif group in ("evidence", "evidence_events"):
        native_id = (name[:64] if group == "evidence_events" else name[:-4])
        if (len(lines) != 19 or lines[:5] != [
                "APEX_FP_BROKER_POSITION_V1", native_id,
                nonce, "<num>", "FPMarketsSC-Demo"]):
            raise ValueError("WATCH_NATIVE_EVIDENCE_SCHEMA_INVALID")
    else:
        raise ValueError("UNKNOWN_GROUP")



def evidence_semantic_sha(blob: bytes) -> str:
    """Hash all 19 native evidence fields EXCEPT time-sampled line 18.

    State transitions, broker deal ids, positions, volume, SL/TP, P&L and
    exit-ticket changes remain significant. Timestamp-only file rewrites
    are observations, not distinct broker evidence generations.
    """
    lines = blob.decode("utf-8-sig").splitlines()
    if len(lines) != 19 or lines[0] != "APEX_FP_BROKER_POSITION_V1":
        raise ValueError("SEMANTIC_NATIVE_EVIDENCE_MALFORMED")
    lines[17] = "TIMESTAMP_ONLY_IGNORED_FOR_SEMANTIC_DEDUP"
    return hashlib.sha256(("\n".join(lines) + "\n").encode("utf-8")).hexdigest()


def semantic_state(session: Path, group: str, name: str):
    root = trusted_dir(session / "last-semantic", create=True)
    bucket = trusted_dir(root / group, create=True)
    marker = bucket / (name + ".json")
    if marker.is_symlink():
        raise ValueError("SEMANTIC_STATE_SYMLINK")
    if not marker.exists():
        return marker, None
    st = marker.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0
            or st.st_mode & 0o077 or st.st_size > 800):
        raise ValueError("SEMANTIC_STATE_UNTRUSTED")
    data = json.loads(marker.read_text())
    if (data.get("schema") != "abutron.fp0512.native_semantic_state.v1"
            or data.get("source_name_sha256") !=
                hashlib.sha256(name.encode()).hexdigest()
            or not isinstance(data.get("semantic_sha256"), str)
            or len(data["semantic_sha256"]) != 64):
        raise ValueError("SEMANTIC_STATE_IDENTITY_INVALID")
    return marker, data["semantic_sha256"]


def persist_semantic_state(marker: Path, name: str, semantic_sha: str):
    obj = {"schema": "abutron.fp0512.native_semantic_state.v1",
           "source_name_sha256": hashlib.sha256(name.encode()).hexdigest(),
           "semantic_sha256": semantic_sha}
    fd, tmp = tempfile.mkstemp(prefix=".native-semantic-", dir=marker.parent)
    try:
        with os.fdopen(fd, "w") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(obj, out, sort_keys=True)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, marker)
        dfd = os.open(marker.parent, os.O_RDONLY |
                      os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def archive_event(mod, group: str, name: str, *,
                  source_root=SRC, archive_root=ARCHIVE,
                  health_path=WORKER / "worker-health.json"):
    if group not in GROUPS or (
            EVENT_NAME.fullmatch(name) if group == "evidence_events"
            else HEX.fullmatch(name)) is None:
        raise ValueError("WATCH_NATIVE_NAME_INVALID")
    trusted_dir(archive_root)
    nonce = current_session(mod, health_path)
    folder = source_root / group
    source = folder / name
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("WATCH_NATIVE_SOURCE_DIRECTORY_UNSAFE")
    # All writes to this archive coordinate with its existing 15s timer.
    lock = archive_root / ".lock"
    if lock.is_symlink():
        raise ValueError("WATCH_ARCHIVE_LOCK_SYMLINK")
    with lock.open("a+") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        blob = mod["secure_regular_bytes"](source, 2_000_000)
        native_schema(blob, group, name, nonce)
        session = trusted_dir(archive_root / nonce, create=True)
        dst = trusted_dir(session / group, create=True) / name
        marker = None
        semantic = None
        if group == "evidence":
            semantic = evidence_semantic_sha(blob)
            marker, previous = semantic_state(session, group, name)
            if previous == semantic and dst.is_file() and not dst.is_symlink():
                # Preserve a timestamp-only event count in watch-latest;
                # no need to archive its otherwise identical 19-line payload.
                return "metadata_only", hashlib.sha256(blob).hexdigest()
        try:
            result, digest = mod["preserve"](dst, blob)
        except ValueError as exc:
            if str(exc) != "IMMUTABLE_ARCHIVE_CONFLICT" or group == "evidence_events":
                # A reused immutable event identity with different bytes is a
                # source error. Never reclassify it as a harmless variant.
                raise
            result, digest = mod["preserve_variant"](session, group, name, blob)
            result = "drift_" + result
        if marker is not None:
            persist_semantic_state(marker, name, semantic)
        return result, digest


def report(doc):
    trusted_dir(ARCHIVE)
    fd, tmp = tempfile.mkstemp(prefix=".native-watch-", dir=ARCHIVE)
    try:
        with os.fdopen(fd, "w") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(doc, out, sort_keys=True, allow_nan=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, REPORT)
        dfd = os.open(ARCHIVE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def status(previous=None):
    base = {
        "schema": "abutron.fp0512.native_original_write_watch.readonly.v1",
        "status": "WATCH_ACTIVE_NOT_CERTIFIED_COMPLETE",
        "source": "FP Markets DEMO 0512 native FileClose events",
        "events_seen": 0, "new_versions_preserved": 0,
        "metadata_only_events_skipped": 0,
        "native_immutable_generations_preserved": 0,
        "originals_preserved": 0, "observed_gaps": 0,
        "watcher_start_count": 0,
        "all_originals_covered_certified": False,
        "past_originals_reconstructed": False,
        "broker_ack_certified": False,
        "live_execution_enabled": False,
        "crm_trading_controls_modified": False,
        "orders_submitted": 0}
    if isinstance(previous, dict) and previous.get("schema") == base["schema"]:
        for field in ("events_seen", "new_versions_preserved",
                      "metadata_only_events_skipped",
                      "native_immutable_generations_preserved", "originals_preserved",
                      "observed_gaps", "watcher_start_count"):
            value = previous.get(field, 0)
            if type(value) is int and value >= 0:
                base[field] = value
    base["watcher_start_count"] += 1
    if base["observed_gaps"] > 0:
        base["status"] = "WATCH_EVIDENCE_GAP_PRESENT_NOT_CERTIFIED"
    base["unobserved_intervals_possible"] = True
    base["checked_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    return base


def emit(doc, reason=None):
    doc["checked_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    if reason is not None:
        doc["observed_gaps"] += 1
        doc["last_gap_reason"] = reason
        doc["status"] = "WATCH_EVIDENCE_GAP_PRESENT_NOT_CERTIFIED"
    report(doc)


def watch():
    mod = archived_helpers()
    trusted_dir(ARCHIVE)
    previous = None
    if REPORT.exists() and not REPORT.is_symlink():
        previous = json.loads(REPORT.read_text())
    state = status(previous)
    emit(state)
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "inotify_init1 failed")
    try:
        watcher_paths = {}
        watcher_inodes = {}
        last_heartbeat = 0
        def add_watches():
            nonlocal watcher_paths, watcher_inodes
            for group in GROUPS:
                folder = SRC / group
                if group == "evidence_events" and not folder.exists():
                    continue  # Optional until native V1.18 is deployed.
                if folder.is_symlink() or not folder.is_dir():
                    raise ValueError("WATCH_SOURCE_DIRECTORY_UNAVAILABLE")
                inode = (folder.stat().st_dev, folder.stat().st_ino)
                if group in watcher_inodes and watcher_inodes[group] != inode:
                    emit(state, "BROKER_SESSION_DIRECTORY_REPLACED")
                wd = libc.inotify_add_watch(fd, os.fsencode(folder),
                      IN_CLOSE_WRITE | IN_MOVED_TO | IN_ONLYDIR)
                if wd < 0:
                    raise OSError(ctypes.get_errno(), "inotify_add_watch failed")
                watcher_paths[wd] = group
                watcher_inodes[group] = inode

        add_watches()
        # Does not claim the source was observed while this process was down.
        while True:
            ready, _, _ = select.select([fd], [], [], 5)
            if ready:
                events = os.read(fd, 131072)
                pos = 0
                while pos + EVENT.size <= len(events):
                    wd, mask, cookie, length = EVENT.unpack_from(events, pos)
                    pos += EVENT.size
                    name = events[pos:pos + length].rstrip(b"\0").decode(
                        "utf-8", errors="strict")
                    pos += length
                    if mask & IN_Q_OVERFLOW:
                        emit(state, "INOTIFY_KERNEL_QUEUE_OVERFLOW")
                        continue
                    if mask & IN_IGNORED:
                        emit(state, "INOTIFY_SOURCE_WATCH_INVALIDATED")
                        continue
                    group = watcher_paths.get(wd)
                    if group is None or not (mask & (IN_CLOSE_WRITE | IN_MOVED_TO)):
                        continue
                    if (EVENT_NAME.fullmatch(name) if group == "evidence_events"
                            else HEX.fullmatch(name)) is None:
                        continue  # Unknown/temp files never become broker evidence.
                    state["events_seen"] += 1
                    try:
                        kind, digest = archive_event(mod, group, name)
                        if kind == "created":
                            state["originals_preserved"] += 1
                            if group == "evidence_events":
                                state["native_immutable_generations_preserved"] += 1
                        elif kind == "drift_created":
                            state["new_versions_preserved"] += 1
                        elif kind == "metadata_only":
                            state["metadata_only_events_skipped"] += 1
                        emit(state)
                    except (OSError, UnicodeError, ValueError) as exc:
                        emit(state, type(exc).__name__ + "_NATIVE_READ_OR_ARCHIVE_FAILED")
            if time.monotonic() - last_heartbeat > 15:
                try:
                    add_watches()
                except (OSError, ValueError) as exc:
                    emit(state, type(exc).__name__ + "_WATCH_SETUP_FAILED")
                emit(state)
                last_heartbeat = time.monotonic()
    finally:
        os.close(fd)


def selftest():
    mod = archived_helpers()
    with tempfile.TemporaryDirectory(prefix="fp0512-native-evidence-watch-qa-") as d:
        root = Path(d)
        source = root / "native"
        target = root / "archive"
        target.mkdir(mode=0o700)
        (source / "receipts").mkdir(parents=True)
        (source / "evidence").mkdir()
        (source / "evidence_events").mkdir()
        live = root / "health.json"
        fake_nonce = "b" * 32
        worker = {"id": CID, "broker": "FP Markets", "mode": "DEMO",
                  "server": "FPMarketsSC-Demo", "status": "CONNECTED",
                  "nonce": fake_nonce}
        live.write_text(json.dumps(worker))
        name = "a" * 64 + ".txt"
        lines = [
            "APEX_FP_BROKER_POSITION_V1", "a" * 64, fake_nonce,
            "<num>", "FPMarketsSC-Demo", "EURUSD.r", "BUY", "123", "456",
            "789", "1.0", "1.1", "1.0", "1.2", "10.0", "20.0",
            "OPEN_PROTECTED", "1795000000", "0"]
        target_file = source / "evidence" / name
        first = ("\r\n".join(lines) + "\r\n").encode()
        target_file.write_bytes(first)
        outcome = archive_event(mod, "evidence", name, source_root=source,
                    archive_root=target, health_path=live)
        assert outcome[0] == "created"
        original = target / fake_nonce / "evidence" / name
        assert original.read_bytes() == first
        assert archive_event(mod, "evidence", name, source_root=source,
                    archive_root=target, health_path=live)[0] == "metadata_only"
        lines[16] = "CLOSED_BROKER_VERIFIED"
        lines[17] = "1795000005"
        lines[18] = "999"
        changed = ("\r\n".join(lines) + "\r\n").encode()
        target_file.write_bytes(changed)
        outcome = archive_event(mod, "evidence", name, source_root=source,
                    archive_root=target, health_path=live)
        assert outcome[0] == "drift_created"
        assert original.read_bytes() == first
        hashed = target / fake_nonce / "source-drift-variants" / "evidence" / name / (hashlib.sha256(changed).hexdigest() + ".txt")
        assert hashed.read_bytes() == changed
        assert archive_event(mod, "evidence", name, source_root=source,
                   archive_root=target, health_path=live)[0] == "metadata_only"
        # Timestamp-only revisions are observations, not new evidence.
        lines[17] = "1795000010"
        target_file.write_bytes(("\r\n".join(lines) + "\r\n").encode())
        assert archive_event(mod, "evidence", name, source_root=source,
                   archive_root=target, health_path=live)[0] == "metadata_only"
        assert len(list((target / fake_nonce / "source-drift-variants" /
                         "evidence" / name).glob("*.txt"))) == 1
        # A NEW broker-exit ticket is a distinct semantic event; preserve it.
        lines[18] = "1000"
        target_file.write_bytes(("\r\n".join(lines) + "\r\n").encode())
        assert archive_event(mod, "evidence", name, source_root=source,
                   archive_root=target, health_path=live)[0] == "drift_created"
        assert len(list((target / fake_nonce / "source-drift-variants" /
                         "evidence" / name).glob("*.txt"))) == 2
        lines[3] = "<num>"
        target_file.write_bytes(("\r\n".join(lines) + "\r\n").encode())
        try:
            archive_event(mod, "evidence", name, source_root=source,
                          archive_root=target, health_path=live)
            raise AssertionError("INVALID_NATIVE_IDENTITY_ACCEPTED")
        except ValueError as exc:
            assert str(exc) == "WATCH_NATIVE_EVIDENCE_SCHEMA_INVALID"
        assert original.read_bytes() == first
        # New v1.18 native evidence events have distinct generation IDs.
        lines[3] = "<num>"
        lines[18] = "999"
        event_name = ("a" * 64 + ".1795080000.123456.1.txt")
        event_bytes = ("\r\n".join(lines) + "\r\n").encode()
        event_source = source / "evidence_events" / event_name
        event_source.write_bytes(event_bytes)
        assert archive_event(mod, "evidence_events", event_name,
               source_root=source, archive_root=target, health_path=live)[0] == "created"
        sealed = target / fake_nonce / "evidence_events" / event_name
        assert sealed.read_bytes() == event_bytes
        assert archive_event(mod, "evidence_events", event_name,
               source_root=source, archive_root=target, health_path=live)[0] == "existing"
        lines[16] = "OPEN_UNPROTECTED"
        event_source.write_bytes(("\r\n".join(lines) + "\r\n").encode())
        try:
            archive_event(mod, "evidence_events", event_name,
                          source_root=source, archive_root=target,
                          health_path=live)
            raise AssertionError("IMMUTABLE_EVENT_ID_OVERWRITTEN")
        except ValueError as exc:
            assert str(exc) == "IMMUTABLE_ARCHIVE_CONFLICT"
        assert sealed.read_bytes() == event_bytes
        # No source file can be silently read through a symlink.
        target_file.unlink()
        target_file.symlink_to(original)
        try:
            archive_event(mod, "evidence", name, source_root=source,
                          archive_root=target, health_path=live)
            raise AssertionError("SYMLINKED_NATIVE_EVIDENCE_ACCEPTED")
        except ValueError as exc:
            assert str(exc) == "UNSAFE_OR_OVERSIZED_SOURCE"
    print("FP0512_NATIVE_WATCH_SELFTEST_13_PASS", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif sys.argv[1:]:
        raise SystemExit("Usage: [--selftest]")
    else:
        watch()
