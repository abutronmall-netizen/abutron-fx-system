# ABUTRON APEX — FP Markets native DEMO execution recovery checkpoint

Verified at 2026-11-05 22:18:05 UTC / 2026-11-06 00:18:05 SAST.
Production host: localhost / abutronfx.online.
This note contains no credentials, full account IDs, or secret keys.

## Recovery and change control
- Fresh encrypted off-site Restic snapshot `b8348e35` from backup started 2026-11-05T22:08:36Z. Completed with FULL_PRECHANGE_BACKUP_END_SUCCESS; remote tree verification, Restic metadata integrity and remote PostgreSQL dump readback all passed.
- Four PostgreSQL logical dumps validated during backup. Bare-metal restoration still not tested.
- This inspection did NOT modify MT5 workers, order-router code, EA binary, risk policies, broker connection, AI model or open positions.
- Temporary safety action: stopped FP activation ACK timer during a planned AI dependency repair preflight. A simultaneous production change had already made `effective_enabled=1`, so the preflight aborted before editing the AI unit. The timer was restored and verified active. No user control was changed by this inspection.
- Other concurrent production work changed the FP bridge approved hash and Qwen unit dependency. Those source edits predated this inspection's attempted edit and must NOT be attributed to this work.

## Build identity and AI schedule
- New FP bridge binary `AbutronFPNativeOrderBridgeV101.ex5` SHA256 `f0edbc4fbeb792d970b4e661d7c9d399419bcddbf49b36d36f520fc33a859ed4`.
- Matching isolated compiler source SHA256 `4d787a4c791d3ade850972140e882f56fa4e32a0c486ffcaa7d214e2d5f2c7ed` and MetaEditor compiler log: `Result: 0 errors, 0 warnings`. Source diff versus original adds authenticated-session startup retry and withholds readiness/order requests until broker proof. Compiler success alone does not validate all runtime behavior.
- The original FP Qwen service was incorrectly dependent on full-feed scanner `fp-apex-readonly-scanner.service`; current production at 22:16Z showed service definition corrected to require the partial scanner `abutron-fp-partial-research.service`. Its timer is active and actual model runs publish `FP_AI_RESEARCH_ONLY`. Original Qwen2.5 retained, no Kronos/SMC/ICT veto added.
- Last checked FP 13-symbol mapping remains incomplete, zero fully complete 13x6 native feeds (one connected DEMO account with 11 broker-mapped symbols but fewer complete six-timeframe research cohorts). Missing XAUUSD and ambiguous USOIL mapping still outstanding.

## FIRST FP Markets 0512 DEMO native order and independently protected position
- 2026-11-05 ~22:15:30 UTC native USDJPY.r SELL single-writer request reached isolated MT5 bridge.
- Receipt file in per-account `MQL5/Files/ABUTRON_FP/receipts` reports `ACK`.
- Per-account native evidence file reports `OPEN_PROTECTED`; the durable ledger entry for USDJPY.r SELL reports `OPEN_PROTECTED`, with broker order and deal IDs independently recorded.
- Independently verified FP MT5 native account-history exporter subsequently reported one open `USDJPY.r` SELL, 0.01 lot, entry 157.612, broker stop-loss 165.907, broker take-profit 143.284. Stop and TP geometry valid for SELL.
- Native exporter, broker history and reconciliation all caught up at ~22:17Z. Reconciliation `RECONCILED_READONLY`, 1 open broker position, 0 pending orders, 1 broker-verified ACK, 0 UNKNOWN receipts, 0 blockers.
- Verified open gross stop risk = USD 50.00, configured gross SL/TP = [USD50, USD100], portfolio ceiling = 20%.
- FP activation at ~22:18Z: requested and effective DEMO auto ON. Independent router correctly blocks duplicate entry for occupied symbol: `NO_UNOCCUPIED_AI_APPROVED_SYMBOL`, no additional order in that checked cycle.
- **No profitable outcome established** and no claim of broad strategy profitability, multiple broker executions, or all-13-symbol coverage. This is one verified DEMO native position, not LIVE trading.

## Deriv and postflight
- 13-symbol Deriv scanner / original Qwen reviewer active; zero current scanner proposals in last verification. No new Deriv fill proven during this inspection.
- All four MT5 worker services and MT5 manager active; FP Qwen/native-history/reconciliation/activation/single-writer timers active; Deriv order timer and 30-second M5 health monitor active.
- Website and /account/ HTTP 200; protected /apex/ HTTP 401 as expected without credentials. Server 8 vCPU, 31 GiB RAM, sufficient available resource.
- Separate operator monitor: `/var/lib/abutron-m5-health/latest.json`.

## Next checks (DO NOT bypass safety)
1. Resolve remaining broker-symbol XAUUSD.r and XTIUSD USOIL mapping by genuine MT5 contract/stop/tick evidence. Never invent mappings or substitute external prices.
2. Continue measured Deriv and FP M5 scanner→AI→router→native receipt timestamps, no synthetic orders or forced setups.
3. Observe the protected USDJPY.r DEMO position's broker-native stop/TP lifecycle, closure and independent ledger reconciliation; no manual SL/TP editing.
4. Validate new compiled FP bridge's source manifest and runtime fail-closed behavior before any further live-trading authorization. LIVE remains out of scope.
