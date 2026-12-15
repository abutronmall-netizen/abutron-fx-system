#!/usr/bin/env python3
"""Prepare isolated DEMO-only V50 entry/online repair; no production writes."""
import shutil,hashlib,py_compile
from pathlib import Path

PROD=Path('/opt/abutron-v9-demo-risk-20261121/src/abutron')
TRAINER=Path('/usr/local/lib/abutron-v9-realtrade-feedback/train_from_trades_causal.py')
OWNER=Path('/usr/local/sbin/abutron-v9-active-owner-learning')
STAGE=Path('/tmp/abutron-v50-demo-entry-repair-20261122-v2')
assert not STAGE.exists(), 'STAGE_EXISTS'
(STAGE/'src').mkdir(parents=True)
shutil.copytree(PROD,STAGE/'src/abutron',symlinks=False)
shutil.copy2(TRAINER,STAGE/'train_from_trades_causal.py')
shutil.copy2(OWNER,STAGE/'active_owner_learning.py')
def change(p,old,new,why):
    s=p.read_text()
    if s.count(old)!=1:
        raise RuntimeError(f'EXPECTED_EXACT_PATCH_ONCE:{why}:{p}:{s.count(old)}')
    p.write_text(s.replace(old,new))
brain=STAGE/'src/abutron/brain/unified.py'
change(brain,
'''        x = np.asarray([feats], dtype=float)
        pred = self.ensemble.predict(x)
        # Aggressive mode: commit to a direction on any edge (no abstention),''',
'''        # DEMO-only V50 Entry Intelligence repair. Use the same 49
        # canonical features while neutralizing the V50 identity coefficient
        # that overpowers bearish market features. This is a per-decision
        # representation change, NOT an online model promotion or trade gate.
        v50_demo_repair = (
            symbol == "Volatility 50 Index.0"
            and market_features is not None
            and os.environ.get("ABUTRON_V50_DEMO_ENTRY_REPAIR") == "1"
            and os.environ.get("ABUTRON_DERIV_PROJECT_MARKET") == "1"
            and os.environ.get("ABUTRON_LIVE_TRADING_ENABLED", "").lower() == "false"
        )
        if v50_demo_repair:
            identity_slot = N_FEATURES + self.symbol_ids.index(symbol)
            if len(feats) != 49 or feats[identity_slot] != 1.0:
                raise ValueError("V50_DEMO_REPAIR_IDENTITY_MAPPING_CHANGED")
            feats[identity_slot] = 0.0
        x = np.asarray([feats], dtype=float)
        pred = self.ensemble.predict(x)
        # Aggressive mode: commit to a direction on any edge (no abstention),''','brain_debias')
change(brain,
'''        direction = pred.direction
        blocked, guard_reason = self.loss_guard.should_block(''',
'''        direction = pred.direction
        if v50_demo_repair:
            # Entry decision must respect directional evidence even in the
            # existing high-volatility regime. A conflicting neural signal
            # becomes HOLD; it is never blindly reversed into a SELL/BUY.
            ema_direction = float(feats[6])
            trend_direction = float(feats[19])
            disagree = (
                (direction == "BUY" and ema_direction < 0 and trend_direction < 0)
                or (direction == "SELL" and ema_direction > 0 and trend_direction > 0)
            )
            if disagree:
                from .brain import BrainProposal
                return BrainProposal(
                    symbol=symbol, direction="HOLD", conviction=0.0,
                    confidence=0.0, uncertainty=pred.uncertainty,
                    regime=regime, model_agreement=dict(pred.votes),
                    position_size=0.0,
                    rationale=("v50_demo_entry_hold_trend_conflict "
                               f"neural={direction} ema={ema_direction:.5f} "
                               f"trend={trend_direction:.5f}"),
                    brain_version=self.VERSION, trained=True, features=list(feats))
        blocked, guard_reason = self.loss_guard.should_block(''','brain_trend_decision')
