# ABUTRON APEX — Deriv + FP M5 Audit
Verified 2026-11-05 ~23:59 SAST / 21:59 UTC, production localhost (abutronfx.online).

## Fresh recovery checkpoint
- Fresh encrypted offsite Restic snapshot `1f9590a6`, started 2026-11-05T21:48:14Z.
- 223,387 files / 63.505 GiB processed; four PostgreSQL dumps validated, encrypted Windows key escrow readback succeeded; remote APEX tree verification, Restic repository integrity check and DB dump readback passed.
- Log: `/var/log/abutron-full-backup-20261105T214814Z.log`. Bare-metal restoration has not been tested.

## Production changes in this work
- New **separate read-only** M5 health collector `/opt/apex/apps/abutron-m5-health/health.py`.
- Timer and service: `abutron-m5-health.timer`, `abutron-m5-health.service`, 30s cadence, CPUQuota=15%, MemoryMax=80M, PrivateNetwork, ProtectSystem=strict, write only `/var/lib/abutron-m5-health`.
- Output `/var/lib/abutron-m5-health/latest.json`; consumer is human monitoring, NOT trading router or dashboard decision gate. Deriv/FP source provenance checks.
- No existing trading/MT5/broker/AI/risk/order code changed, no model swapped, no broker switches or risk settings changed, no orders submitted.
- Repaired initial observer aggregation to separate Deriv-only router blockers from FP. Self-test and actual live input passed.
- Rollback if required: `systemctl disable --now abutron-m5-health.timer`, `rm -f /etc/systemd/system/abutron-m5-health.{timer,service}`, `systemctl daemon-reload`. Do not modify any trading service.

## Deriv
- 13 native symbols, scanner, Qwen2.5 selective TradingAgents reviewer active. M5 real-time review sample previously demonstrated 5/5 within 225s, but insufficient evidence for consistency/profitability.
- Existing Deriv `abutron-apex-native-orders.service` is invoked in **--dispatch** mode. Separate `abutron-apex-native-signal-router.service` is **--inspect**; don't mistake it for live dispatcher.
- At latest direct checks, Deriv 3 connected DEMO account routers had NO_FRESH_QUALIFIED_SIGNAL, zero dispatch candidate orders. At least four historical reconciliation lines report WAITING_FOR_VERIFIED_BROKER_POSITION; proof needs examination, not gate bypass.
- Maintain existing $50 gross SL/$100 gross TP and 20% portfolio ceiling; preserve V75 broker stop-distance feasibility exclusion.

## FP Markets: authenticated, open/connected broker session
- DEMO worker health CONNECTED with fresh native MT5 heartbeat; live broker quotes.
- Native full 13x6 feed remains incomplete (zero complete accounts), with 6–10 of 13 complete research instruments varying by collection. Persistent missing verified mapping XAUUSD, ambiguous USOIL; GER40 sometimes unquoted.
- The native broker catalog **contains** `XAUUSD.r` and `XTIUSD`, but active exported canonical mappings mark XAUUSD MISSING and USOIL AMBIGUOUS. Source `AbutronFPMarketsNativeFeedEA_v303.mq5` lists only `XTIUSD` as USOIL alias, incompatible with current AMBIGUOUS output, indicating **potential running EX5/source mismatch**. Investigate compiled-binary identity before modifying.
- FP read-only partial scanner produced authenticated proposals US100 SELL, SP500 SELL; tested original Qwen2.5 reviewer using same broker candle evidence, verified **US100 SELL/SELL in 13.078s, close-to-decision 154.51s; SP500 SELL/SELL in 7.285s, close-to-decision 161.79s**. No order IO, decisions for research only.
- A subsequent partial scanner window showed AUDUSD/US100/SP500/NZDUSD SELL candidates within 240s, but order bridge requires complete symbol, native history/reconciliation/contract proof.
- `fp-native-history-readonly.service` condition requires `ABUTRON_FP_ACCOUNT_HISTORY_V1_*.txt`, currently **absent** under active terminal. Only `fp_native_history_collect.py` parser found in active source; attached read-only exporter is not installed/verified. Current reconciliation BLOCKED by FP_BROKER_NATIVE_HISTORY_STALE_OR_INVALID; activation OFF/BLOCKED.
- Existing partial scanner/UI continues to publish CONNECTED_PARTIAL read-only. Old full-feed scanner/UI services remain failed because the complete canonical market JSON is deliberately absent. Do not fabricate full feed or mark unavailable symbols tradable.
- Native FP collector + partial research actually run approximately every ~45s from existing scheduler, despite individual timer definitions 60s, so avoid blind cadence changes.

## Priority next actions
1. Reconstruct and compile FP native **read-only** history exporter in isolated build, validate broker positions/orders/deals and native MQL5 contract before attaching; use per-account safe handoff and rollback. No broker-auto execution until authenticated proof.
2. Verify running FP EX5 source provenance and resolve XAUUSD.r, XTIUSD alias choices via MT5 actual contract attributes (symbol trade mode, minimum volume, stops/tick value). Do not guess symbols.
3. Observe M5 latency percentiles and original Qwen + router exact-candle agreement across multiple fresh signals; isolate alerts to specific missing evidence.
4. Preserve Deriv original Qwen2.5 production; Qwen3 4B three-agent remained research only and previously disagreed on V75 SELL; do not install a new veto, Kronos, SMC or ICT gating.

## Addendum 2026-11-05 ~22:03 UTC / 2026-11-06 ~00:03 SAST
- FP current `/var/lib/abutron-fp-execution/reconciliation/latest.json` had status `RECONCILED_READONLY`, no blockers, 0 native open positions/pending orders and bridge broker proof matching. This is read-only evidence, not activation authority and not substitute for full account-history validation.
- FP activation is `BLOCKED`, `effective_enabled=false`, reason `FP_APPROVED_BRIDGE_BINARY_NOT_INSTALLED`.
- Important precise diagnosis: FP native EX5 **is present at the exact expected path**, but SHA256 is `f0edbc4fbeb792d970b4e661d7c9d399419bcddbf49b36d36f520fc33a859ed4` vs hardcoded approved hash `f337842c67bde3f9b62a236d4e3556ba30f89b0f51dd9751a3f4b063248cece7`.
- Two recovered offline copies (`/var/backups/abutron-postreboot-recovery-20261105/fp-startup-race-staged/` and `/opt/abutron/fpmarkets-0512-recovery-bundle-v1/Experts/ABUTRON/`) match the **currently installed** hash, not the approved hash. Therefore no independently authenticated approved binary was found in these two candidates. Do NOT weaken the SHA gate or overwrite it with mismatched binary.
- FP partial feed temporarily disappeared when a collector run reported NO_CONNECTED_MATCHING_FP_WORKER despite worker CONNECTED; later automatically recovered, proving transient state. M5 monitor correctly fails closed when no valid partial feed exists.
- Definitive next action: compare trusted EX5 build pipeline, vendor source and build manifest; reproduce approved exact hash or explicitly review/reapprove the new binary through controlled source/contract/rollback checks. Never silently enable automatic orders.
