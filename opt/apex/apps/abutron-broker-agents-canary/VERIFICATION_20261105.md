# ABUTRON APEX — Post-resize safe AI stage (2026-11-05, SAST)

## Verified pre-change recovery point
- Production host: localhost / abutronfx.online; 8 vCPU AMD EPYC, 31 GiB RAM.
- Fresh full encrypted offsite restic snapshot: 17d58721.
- Timestamp: 2026-11-05T21:22:45Z.
- 220,639 files / 61.116 GiB processed, including /opt, /etc, /usr/local, application state.
- Four PostgreSQL logical backups validated. Key-escrow readback, remote tree check,
  full restic metadata check and remote DB dump hash readback passed.
- Bare-metal recovery/restore test NOT performed.
- Log: /var/log/abutron-full-backup-20261105T212245Z.log.

## Production unchanged
- The production TradingAgents selective reviewer still uses qwen2.5:1.5b-instruct.
- Trading scanner, order router, MT5 worker code, signal/order permissions,
  active positions, lot sizes, $50 SL / $100 TP and 20% ceiling were NOT changed.
- No additional SMC/ICT/veto/Kronos functionality enabled.
- No live trading enablement or orders from this AI upgrade.

## Read-only Qwen3 upgrade candidate
- File: /opt/apex/apps/abutron-broker-agents-canary/three_agent_canary.py
- Model: qwen3:4b-instruct, installed on local ollama-apex.
- Exactly three independent broker-only advisory roles: technical, regime, risk.
- Reads only current Deriv DEMO market and scanner snapshots, checks provenance,
  fresh closed M5 bar and synchronized evidence, and returns research-only JSON.
- No orders, broker credentials, external feeds, trade signal changes,
  production decision gating, scheduling or service deployment.
- Manual static and parser self-tests: PASS.
- Local model negative-control tests (no broker data, expected HOLD):
  technical HOLD 8.036s, regime HOLD 2.509s, risk HOLD 1.984s: PASS.
- One scanner-backed trial rejected an expired M5 candidate: expected fail-safe.
- A fresh scanner-backed three-agent proof is NOT YET VERIFIED.
- SHA256: 72cc184e80dd2a36c92be501ab254cf9e360ca01829a2f21f5c7e<num>b5b
- Manual syntax/self-test command:
  /opt/apex/apps/tradingagents/.venv/bin/python -B /opt/apex/apps/abutron-broker-agents-canary/three_agent_canary.py --self-test
- Manual broker-only research command:
  nice -n 15 /opt/apex/apps/tradingagents/.venv/bin/python -B /opt/apex/apps/abutron-broker-agents-canary/three_agent_canary.py --max-wall 90
- Rollback for this stage: delete only this dedicated canary directory;
  no production service change needs reversal. Do not touch backup snapshots.

## Model comparison, single true broker-backed V75 scanner SELL
- Qwen2.5 1.5B: SELL in 9.23s.
- Qwen3 4B Instruct: HOLD in 17.22s.
- This comparison does NOT prove model quality or profitability. Do not blindly
  promote 4B as an execution veto.

## Pre-existing production blockers
- FP feed 0/4 complete. A partial FP DEMO feed covers 10 of 13 required symbols.
- Broker catalog XAUUSD mapping MISSING; USOIL AMBIGUOUS.
- FP reconciliation blocked: FP_RECONCILIATION_SOURCE_FP_BRIDGE_V3_PROOF_STALE.
- FP activation OFF; FP scanner/publisher/history three failed services.
- Do not manufacture mappings, bypass native proofs, or force execution.
- Postflight: 4 MT5 workers and manager, ollama-apex, scanner and order/router
  timers, PostgreSQL active. / and /account/ HTTP 200, /apex/ HTTP 401 protected.

## Next priority
1. Restore verified FP broker-native mapping and fresh reconciliation with true
   FP evidence, while preserving current positions and risk controls.
2. Validate fresh-candle three-agent broker-only output and real concurrency
   latency/load; reject speculative trade-gating.
3. Promote only after controlled test and rollback review.
