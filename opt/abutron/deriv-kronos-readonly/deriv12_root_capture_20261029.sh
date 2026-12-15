#!/usr/bin/env bash
# ABUTRON Deriv DEMO: authenticated SCOPE_VIEW-only 12-symbol broker collection.
# Strictly no orders, no execution tokens, and no 13-symbol model handoff.
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
umask 077
[[ "$(id -u)" = 0 ]] || { echo ROOT_REQUIRED; exit 2; }
[[ $# = 1 ]] || { echo SINGLE_MODE_REQUIRED; exit 2; }
[[ "$1" = prospective || "$1" = shadow ]] || { echo INVALID_COLLECT_MODE; exit 2; }
BASE=/opt/abutron/deriv-kronos-readonly
STATE=/var/lib/abutron-deriv-kronos-shadow
PY="$BASE/venv/bin/python"
test -f /etc/abutron/deriv-ctrader-demo-view-token.json || { echo VIEW_TOKEN_ABSENT; exit 2; }
/usr/bin/sha256sum -c <<'PINS'
3cf317006b8ecdddd78371ea<num>f4d6536c24909054579b1e2b4133f516  /opt/abutron/deriv-kronos-readonly/src/audit_deriv_ctrader_12_symbol_contracts_20261029.py
73a232d04c8f8e8a720b3bd7c5cd7979e30e2b9d3b<num>b765875a3859f80  /opt/abutron/deriv-kronos-readonly/src/capture_deriv_12_all_tf_readonly_20261029.py
d90e3dfbd0260c138de9209f192e36ba029cde79c06cff06e21f93995b3dffdf  /opt/abutron/deriv-kronos-readonly/src/verify_deriv_non_d1_open_fallback_12_v1.py
4c<num>fccf2882a5c3e8b6815cb1eeec91ec7d1d5bbdc2b93ef74de95bf9  /opt/abutron/deriv-kronos-readonly/src/audit_deriv_ctrader_12_bidask_quotes_20261029.py
07bdc<num>be9a33370f1fc4ecd8a5f8a666c152b9a1d8afdb3d27ddf7a30  /opt/abutron/deriv-kronos-readonly/src/archive_deriv_root_bidask_12_v1.py
df3e8dab5487a242b9ebbc8220075789067168b307b1162d2f0723ea4a43f8f9  /opt/abutron/deriv-kronos-readonly/src/validate_deriv12_capture_20261029.py
7b928de81178eadbb67a864f<num>a26725870373089392a7399ba13a4c19  /opt/abutron/deriv-kronos-readonly/src/verify_deriv_ctrader_demo_readonly_v2_20261023.py
PINS
exec 9>"$STATE/.pipeline.lock"
/usr/bin/flock -n 9 || { echo SHARED_BROKER_COLLECTOR_ALREADY_RUNNING; exit 2; }
LOG="$(/usr/bin/timeout 150s "$PY" "$BASE/src/capture_deriv_12_all_tf_readonly_20261029.py")" || { echo AUTHENTICATED_BROKER_CAPTURE_FAILED; exit 2; }
grep -qx 'DERIV_12_SIX_TF_DEMO_HISTORY_SNAPSHOT_FINISHED' <<<"$LOG" || { echo COMPLETION_MARKER_MISSING; exit 2; }
grep -qx 'HISTORICAL_RESEARCH_ONLY; NO_TRADES; LIVE_DISABLED' <<<"$LOG" || exit 2
SNAP="$(sed -n 's/^DATASET_DIRECTORY=//p' <<<"$LOG")"
[[ "$SNAP" =~ ^/var/lib/abutron-deriv-kronos-shadow/snapshot_20[0-9]{6}T[0-9]{6}Z$ ]] || { echo SNAPSHOT_PATH_REJECTED; exit 2; }
COUNT="$(sed -n 's/^AUTHENTICATED_TF_SYMBOL_SETS=//p' <<<"$LOG")"
[[ "$COUNT" = 72/72 || "$COUNT" = 60/72 ]] || { echo BROKER_DATASET_NOT_COMPLETE; exit 2; }
"$PY" "$BASE/src/validate_deriv12_capture_20261029.py" "$SNAP" || exit 2
if [[ "$COUNT" = 60/72 ]]; then
  /usr/bin/python3 "$BASE/src/verify_deriv_non_d1_open_fallback_12_v1.py" "$SNAP" || exit 2
fi
if [[ "$1" = prospective ]]; then PTR=.latest_prospective_capture_path; else PTR=.latest_capture_path; fi
TEMP="$STATE/$PTR.$$.tmp"
printf '%s\n' "$SNAP" >"$TEMP"
/usr/bin/chmod 0644 "$TEMP"
/usr/bin/mv -f "$TEMP" "$STATE/$PTR"
if [[ "$1" = prospective ]]; then
 QLOG="$(/usr/bin/mktemp "$STATE/.deriv12_spot_XXXXXXXX.log")"
 if /usr/bin/timeout 35s "$PY" "$BASE/src/audit_deriv_ctrader_12_bidask_quotes_20261029.py" >"$QLOG" 2>/dev/null; then
  "$PY" "$BASE/src/archive_deriv_root_bidask_12_v1.py" "$QLOG" "$SNAP" || echo 'DERIV12_QUOTES_NOT_CERTIFIED'
 else echo 'DERIV12_QUOTES_UNAVAILABLE_READONLY_HOLD'; fi
 /usr/bin/rm -f "$QLOG"
fi
echo "DERIV12_CAPTURE_PASS MODE=$1 VERIFIED=$COUNT"
echo 'LEGACY_13_MODEL_HANDOFF_SUSPENDED_UNTIL_12_SYMBOL_VALIDATOR_CERTIFIED'
echo 'BROKER_ORDERS=0 NO_LIVE_NO_AUTOTRADING'
