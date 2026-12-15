"""EQUITY STEP LADDER (David Walker 11 Dec 2026, pt629u; final form 05:39 SAST: "No split" - the band lot is PER LEG). Equity in USD (USC/100, EUR x live EURUSD, stale -> 1.0):
  < $200            -> 0.01 per leg, 1 leg
  $200  - < $1000   -> 0.02 per leg, 2 legs
  $1000 - < $5000   -> 0.03 per leg, 2 legs
  $5000 - < $10000  -> 0.05 per leg, 3 legs
  >= $10000         -> 0.10 per leg, 4 legs
eddi: TP1..TPN each get the full band lot; a signal with fewer TPs than N uses only the TPs it has. Research OS (single TP): ONE order at the band lot.
Guards are measured on the total across legs; if one fails, legs are dropped from the last TP backwards, a leg is never shrunk below the band lot.
Shared, pure, unit-tested; used by ic_demo_runner (9839/9310), ros_live_runner (JM/Ultima) and the eddi copier sizing (eddi_sizing.py)."""
from decimal import Decimal as D, ROUND_FLOOR

BANDS = ((D(10000), D("0.10"), 4), (D(5000), D("0.05"), 3), (D(1000), D("0.03"), 2), (D(200), D("0.02"), 2), (D(0), D("0.01"), 1))

def _floor(x, step):
    return (D(str(x)) / D(str(step))).to_integral_value(rounding=ROUND_FLOOR) * D(str(step))

def band(equity_usd):
    """-> (lot per leg Decimal, number of legs). Bad / non-finite / non-positive equity -> the lowest band."""
    try:
        e = D(str(float(equity_usd)))
        if not e.is_finite(): raise ValueError
    except Exception:
        return BANDS[-1][1], BANDS[-1][2]
    for lo, lot, n in BANDS:
        if e >= lo: return lot, n
    return BANDS[-1][1], BANDS[-1][2]

def ladder_lot(equity_usd, vmin=0.01, vstep=0.01, vmax=1.0):
    """lot PER LEG of the band (= the single Research OS order lot), floored to the volume step, clamped to [vmin, vmax]. -> float"""
    lot = _floor(band(equity_usd)[0], vstep)
    lot = min(lot, _floor(vmax, vstep))
    lot = max(lot, D(str(vmin)))
    return float(lot)

def ladder_legs(equity_usd, ntp):
    """eddi: number of legs = min(band legs, TPs the signal has) (>= 1)."""
    return max(1, min(band(equity_usd)[1], int(ntp)))
