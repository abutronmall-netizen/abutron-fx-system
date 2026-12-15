set -euo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ); BK=/root/backups/demo-equity-sizer-$TS; mkdir -p $BK/orig $BK/new
echo $TS > /root/.demo_sizer_ts
D=/etc/systemd/system
LH=$(ls -d /opt/abutron-learner-hook-*T103444Z)
PUB=$(cat /root/backups/btc-risk35-20261205T161811Z/pubpath.txt)
STG=$BK/new
# originals
cp -p /opt/abutron-ic-demo-trading/ic_demo_runner.py $BK/orig/ic_demo_runner.py
for t in fp0512 fpdemos; do mkdir -p $BK/orig/$t; cp -p $LH/$t/src/abutron/agent/research_os_entry.py $LH/$t/src/abutron/execution/native_agentic_sizing.py $BK/orig/$t/; done
cp -p /etc/abutron/ic-demo-risk-limits-p55.env $BK/orig/
AB=/root/backups/0512-ack-risk2-20261204T093049Z
mkdir -p $BK/orig/ack-staged; cp -p $AB/new/*-risk2-ack-*.conf $AB/SHA256SUMS $BK/orig/ack-staged/
cp -p $PUB $BK/orig/publisher.py   # not changed; reference only
# sizer module
mkdir -p $STG/sizer; cp /root/.demo_sizer.py $STG/sizer/demo_sizer.py
python3 - "$BK" "$TS" "$LH" <<'EOP'
import sys, re
BK, TS, LH = sys.argv[1:4]
SZ = "/opt/abutron-demo-sizer-%s" % TS
# ---------------- IC runner
s = open(BK + "/orig/ic_demo_runner.py").read()
anchor = "def ic_gold_fixed_lot():\n"
assert s.count(anchor) == 1
helpers = '''# ---------------------------------------------------------------- demo equity sizer (David t318u/t319u 5 Dec 2026)
# ABUTRON_SIZER=1 (DEMO drop-in; unset/0 = previous sizing, the kill switch): lots = live equity x ABUTRON_SIZER_RISK_PCT
# (default 2) / loss per lot at the stop, floored to step, clamped to broker/EA max; below the broker min lot -> min lot
# only while its stop risk <= ABUTRON_SIZER_MINLOT_MAX_PCT (default 7, 9310's BTC level), else HOLD SIZING_SIZER_MINLOT_*.
_SIZER_PATH = "%s"


def _sizer_on():
    return os.environ.get("ABUTRON_SIZER", "0").strip() == "1"


def _sizer_risk_pct():
    v = float(os.environ.get("ABUTRON_SIZER_RISK_PCT", "2.0") or 2.0)
    if not 0 < v <= 5.0:
        raise ValueError("SIZER_RISK_PCT_INVALID")
    return v


def _sizer_minlot_max():
    v = float(os.environ.get("ABUTRON_SIZER_MINLOT_MAX_PCT", "7.0") or 7.0)
    if not 0 <= v <= 7.5:
        raise ValueError("SIZER_MINLOT_MAX_PCT_INVALID")
    return v


def _demo_sizer():
    try:
        if _SIZER_PATH not in sys.path:
            sys.path.insert(0, _SIZER_PATH)
        import demo_sizer
        return demo_sizer
    except ImportError:
        raise ValueError("SIZER_MODULE_UNAVAILABLE")


''' % SZ
s = s.replace(anchor, helpers + anchor)
start = "            if (vol <= 0 or vol + 1e-9 < vmin) and _nf:\n"
end = '                    cap_budget * 100, vmin, vmin * loss_per_lot * 100.0 / acct["equity"]))\n'
assert s.count(start) == 1 and s.count(end) == 1
i, j = s.index(start), s.index(end) + len(end)
block = s[i:j]
ind = "".join(("    " + l if l.strip() else l) for l in block.splitlines(True))
new = ('            _szi = None\n'
       '            if _sizer_on():\n'
       '                _szi = _demo_sizer().size(equity=float(acct["equity"]), risk_pct=_sizer_risk_pct(),\n'
       '                                          loss_per_lot=float(loss_per_lot), vmin=vmin, vmax=vmax,\n'
       '                                          step=float(sp["volume_step"]), minlot_max_pct=_sizer_minlot_max())\n'
       '                vol = _szi["volume"]\n'
       '            else:\n' + ind)
s = s[:i] + new + s[j:]
a2 = '            plan = mx.apply_lot_mode(plan, sp, cand["symbol"])\n'
assert s.count(a2) == 1
s = s.replace(a2, a2 + '            if _szi is not None:\n'
              '                plan = dict(plan, risk_budget_pct=_szi["target_pct"], sizer=_szi)\n')
open(BK + "/new/ic_demo_runner.py", "w").write(s)
# ---------------- FP trees
for t in ("fp0512", "fpdemos"):
    r = open(BK + "/orig/%s/research_os_entry.py" % t).read()
    a = '    want = _f("ABUTRON_ROS_RISK_PCT", 2.0) / 100.0\n'
    assert r.count(a) == 1
    r = r.replace(a, a + '    if os.environ.get("ABUTRON_SIZER", "0").strip() == "1":   # demo equity sizer (David t318u 5 Dec 2026)\n'
                  '        want = _f("ABUTRON_SIZER_RISK_PCT", 2.0) / 100.0\n')
    b = '    return cap, {"want": want, "runner_cap": float(sizing_cap), "ea_cap": ea, "headroom": head, "used": cap}\n'
    assert r.count(b) == 1
    r = r.replace(b, '    lim = "EA_CAP" if ea < min(want, float(sizing_cap)) else ("RUNNER_CAP" if float(sizing_cap) < want else "RISK_PCT")\n'
                  '    return cap, {"want": want, "runner_cap": float(sizing_cap), "ea_cap": ea, "headroom": head, "used": cap, "limited_by": lim}\n')
    import os
    os.makedirs(BK + "/new/" + t, exist_ok=True)
    open(BK + "/new/%s/research_os_entry.py" % t, "w").write(r)
    n = open(BK + "/orig/%s/native_agentic_sizing.py" % t).read()
    c = ('    if os.environ.get("ABUTRON_NO_OWNER_AGG_CAP", "0").strip() == "1":\n'
         '        permitted_loss = trade_cap\n')
    assert n.count(c) == 1
    n = n.replace(c, c +
        '        # FP DEMO open-risk guard (David t319u 5 Dec 2026 "use 9310 risk and cap"): env-gated, <= 34 % of equity.\n'
        '        try:\n'
        '            _g = float(os.environ.get("ABUTRON_FP_OPEN_RISK_GUARD_PCT", "0") or 0)\n'
        '        except ValueError:\n'
        '            _g = 0.0\n'
        '        if 0 < _g <= 34.0:\n'
        '            _geq = positive(owner_equity_usd if owner_equity_usd is not None else equity_usd, "OWNER_EQUITY")\n'
        '            _room = _geq * D(str(_g)) / D(100) - used\n'
        '            if _room < lot_min * loss_one_lot:\n'
        '                raise NativeSizingError("FP_OPEN_RISK_GUARD_%gPCT_FULL" % _g)\n'
        '            permitted_loss = min(trade_cap, _room)\n')
    open(BK + "/new/%s/native_agentic_sizing.py" % t, "w").write(n)
print("patched")
EOP
python3 -m py_compile $STG/ic_demo_runner.py $STG/fp0512/*.py $STG/fpdemos/*.py $STG/sizer/demo_sizer.py
find $STG -name __pycache__ -prune -exec rm -rf {} \;
for f in ic_demo_runner.py; do diff $BK/orig/$f $STG/$f > $BK/diff-ic_demo_runner.txt || true; done
for t in fp0512 fpdemos; do for f in research_os_entry.py native_agentic_sizing.py; do diff $BK/orig/$t/$f $STG/$t/$f >> $BK/diff-fp-$t.txt || true; done; done
# env files
cat > $STG/demo-sizer-$TS.env <<EOF
# Demo equity sizer (David t318u/t319u 5 Dec 2026, DEMO only). KILL SWITCH: ABUTRON_SIZER=0 (read each timer run).
ABUTRON_SIZER=1
ABUTRON_SIZER_RISK_PCT=2.0
ABUTRON_SIZER_MINLOT_MAX_PCT=7.0
EOF
cat > $STG/fp-demo-guard34-$TS.env <<EOF
# FP DEMO open-risk guard 34 % of equity (David t319u "use 9310 risk and cap"). 0 = off. Runner portfolio cap 30 -> 34.
ABUTRON_FP_OPEN_RISK_GUARD_PCT=34
ABUTRON_FP_PORTFOLIO_CAP_PCT=34.0
EOF
cat > $STG/ic-9839-owner-guard34-$TS.env <<EOF
# IC DEMO 9839 owner-risk guard in the runner = 34 % (1 pt under the 35 % publisher line), same as 9310. David t319u 5 Dec 2026.
# KILL SWITCH: ABUTRON_IC_OWNER_RISK_GUARD_PCT=0 -> 19 %.
ABUTRON_IC_OWNER_RISK_GUARD_PCT=34
EOF
sed -e 's/^ABUTRON_IC_DEMO_RISK_LIMIT_PCT_MAP=9310=35$/ABUTRON_IC_DEMO_RISK_LIMIT_PCT_MAP=9310=35,9839=35/' \
    -e 's/9310 -> 35 %. Default 20 %./9310 -> 35 %; 9839 -> 35 % (David t319u 5 Dec 19:08 SAST). Default 20 %./' $BK/orig/ic-demo-risk-limits-p55.env > $STG/ic-demo-risk-limits-p55.env
grep -q "9839=35" $STG/ic-demo-risk-limits-p55.env
for u in abutron-ic-demo-9310 abutron-ic-demo-9839; do printf '# demo equity sizer %s. Revert: bash %s/REVERT.sh\n[Service]\nEnvironmentFile=/etc/abutron/demo-sizer-%s.env\n' $TS $BK $TS > $STG/$u.zz~~demo-sizer-$TS.conf; done
printf '# 9839 owner guard 34 %s. Revert: bash %s/REVERT.sh\n[Service]\nEnvironmentFile=/etc/abutron/ic-9839-owner-guard34-%s.env\n' $TS $BK $TS > $STG/abutron-ic-demo-9839.zz~~~ic9839-guard34-$TS.conf
for a in 0512 1622 1636 2582; do printf '# demo equity sizer + FP guard 34 %s. Revert: bash %s/REVERT.sh\n[Service]\nEnvironmentFile=/etc/abutron/demo-sizer-%s.env\nEnvironmentFile=/etc/abutron/fp-demo-guard34-%s.env\n' $TS $BK $TS $TS > $STG/abutron-v9-production-fp-$a.zz~~demo-sizer-$TS.conf; done
# regenerate the staged APPLY_B ACK copies from the ACK scripts executed now (old staged copies predate fp-ack-ros + aggcap-off)
T2=/opt/apex-client-mt5-fpack-v117-risk2tol2-$TS
mkdir -p $STG/ack
i=0; while read p; do i=$((i+1)); [ $i -eq 1 ] && continue; cp -p $p $STG/ack/; done < /tmp/ackexec.txt
for a in 1622 1636 2582; do f=$STG/ack/fp_demo_activation_ack_$a.py
  sed -i "s/'InpRiskFraction=0.20' not in preset/not ('InpRiskFraction=0.20' in preset or 'InpRiskFraction=2.0' in preset)/" $f
  grep -q "'InpRiskFraction=2.0' in preset" $f; python3 -m py_compile $f; done
find $STG -name __pycache__ -prune -exec rm -rf {} \;
for a in 1622 1636 2582; do o=$(ls $AB/new/*-$a-risk2-ack-*.conf); sed "s#/opt/apex-client-mt5-fpack-v117-risk2tol-[0-9TZ]*/#$T2/#" $o > $STG/ack/$(basename $o); grep -q "$T2" $STG/ack/$(basename $o); done
echo "staged $BK"
