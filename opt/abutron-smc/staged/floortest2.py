import sys; sys.path.insert(0, "/opt/abutron-smc/staged")
import importlib.util
sp = importlib.util.spec_from_file_location("copier", "/opt/abutron-smc/staged/copier.v2.py"); C = importlib.util.module_from_spec(sp); sys.path.insert(0, "/opt/abutron-tg"); sp.loader.exec_module(C)
a = {'equity': 123.63, 'spec': {'XAUUSD': {'vstep': 0.01, 'vmin': 0.01, 'vmax': 100}}}
vp = {'maxlot': 1.0, 'positions': [], 'orders': [], 'mpl': {'XAUUSD': 376.87}, 'free_margin': 123.63}
for sl in (3792.57, 3788.0):
    r = C.calc_lot('9310', a, vp, 'XAUUSD', 3, side='SELL', ent=3780, sl=sl, ntp=3); print("sl", sl, "->", r[0], r[1], {k: r[2].get(k) for k in ('floor','floor_skipped','floor_skip_reason','decision','floor_risk_usd')})
