"""Offline, read-only test setup for the Abutron research cycle (rc/).

* puts vendor/ (numpy) and rc/ on sys.path exactly like the production scripts do;
* points every writer at a throw-away temp dir BEFORE rc modules are imported (ROS_LEARNER_OUT, RC_* sidecars);
* blocks all network access, so a test can never reach a broker or the internet;
* never imports the live runner scripts' main(): only pure functions are exercised.
"""
import os, sys, socket, tempfile
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "rc"), os.path.join(ROOT, "vendor")):
    if p not in sys.path:
        sys.path.insert(0, p)

import numpy as np  # noqa: E402  (after vendor/ is on sys.path)

import atexit, shutil

_TMP = tempfile.mkdtemp(prefix="rc-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["ROS_LEARNER_OUT"] = os.path.join(_TMP, "learner")
os.makedirs(os.environ["ROS_LEARNER_OUT"], exist_ok=True)
os.environ["RC_H4_TREND_FILE"] = os.path.join(_TMP, "h4-trend.json")
os.environ["RC_FIXES_OFF"] = "1"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def _blocked(*a, **k):
        raise RuntimeError("network access is blocked in research-cycle tests")
    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def make_bars(n=4000, seed=1, start=1_700_000_100 - 1_700_000_100 % 300, base=2000.0, vol=0.6):
    """Deterministic synthetic M5 OHLC (t, bars[o,h,l,c]) as float64 / int64 arrays."""
    rng = np.random.default_rng(seed)
    t = start + 300 * np.arange(n, dtype=np.int64)
    ret = rng.normal(0, vol, n).cumsum()
    c = base + ret
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) + np.abs(rng.normal(0, vol / 2, n))
    lo = np.minimum(o, c) - np.abs(rng.normal(0, vol / 2, n))
    return t, np.stack([o, hi, lo, c], 1)


@pytest.fixture(scope="session")
def bars():
    return make_bars()


# Hard guard: any attempt to open a live-state path for writing (or to talk to the network) fails the test run.
_LIVE = ("/var/lib/abutron", "/var/lib/private/abutron", "/etc/abutron")


def _audit(event, args):
    if event == "open":
        path, mode, flags = args
        if isinstance(path, str) and path.startswith(_LIVE):
            m = mode or ""
            if any(c in m for c in "wax+") or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):
                raise RuntimeError("test tried to write live state: %s" % path)
    elif event in ("os.rename", "os.remove", "os.replace", "os.mkdir"):
        for a in args:
            if isinstance(a, str) and a.startswith(_LIVE):
                raise RuntimeError("test tried to modify live state: %s" % a)


sys.addaudithook(_audit)

