#!/usr/bin/env python3
"""Fetch the ForexFactory weekly calendar (free JSON) and cache the HIGH-impact events locally.
Read-only toward the trading system; writes only /var/lib/abutron-news-filter/calendar.json (atomic).
A failed fetch NEVER wipes known events: previous events are kept, and the failure is logged loudly (NEWS_CALENDAR_FETCH_FAILED).
"""
import datetime as dt, json, os, sys, time, urllib.request, urllib.error

OUT = os.environ.get("ABUTRON_NEWS_CALENDAR", "/var/lib/abutron-news-filter/calendar.json")
SOURCES = {"thisweek": "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
           "nextweek": "https://nfs.faireconomy.media/ff_calendar_nextweek.json"}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 abutron-news-filter/1"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    now = time.time()
    try:
        prev = json.load(open(OUT))
    except Exception:  # noqa: BLE001
        prev = {"events": []}
    events = {(e["t"], e["ccy"], e["title"]): e for e in prev.get("events", [])
              if e["t"] > now - 7 * 86400}               # keep recent history only
    status, ok_any = {}, False
    for name, url in SOURCES.items():
        try:
            rows = get(url)
            n = 0
            for r in rows:
                if str(r.get("impact", "")).lower() != "high":
                    continue
                t = dt.datetime.fromisoformat(r["date"]).timestamp()
                events[(t, r["country"].upper(), r["title"])] = {"t": t, "ccy": r["country"].upper(), "title": r["title"],
                                                                "impact": "High", "src": name}
                n += 1
            status[name] = "ok:%d_red_events" % n
            ok_any = True
        except urllib.error.HTTPError as exc:
            status[name] = "http_%s" % exc.code
        except Exception as exc:  # noqa: BLE001
            status[name] = "error_" + type(exc).__name__
    if not ok_any:
        print("NEWS_CALENDAR_FETCH_FAILED all sources failed %s - keeping previous cache; hardcoded list still active" % status,
              file=sys.stderr)
        return 1
    if status.get("thisweek", "").startswith("ok") is False:
        print("NEWS_CALENDAR_FETCH_WARN thisweek failed %s" % status, file=sys.stderr)
    body = {"fetched_epoch": now, "fetched_utc": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(),
            "source": "nfs.faireconomy.media ForexFactory weekly JSON", "status": status,
            "events": sorted(events.values(), key=lambda e: e["t"])}
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(body, fh, indent=1)
    os.replace(tmp, OUT)
    print("NEWS_CALENDAR_OK %s events=%d" % (status, len(body["events"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