change(brain,
'''        rationale = (f"unified ensemble={pred.members} dir={direction} "''',
'''        rationale = (("v50_demo_entry_debiased49 " if v50_demo_repair else "")
                     + f"unified ensemble={pred.members} dir={direction} "''','brain_rationale')
substrate=STAGE/'src/abutron/agent/substrate.py'
change(substrate,
'''        direction = Direction.from_str(str(getattr(proposal, "direction",
                                                    "HOLD")))
        return Signal(
            symbol=context.symbol,
            direction=direction,''',
'''        demo_v50_repair = (
            context.symbol == "Volatility 50 Index.0"
            and __import__("os").environ.get("ABUTRON_V50_DEMO_ENTRY_REPAIR") == "1"
            and __import__("os").environ.get("ABUTRON_DERIV_PROJECT_MARKET") == "1"
            and __import__("os").environ.get("ABUTRON_LIVE_TRADING_ENABLED", "").lower() == "false"
        )
        return Signal(
            symbol=context.symbol,
            direction=direction,''','substrate_provenance_scope')
change(substrate,
'''            brain_source="nexus_unified",
            reasons=["brain_proposal"],''',
'''            brain_source=("nexus_unified_v50_demo_entry_debias49"
                          if demo_v50_repair else "nexus_unified"),
            reasons=(["brain_proposal", "v50_demo_entry_debias49"]
                     if demo_v50_repair else ["brain_proposal"]),''','substrate_provenance')
trainer=STAGE/'train_from_trades_causal.py'
change(trainer,
'''def train_online(brain, trades: List[Trade],
                 align: MarketAlign) -> Tuple[int, int, Dict[str, Any]]:''',
'''def train_online(brain, trades: List[Trade],
                 align: MarketAlign, *, v50_demo_debias: bool = False
                 ) -> Tuple[int, int, Dict[str, Any]]:''','trainer_signature')
change(trainer,
'''        rr = market_return_for_trade(t)
        result = brain.online_learn_features(feats, rr, symbol=t.symbol)''',
'''        if v50_demo_debias and t.symbol == "Volatility 50 Index.0":
            # Match the opt-in DEMO inference representation. Keep all
            # 49 input slots; do not let online steps relearn the
            # overwhelming V50 identity coefficient.
            index = 23 + brain.symbol_ids.index(t.symbol)
            if len(feats) != 49 or feats[index] != 1.0:
                raise ValueError("V50_ONLINE_REPAIR_FEATURE_MAPPING_CHANGED")
            feats[index] = 0.0
        rr = market_return_for_trade(t)
        result = brain.online_learn_features(feats, rr, symbol=t.symbol)''','trainer_online_feature')
change(trainer,
'''    ap.add_argument("--gemma", action="store_true")
    args = ap.parse_args()''',
'''    ap.add_argument("--gemma", action="store_true")
    ap.add_argument("--v50-demo-debias", action="store_true",
                    help="DEMO-only V50 49-feature identity-neutral training")
    args = ap.parse_args()
    if args.v50_demo_debias and args.mode != "online":
        ap.error("--v50-demo-debias requires --mode online")''','trainer_cli_flag')
change(trainer,
'''        trained, skipped, guard = train_online(brain, all_trades, align)''',
'''        trained, skipped, guard = train_online(
            brain, all_trades, align,
            v50_demo_debias=args.v50_demo_debias)''','trainer_cli_wiring')
change(trainer,
'''        "lr": args.lr,
        "epochs":''',
'''        "lr": args.lr,
        "v50_demo_debias": args.v50_demo_debias,
        "epochs":''','trainer_report')
owner=STAGE/'active_owner_learning.py'
change(owner,
'''           '--in',str(from_dir),'--out',str(dest)]''',
'''           '--in',str(from_dir),'--out',str(dest),
           '--v50-demo-debias']''','owner_trainer_optin')
for p in (brain,substrate,trainer,owner):
    py_compile.compile(str(p),doraise=True)
    print('STAGED',p,hashlib.sha256(p.read_bytes()).hexdigest())
print('STAGE_READY',STAGE)
