#!/bin/bash
# smc-bot self-signal mode deploy (David Walker 9 Dec 2026, pt508u: own-analysis Version B on DEMO accounts only; ULTIMA excluded).
# Phase 1 = backup + stage + checks (no restart). Phase 2 = env + install + restart abutron-smc-bot only.
set -euo pipefail
PH=$1; STG=/opt/abutron-smc/staged/self
if [ "$PH" = 1 ]; then
  TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/smc-self-$TS; mkdir -p $B; chmod 700 $B
  cp -p /opt/abutron-smc/smc_bot.py /opt/abutron-smc/smc_core.py /opt/abutron-smc/smc_fvg.py /opt/abutron-smc/replay.py $B/
  cp -p /etc/abutron/smc-bot.env $B/smc-bot.env; cp -p /etc/systemd/system/abutron-smc-bot.service $B/
  cat > $B/MANIFEST <<EOF
smc-self backup $TS (UTC). David Walker 9 Dec 2026 (pt508u): SMC bot trades its own analysis (Version B: M5 CHoCH k=1 -> OB limit, H1 trend,
news +-30 min block, TP = M15 opposite swing, SL = OB far edge + max(0.5, 0.3 ATR14), 3 h life / cancel after 1R run, max 3/day, 1 open, no BE).
DEMO accounts only (SMC_SELF_ACCOUNTS=9839,9310,0512,1636,1622,2582); ULTIMA hard-excluded unless SMC_SELF_ALLOW_ULTIMA=1.
Files backed up: smc_bot.py smc_core.py smc_fvg.py replay.py (/opt/abutron-smc), smc-bot.env (/etc/abutron), abutron-smc-bot.service.
smc_state.json is copied at restart time as smc_state.json.pre (phase 2). Added: /opt/abutron-smc/smc_self.py.
Unchanged: copier (abutron-tg-copier), tgparse, MT5 terminals, EAs, orders/positions, portal switches, kill/allow files, Ultima.
EOF
  cat > $B/REVERT.sh <<EOF
#!/bin/bash
# Back to the Telegram-signal SMC bot. Restart only outside HH:55-HH:05, :13-:17, :43-:47, 22:50-23:05 SAST. Never touches MT5 terminals/positions.
# Note: self-mode pending limits (tags S/T, comment VIPS/VIPT) expire at the broker by themselves (3 h); cancel them by hand only if wanted.
set -e
systemctl stop abutron-smc-bot
cp -p $B/smc_bot.py $B/smc_core.py $B/smc_fvg.py $B/replay.py /opt/abutron-smc/
cp -p $B/smc-bot.env /etc/abutron/smc-bot.env
rm -f /opt/abutron-smc/smc_self.py
systemctl start abutron-smc-bot
echo reverted
EOF
  chmod 700 $B/REVERT.sh; (cd $B && sha256sum smc_bot.py smc_core.py smc_fvg.py replay.py smc-bot.env abutron-smc-bot.service MANIFEST REVERT.sh > SHA256SUMS)
  echo $B > $STG/BACKUP_DIR
  cd $STG && sha256sum -c STAGED_SUMS
  /opt/abutron-smc/venv/bin/python -B -m py_compile smc_bot.py smc_self.py
  cd $STG && SMC_SIGNAL_SOURCE=self SMC_SELF_ACCOUNTS=9839,9310,0512,1636,1622,2582,ULTIMA /opt/abutron-smc/venv/bin/python -B -c "
import sys; sys.path.insert(0, '$STG'); sys.argv=['x']
import smc_bot as B, smc_self as SS
print('import ok source', B.SIGNAL_SOURCE, 'self accts', B.SELF_ACCTS, 'allow_ultima', B.ALLOW_ULTIMA_SELF)
assert 'ULTIMA' not in B.SELF_ACCTS
b5=B.arr('m5', int(__import__('time').time()), 300); b15=B.arr('m15', int(__import__('time').time()), 900); b1=B.arr('m1', int(__import__('time').time()), 60)
print('bars in state m1/m5/m15', len(b1['t']), len(b5['t']), len(b15['t']))
"
  echo PHASE1_OK $B
fi
if [ "$PH" = 2 ]; then
  B=$(cat $STG/BACKUP_DIR)
  M=$(TZ=Africa/Johannesburg date +%-M); H=$(TZ=Africa/Johannesburg date +%-H)
  if [ $M -ge 55 ] || [ $M -le 5 ] || { [ $M -ge 13 ] && [ $M -le 17 ]; } || { [ $M -ge 43 ] && [ $M -le 47 ]; } || { [ $H -eq 22 ] && [ $M -ge 50 ]; } || { [ $H -eq 23 ] && [ $M -le 5 ]; }; then echo "BLOCKED_WINDOW $H:$M SAST"; exit 3; fi
  systemctl stop abutron-smc-bot; sleep 1
  cp -p /var/lib/abutron-tg/smc_state.json $B/smc_state.json.pre; (cd $B && sha256sum smc_state.json.pre >> SHA256SUMS)
  install -m 644 $STG/smc_self.py /opt/abutron-smc/smc_self.py
  install -m 644 $STG/smc_bot.py /opt/abutron-smc/smc_bot.py
  grep -q '^SMC_SIGNAL_SOURCE=' /etc/abutron/smc-bot.env || cat >> /etc/abutron/smc-bot.env <<EOF
# David Walker 9 Dec 2026 (pt508u): self-signal mode = own M5 CHoCH analysis (Version B), no Telegram trigger. DEMO accounts only; ULTIMA excluded
# (add Ultima only with David's explicit approval: SMC_SELF_ACCOUNTS+=ULTIMA and SMC_SELF_ALLOW_ULTIMA=1). Revert: bash $B/REVERT.sh (or SMC_SIGNAL_SOURCE=telegram + restart)
SMC_SIGNAL_SOURCE=self
SMC_SELF_ACCOUNTS=9839,9310,0512,1636,1622,2582
SMC_SELF_ALLOW_ULTIMA=0
EOF
  (cd $B && sha256sum /opt/abutron-smc/smc_bot.py /opt/abutron-smc/smc_self.py /etc/abutron/smc-bot.env > INSTALLED_SUMS)
  systemctl start abutron-smc-bot; sleep 20; systemctl is-active abutron-smc-bot
  grep SMC_START /var/lib/abutron-tg/smc.jsonl | tail -1 | cut -c1-400
fi
