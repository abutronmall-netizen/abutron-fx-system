#!/usr/bin/python3
"""Moved. Use the hourly job or run it once:
  /usr/bin/python3 -B /usr/local/lib/abutron-pr37-files-archive/archive_pr37_periodic.py
Disable: systemctl disable --now abutron-pr37-files-archive.timer
The previous one-shot script is in /root/backups/pr37-fnf-guard-and-retention-20261125T090820Z/pr37-archive-acct.py.bak
"""
import sys
print("Moved to /usr/local/lib/abutron-pr37-files-archive/archive_pr37_periodic.py", file=sys.stderr)
sys.exit(2)
