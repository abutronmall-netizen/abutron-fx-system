# ABUTRON APEX Deriv M5 execution-window audit
Date: 2026-11-05 23:43 SAST (21:43 UTC)
Host: production localhost / abutronfx.online
Mode: READ ONLY. No production trade-code or risk-settings modification.

## Disaster recovery
Prior verified fresh encrypted offsite Restic snapshot: 17d58721
Log: /var/log/abutron-full-backup-20261105T212245Z.log
220,639 files; 61.116 GiB processed; 4 PG dumps verified; remote tree, repository check, remote DB readback succeeded.
Bare-metal recovery drill not completed.

## M5 production facts
Deriv 13-symbol native market, scanner and Ollama service are publishing / active.
Current production TradingAgents model remains qwen2.5:1.5b-instruct, single selective review, advisory output.
Scanner service interval: 30 seconds after prior service inactive; CPUQuota 100%, MemoryMax 3 GiB.
Original M5 proposal filters: direction + M15/H1/H4 alignment, RSI BUY 53..70, SELL 30..47; Boom/Crash spike setups held pending separate validation.
Historical replay used 40 completed M5 windows x 13 symbols = 520 outcomes, no future M5/M15/H1/H4 candle data. In-memory four-frame decision-only replay matches current original scanner all 13 symbols; M1/D1 diagnostics are not involved in proposal decision.
Results: 485 HOLD, 15 BUY, 20 SELL (35 bar-proposals) forming 10 directional setup episodes: V50=3, V75=3, V100=4. 7 episodes outside V75 exclusion, all still subject to risk/account/entry feasibility.
Five saved AI result timestamps following closed M5 bars: V10 63.0s; V25 87.3s; V50 133.8s; V75 92.8s; V100 76.8s. All five within 225s reviewer eligibility; only 3 explicitly current selective-framework results. Five decisions agreed with original scanner, but quality/expectancy not established.
Original router has M5 age gate <=240s, independent account/protection/risk/entitlement/MT5 proofs, selective Qwen exact candle/direction/evidence match and current V75 new-entry exclusion.
At 21:38 UTC router inspection showed 3 Deriv DEMO workers verified, 0 candidates; two had NO_FRESH_QUALIFIED_SIGNAL alone; third also CUSTOMER_AUTOMATED_EXECUTION_SWITCH_OFF. This is not a claim of broker-confirmed new execution.

## Model comparison / bottleneck result
On genuine V75 historical SELL (M5 closed 21:25 UTC), original Qwen2.5 live selective review returned SELL with 16.361s inference in earlier evidence.
Research-only retrospective Qwen3 4B Instruct 3-role sequence, exactly as-of broker evidence (no future data): technical HOLD/20.554s, regime HOLD/13.398s, risk HOLD/13.215s, wall 47.17s. No orders, no live veto, no trading permission changes. A previous single-model Qwen3 test also HOLD versus original Qwen2.5 SELL.
Three-agent negative control: technical/regime/risk all HOLD when no broker evidence, passed.
Not established: consistency under multiple simultaneous new signals, fresh-candle 3-role run, sustained throughput, profitability, end-to-end broker-acknowledged execution, bare-metal recovery.
Decision: DO NOT activate 3-role Qwen3 as mandatory production gate. Keep original single selective reviewer. Do not enable live trading, reintroduce Kronos/SMC/ICT, or override V75 broker-stop-distance safeguards.
Next recommended testing: capture next fresh multi-symbol M5 setup, measure source->scanner->Qwen->inbox->router->native ACK under real per-account controls; retain 240s router freshness and risk constraints. Perform deterministic replay over longer history and measure outcomes, not only proposal count.
