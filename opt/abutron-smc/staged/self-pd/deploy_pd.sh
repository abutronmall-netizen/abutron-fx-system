#!/bin/bash
# SMC self-signal Version B + M15 premium/discount filter (SMC_SELF_PD_M15). David Walker 9 Dec 2026 pt517u. DEMOS ONLY.
# Phase 1 = backup + stage + checks (no restart). Phase 2 = env flag + install + restart abutron-smc-bot only.
set -euo pipefail
PH=$1; STG=/opt/abutron-smc/staged/self-pd
if [ "$PH" = 1 ]; then
  TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/smc-self-pd-$TS; mkdir -p $B; chmod 700 $B
  cp -p /opt/abutron-smc/smc_bot.py /opt/abutron-smc/smc_self.py /opt/abutron-smc/smc_core.py /opt/abutron-smc/smc_fvg.py $B/
  cp -p /etc/abutron/smc-bot.env $B/smc-bot.env
  cat > $B/MANIFEST <<EOF
smc-self-pd backup $TS (UTC). David Walker 9 Dec 2026 (pt517u): add M15 premium/discount filter to self-signal mode (Version B + P/D M15:
buy only in M15 discount, sell only in M15 premium; M15 k=3 swing range 50% EQ). New env flag SMC_SELF_PD_M15=1.
Backed up: smc_bot.py smc_self.py smc_core.py smc_fvg.py (/opt/abutron-smc), smc-bot.env (/etc/abutron).
Unchanged: copier, MT5 terminals, EAs, orders/positions, Ultima (SMC_SELF_ALLOW_ULTIMA stays 0).
EOF
  cat > $B/REVERT.sh <<EOF
#!/bin/bash
# One-line revert: set SMC_SELF_PD_M15=0 in /etc/abutron/smc-bot.env, then restart abutron-smc-bot outside HH:55-HH:05, :13-:17, :43-:47, 22:50-23:05 SAST.
# Full revert of code: cp -p $B/smc_bot.py $B/smc_self.py /opt/abutron-smc/ ; cp -p $B/smc-bot.env /etc/abutron/smc-bot.env
echo "Edit /etc/abutron/smc-bot.env: SMC_SELF_PD_M15=0 ; then systemctl restart abutron-smc-bot (outside blocked minutes)"
EOF
  chmod 700 $B/REVERT.sh; (cd $B && sha256sum smc_bot.py smc_self.py smc_core.py smc_fvg.py smc-bot.env MANIFEST REVERT.sh > SHA256SUMS)
  echo $B > $STG/BACKUP_DIR
  cd $STG && sha256sum -c STAGED_SUMS
  /opt/abutron-smc/venv/bin/python -B -m py_compile smc_bot.py smc_self.py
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
  grep -q '^SMC_SELF_PD_M15=' /etc/abutron/smc-bot.env || cat >> /etc/abutron/smc-bot.env <<EOF
# David Walker 9 Dec 2026 (pt517u): M15 premium/discount filter for self-signal mode (buy only M15 discount, sell only M15 premium). Revert: set to 0 + restart abutron-smc-bot
SMC_SELF_PD_M15=1
EOF
  grep -q '^SMC_SELF_ALLOW_ULTIMA=0' /etc/abutron/smc-bot.env && echo "ULTIMA flag still 0"
  (cd $B && sha256sum /opt/abutron-smc/smc_bot.py /opt/abutron-smc/smc_self.py /etc/abutron/smc-bot.env > INSTALLED_SUMS)
  systemctl start abutron-smc-bot; echo "started $(TZ=Africa/Johannesburg date +%H:%M:%S) SAST"; sleep 20; systemctl is-active abutron-smc-bot
fi
