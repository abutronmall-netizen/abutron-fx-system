#!/usr/bin/env bash
# Root broker SCOPE_VIEW access only. No order, trade, billing or live scope.
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
umask 077
BASE=/opt/abutron/deriv-kronos-readonly
STATE=/var/lib/abutron-deriv-kronos-shadow
[[ "$(id -u)" -eq 0 ]] || { echo FAST_CAPTURE_ROOT_REQUIRED; exit 2; }
test -f /etc/abutron/deriv-ctrader-demo-view-token.json || { echo VIEW_ONLY_TOKEN_MISSING; exit 2; }
test -d "$STATE" || { echo GENUINE_BROKER_STATE_MISSING; exit 2; }
/usr/bin/sha256sum -c <<'PIN'
2af873317475e9d16f46a579c40f72c76be1e2cb692264cc4479289179bfc807  /opt/abutron/deriv-kronos-readonly/src/capture_deriv_13_all_tf_readonly_20261023.py
7b928de81178eadbb67a864f<num>a26725870373089392a7399ba13a4c19  /opt/abutron/deriv-kronos-readonly/src/verify_deriv_ctrader_demo_readonly_v2_20261023.py
101e8c9ef7c4bffded0b9f12f137230d84df5f4d7035d52de4a81158e299e024  /opt/abutron/deriv-kronos-readonly/src/audit_deriv_ctrader_13_symbol_contracts_20261023.py
PIN
# Same lock file as existing daily collector. No concurrent broker requests.
exec 9>"$STATE/.pipeline.lock"
/usr/bin/flock -n 9 || { echo SHARED_ROOT_BROKER_SINGLETON_BUSY; exit 2; }
LOG="$(/usr/bin/timeout 120s "$BASE/venv/bin/python" "$BASE/src/capture_deriv_13_all_tf_readonly_20261023.py")" || {
  echo BROKER_SNAPSHOT_NETWORK_OR_DATA_REJECTED; exit 2;
}
grep -qx 'DERIV_13_SIX_TF_DEMO_HISTORY_SNAPSHOT_FINISHED' <<<"$LOG" || exit 2
grep -qx 'HISTORICAL_RESEARCH_ONLY; NO_TRADES; LIVE_DISABLED' <<<"$LOG" || exit 2
SNAP="$(sed -n 's/^DATASET_DIRECTORY=//p' <<<"$LOG")"
if [[ ! "$SNAP" =~ ^/var/lib/abutron-deriv-kronos-shadow/snapshot_20[0-9]{6}T[0-9]{6}Z$ ]]; then
  echo SNAPSHOT_PATH_NOT_APPROVED;exit 2
fi
test -f "$SNAP/manifest.json" && test ! -L "$SNAP/manifest.json" || exit 2
if grep -qx 'AUTHENTICATED_TF_SYMBOL_SETS=78/78' <<<"$LOG"; then
  echo 'BROKER_ALL_78_SIX_TF_VERIFIED'
elif grep -qx 'AUTHENTICATED_TF_SYMBOL_SETS=65/78' <<<"$LOG"; then
  # Only allow 13 D1 unclosed while all 65 genuine M1/M5/M15/H1/H4 are VERIFIED.
  # Never relabel unclosed bars or fabricate candles. Read-only execution only.
  echo '57f02af3f8e4a4a29d0ff3dfb46b97594b292345262ffe91814c18bc61e9d654  /opt/abutron/deriv-kronos-readonly/src/verify_deriv_non_d1_open_fallback_v1.py' | /usr/bin/sha256sum -c - || { echo FALLBACK_SOURCE_NOT_PINNED; exit 2; }
  /usr/bin/timeout 12s /usr/bin/python3 /opt/abutron/deriv-kronos-readonly/src/verify_deriv_non_d1_open_fallback_v1.py "$SNAP" || { echo PARTIAL_BROKER_NON_D1_CHECK_FAILED; exit 2; }
  echo 'BROKER_65_VERIFIED_13_D1_UNCLOSED_NO_FABRICATION'
else
  echo BROKER_SNAPSHOT_INVALID_NON_D1_OR_D1_STATE; exit 2
fi
# Only a separate pointer for the hourly prospective service.
# The daily collector's .latest_capture_path is NEVER modified.
TEMP="$STATE/.latest_prospective_capture_path.$$.tmp"
printf '%s\n' "$SNAP" >"$TEMP"
/usr/bin/chmod 0644 "$TEMP"
/usr/bin/mv -f "$TEMP" "$STATE/.latest_prospective_capture_path"
# Optional AUTHENTICATED Deriv spot quotes after the original 78-pair
# broker snapshot finishes; no new broker order scope is ever requested.
QLOG="$(/usr/bin/mktemp "$STATE/.deriv_spot_output_XXXXXXXX.log")"
if /usr/bin/timeout 35s "$BASE/venv/bin/python" "$BASE/src/audit_deriv_ctrader_13_bidask_quotes_20261023.py" >"$QLOG" 2>/dev/null; then
  if /usr/bin/timeout 10s "$BASE/venv/bin/python" "$BASE/src/archive_deriv_root_bidask_v1.py" "$QLOG" "$SNAP"; then
    echo 'OBSERVED_READONLY_DERIV_BIDASK_ARCHIVED_TO_BROKER_SNAPSHOT'
  else
    echo 'OBSERVED_BIDASK_NOT_VERIFIED_STRATEGY_HOLD'
  fi
else
  echo 'READONLY_SPOT_FEED_UNAVAILABLE_V8_V9_RESEARCH_CONTINUES'
fi
/usr/bin/rm -f "$QLOG"
echo 'DERIV_GENUINE_HOURLY_BROKER_SNAPSHOT_ROOT_PASS'
echo "SNAPSHOT=$(basename "$SNAP")"
echo '78_PAIR_ORIGINAL_BROKER_HISTORY_NO_ORDERS_NO_LIVE'
