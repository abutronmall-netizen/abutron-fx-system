import sys; sys.path.insert(0, "/opt/abutron-tg")
import copier as C
a = {'equity': 123.63, 'spec': {'XAUUSD': {'vstep': 0.01, 'vmin': 0.01, 'vmax': 100}}}
vp = {'maxlot': 1.0, 'positions': [], 'orders': [], 'mpl': {'XAUUSD': 376.87}, 'free_margin': 123.63}
print("floor on :", C.calc_lot('9310', a, vp, 'XAUUSD', 3, side='SELL', ent=3780, sl=3792.57, ntp=3))
C.MIN_LOT_FLOOR = False; print("floor off:", C.calc_lot('9310', a, vp, 'XAUUSD', 3, side='SELL', ent=3780, sl=3792.57, ntp=3))
C.MIN_LOT_FLOOR = True; vp['free_margin'] = -26; print("no margin:", C.calc_lot('9310', a, vp, 'XAUUSD', 3, side='SELL', ent=3780, sl=3792.57, ntp=3))
