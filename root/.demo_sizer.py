"""Demo equity sizer (David t318u/t319u, 5 Dec 2026). DEMO accounts only.

lots = live equity x risk% / loss per lot at the stop (broker tick size / tick value), floored to the
volume step, clamped to the broker/EA max. If that is below the broker minimum lot, the minimum lot is
used only while its stop risk is <= minlot_max_pct of equity (9310's accepted BTC level, ~7 %); above
that the trade is skipped (SizerSkip, logged by the caller). Pure function, no I/O.
"""
from decimal import Decimal as D, ROUND_FLOOR

VERSION = "demo-sizer-1"


class SizerSkip(ValueError):
    pass


def _floor(x, step):
    return (D(str(x)) / step).to_integral_value(rounding=ROUND_FLOOR) * step


def size(equity, risk_pct, loss_per_lot, vmin, vmax, step, minlot_max_pct=7.0):
    equity, loss_per_lot = float(equity), float(loss_per_lot)
    if not (equity > 0 and loss_per_lot > 0 and 0 < float(risk_pct) <= 5.0):
        raise SizerSkip("SIZER_INPUT_INVALID")
    st = D(str(step))
    if st <= 0:
        raise SizerSkip("SIZER_STEP_INVALID")
    vmin_d, vmax_d = _floor(vmin, st), _floor(vmax, st)
    if vmin_d < D(str(vmin)):          # min lot not on the step grid -> use it as is
        vmin_d = D(str(vmin))
    if vmax_d < vmin_d:
        raise SizerSkip("SIZER_MIN_LOT_ABOVE_MAX_LOT")
    budget = equity * float(risk_pct) / 100.0
    vol = _floor(budget / loss_per_lot, st)
    clamped = False
    if vol > vmax_d:
        vol, clamped = vmax_d, True
    minlot = False
    if vol < vmin_d:
        r = float(vmin_d) * loss_per_lot * 100.0 / equity
        if r > float(minlot_max_pct) + 1e-9:
            raise SizerSkip("SIZER_MINLOT_RISK_%.1fPCT_ABOVE_%gPCT" % (r, float(minlot_max_pct)))
        vol, minlot = vmin_d, True
    risk = float(vol) * loss_per_lot
    return {"volume": float(vol), "risk_usd": round(risk, 2), "risk_pct": round(risk * 100.0 / equity, 3),
            "target_pct": float(risk_pct), "equity": round(equity, 2), "loss_per_lot": round(loss_per_lot, 4),
            "minlot_used": minlot, "clamped_to_max": clamped, "vmin": float(vmin_d), "vmax": float(vmax_d),
            "minlot_max_pct": float(minlot_max_pct), "sizer": VERSION}
