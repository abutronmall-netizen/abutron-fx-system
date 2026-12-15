#!/usr/bin/env bash
# Abutron Deriv cTrader DEMO, single-account SCOPE_VIEW only.
# This root-owned stage captures immutable genuine broker history; it NEVER
# launches the AI, switches user, sends orders or loads web/customer services.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/bin
export PYTHONDONTWRITEBYTECODE=1
umask 077

ROOT=/opt/abutron/deriv-kronos-readonly
STATE=/var/lib/abutron-deriv-kronos-shadow
COLLECTOR="$ROOT/src/capture_deriv_13_all_tf_readonly_20261023.py"
BROKER="$ROOT/venv/bin/python"
test "$(id -u)" -eq 0 || { echo 'ROOT_COLLECTOR_REQUIRED'; exit 2; }
test -d "$STATE" && test -f /etc/abutron/deriv-ctrader-demo-view-token.json || { echo 'MISSING_ROOT_VIEW_SCOPE_PRECHECK'; exit 2; }

exec 9>"$STATE/.pipeline.lock"
if ! flock -n 9; then
    echo 'ROOT_COLLECTOR_REJECTED_DUPLICATE_SINGLETON'
    exit 2
fi

/usr/bin/sha256sum -c <<'PIN'
2af873317475e9d16f46a579c40f72c76be1e2cb692264cc4479289179bfc807  /opt/abutron/deriv-kronos-readonly/src/capture_deriv_13_all_tf_readonly_20261023.py
7b928de81178eadbb67a864f<num>a26725870373089392a7399ba13a4c19  /opt/abutron/deriv-kronos-readonly/src/verify_deriv_ctrader_demo_readonly_v2_20261023.py
101e8c9ef7c4bffded0b9f12f137230d84df5f4d7035d52de4a81158e299e024  /opt/abutron/deriv-kronos-readonly/src/audit_deriv_ctrader_13_symbol_contracts_20261023.py
PIN

# Passwords / access tokens are never included in stdout.
LOG="$(/usr/bin/timeout 300s "$BROKER" "$COLLECTOR")"
printf '%s\n' "$LOG"
grep -qx 'DERIV_13_SIX_TF_DEMO_HISTORY_SNAPSHOT_FINISHED' <<<"$LOG" || { echo 'BROKER_CAPTURE_NOT_COMPLETE'; exit 2; }
grep -qx 'HISTORICAL_RESEARCH_ONLY; NO_TRADES; LIVE_DISABLED' <<<"$LOG" || { echo 'VIEW_ONLY_COMPLETION_MARKER_MISSING'; exit 2; }

SNAP="$(sed -n 's/^DATASET_DIRECTORY=//p' <<<"$LOG")"
if [[ "$SNAP" != "$STATE"/snapshot_20?????????????Z ]]; then
    echo 'INVALID_SNAPSHOT_PATH'
    exit 2
fi
test -f "$SNAP/manifest.json" && test ! -L "$SNAP/manifest.json" || { echo 'INVALID_IMMUTABLE_MANIFEST'; exit 2; }
COUNT="$(sed -n 's/^AUTHENTICATED_TF_SYMBOL_SETS=//p' <<<"$LOG")"
[[ "$COUNT" =~ ^[0-9]+/78$ ]] || { echo 'BROKER_DATASET_COUNT_UNVERIFIED'; exit 2; }

# Atomic root-owned pointer. Unprivileged next stage validates entire snapshot.
tmp="$STATE/.latest_capture_path.$$.tmp"
(umask 077; printf '%s\n' "$SNAP" > "$tmp")
mv -f "$tmp" "$STATE/.latest_capture_path"
chmod 0644 "$STATE/.latest_capture_path"
echo 'KRONOS_BROKER_COLLECTOR_FINISHED_VIEW_ONLY'
echo "BROKER_DATASETS=$COUNT"
echo 'UPSTREAM_AI_HANDOFF_READY_FOR_UNPRIVILEGED_ONSUCCESS'
echo 'NO_DEMO_ORDERS_NO_LIVE'
