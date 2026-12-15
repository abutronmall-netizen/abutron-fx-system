for a in 9310 9839; do echo "== $a"; ls -la --time-style=+%m-%d_%H:%M /var/lib/abutron-ic-demo-$a/state /var/lib/abutron-ic-demo-$a/ledger 2>/dev/null | head -20; tail -c 1500 /var/lib/abutron-ic-demo-$a/orders.jsonl | tail -3 | cut -c1-500; done
echo "== equity observations"
ls -la --time-style=+%m-%d_%H:%M /var/lib/abutron-owner-equity-fast* 2>/dev/null | head
