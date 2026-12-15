#!/bin/bash
# install TG VIP copier non-terminal parts (after EA v1.05 is loaded on both terminals). Does not touch positions or terminals.
set -e
B=$(cat /root/backups/.last-tg-vip-copier)
for a in 9839 9310; do
  install -d -m 755 /etc/systemd/system/abutron-ic-demo-$a.service.d /etc/systemd/system/abutron-callisto-$a.service.d
  install -m 644 $B/new/zz-tg-vip-ignore-magic.conf /etc/systemd/system/abutron-ic-demo-$a.service.d/zz-tg-vip-ignore-magic.conf
  install -m 644 $B/new/zz-tg-vip-risk-ignore.conf /etc/systemd/system/abutron-callisto-$a.service.d/zz-tg-vip-risk-ignore.conf
  python3 -m py_compile $B/new/cn_runner-$a.py
  install -m 644 -o root -g root $B/new/cn_runner-$a.py /opt/abutron-callisto-$a/cn_runner.py
done
rm -rf $B/new/__pycache__
install -d -m 700 /var/lib/abutron-tg
install -m 600 -o root -g root $B/new/copier.py $B/new/tgparse.py /opt/abutron-tg/
install -m 600 -o root -g root $B/new/tg-copier.env /etc/abutron/tg-copier.env
install -m 644 $B/new/abutron-tg-copier.service /etc/systemd/system/abutron-tg-copier.service
systemctl daemon-reload
for a in 9839 9310; do
  echo "ic-demo-$a: $(systemctl show abutron-ic-demo-$a.service -p Environment --no-pager | tr ' ' '\n' | grep IGNORE_MAGICS | sed -E 's/[0-9]{7,8}/<m>/g')"
  echo "callisto-$a: $(systemctl show abutron-callisto-$a.service -p Environment --no-pager | tr ' ' '\n' | grep CN_IGNORE | sed -E 's/[0-9]{7,8}/<m>/g')"
done
cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS; echo "SHA256SUMS lines: $(wc -l < SHA256SUMS)"
