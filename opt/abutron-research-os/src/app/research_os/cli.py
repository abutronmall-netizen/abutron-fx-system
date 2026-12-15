"""CLI: python -m app.research_os.cli --ic-dir DIR --jm-dir DIR --um-dir DIR --out FILE [--public-out FILE]

Feeds: IC Markets (EA export), JustMarkets and Ultima (read-only quote sampler files). The retired FP feed is gone;
--fp-dir is still accepted and ignored. A missing or unreadable feed is reported as NO_DATA and never stops the
others. Reads files read-only and writes JSON atomically. No network, no database, no order path.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

from ..data.broker_files import read_ic_exports, read_jm_exports, read_um_exports
from ..data.symbol_map import IC_MARKETS, JUSTMARKETS, ULTIMA, enabled_brokers
from .assemble import build_full_report, public_view_full
from .scanner import scan_snapshot


def _atomic_write(path: str, payload: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".research-os-", dir=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, sort_keys=False)
        fh.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fp-dir", default="", help="retired (FP feeds removed); accepted and ignored")
    ap.add_argument("--ic-dir", default="/run/abutron-research-os/ic", help="directory with ABUTRON_IC_* exports (read-only)")
    ap.add_argument("--jm-dir", default="/var/lib/abutron-research-os/feeds/justmarkets", help="JustMarkets sampler feed dir")
    ap.add_argument("--um-dir", default="/var/lib/abutron-research-os/feeds/ultima", help="Ultima sampler feed dir")
    ap.add_argument("--ctx-dir", default="/run/abutron-research-os/ctx", help="staged context (specs, runner decisions)")
    ap.add_argument("--state-dir", default="", help="persistent state: append-only plan ledger, bar archive, outcomes (omit = no persistence)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--public-out", default="")
    args = ap.parse_args(argv)
    feeds = ((IC_MARKETS, read_ic_exports, args.ic_dir), (JUSTMARKETS, read_jm_exports, args.jm_dir), (ULTIMA, read_um_exports, args.um_dir))
    scans: list[dict] = []
    snaps: dict = {}
    pending: list[str] = []
    active = enabled_brokers()
    for broker, reader, directory in feeds:
        if broker not in active:
            pending.append(broker)
            continue
        try:
            snaps[broker] = reader(directory, broker)
            scans.append(scan_snapshot(snaps[broker]))
        except Exception as exc:   # a missing/broken feed is reported, never fatal for the other feeds
            snaps.pop(broker, None)
            scans.append({"broker": broker, "status": "NO_DATA", "feed_age_s": None, "error": (type(exc).__name__ + ": " + str(exc))[:200], "symbols": []})
    report = build_full_report(snaps, scans, args.ctx_dir, args.state_dir or None, pending)
    _atomic_write(args.out, report)
    if args.public_out:
        _atomic_write(args.public_out, public_view_full(report))
    summary = {s["broker"]: {"status": s.get("status"), "feed_age_s": s.get("feed_age_s"), "symbols": len(s.get("symbols", []))} for s in scans}
    print(json.dumps({"generated_at": report["generated_at"], "feeds": summary, "ledger": report.get("ledger", {}) and report["ledger"]["appended"]}))
    return 0 if any(s.get("status") != "NO_DATA" for s in scans) else 2


if __name__ == "__main__":
    sys.exit(main())
