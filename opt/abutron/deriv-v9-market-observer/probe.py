"""Collect native account market data. This process has no order submission code."""
import json, math, sys, time
from datetime import datetime,timezone
import MetaTrader5 as mt

def universe():
    return [f'Volatility {n} Index.0' for n in (10,25,50,75,100)]+[
        f'{kind} {n} Index.0' for kind in ('Boom','Crash') for n in (150,300,600,1000)]

def read_symbol(name):
    if not mt.symbol_select(name,True):
        raise ValueError('SYMBOL_SELECTION_FAILED')
    rates=mt.copy_rates_from_pos(name,mt.TIMEFRAME_M5,1,120)
    info=mt.symbol_info(name)
    tick=mt.symbol_info_tick(name)
    if rates is None or len(rates)<30 or not tick or not info:
        raise ValueError('NATIVE_HISTORY_OR_CONTRACT_MISSING')
    step=info.trade_tick_size
    if min(step,info.point,info.volume_min,tick.bid,tick.ask)<=0 or tick.ask<tick.bid:
        raise ValueError('INVALID_NATIVE_CONTRACT')
    # Calibrate a broker loss probe large enough to survive USD cent rounding.
    distance=max(100,math.ceil(1/max(1e-12,info.volume_min*info.trade_tick_value_loss)))
    buy=mt.order_calc_profit(mt.ORDER_TYPE_BUY,name,info.volume_min,tick.ask,tick.ask-distance*step)
    sell=mt.order_calc_profit(mt.ORDER_TYPE_SELL,name,info.volume_min,tick.bid,tick.bid+distance*step)
    bars=[[int(r['time']),*[float(r[k]) for k in ('open','high','low','close')],int(r['tick_volume'])] for r in rates]
    end=datetime.now(timezone.utc)
    ticks=mt.copy_ticks_range(name,datetime.fromtimestamp(end.timestamp()-15,timezone.utc),end,mt.COPY_TICKS_INFO)
    if ticks is None or len(ticks)<2:
        raise ValueError('NATIVE_QUOTE_MOVEMENT_WINDOW_MISSING')
    bids=ticks['bid'];asks=ticks['ask']
    move=float(max(max(bids)-min(bids),max(asks)-min(asks)))
    return dict(recent_quote_range=move,bars=bars,bid=tick.bid,ask=tick.ask,tick_ms=tick.time_msc,tick_size=step,point=info.point,
        volume_step=info.volume_step,min_lots=info.volume_min,max_lots=info.volume_max,
        broker_tick_value_loss=info.trade_tick_value_loss,stops_level_points=info.trade_stops_level,
        freeze_level_points=info.trade_freeze_level,pnl_probe_displacement_ticks=distance,
        buy_probe_native_ordercalcprofit_usd=buy,sell_probe_native_ordercalcprofit_usd=sell,
        trade_mode=info.trade_mode,filling_mode=info.filling_mode)
path,login=sys.argv[1],int(sys.argv[2])
if not mt.initialize(path,timeout=5000,portable=True):
    raise RuntimeError(mt.last_error())
try:
    a=mt.account_info()
    if not a or a.login!=login or a.server!='Deriv-Demo' or a.currency!='USD' or a.trade_mode!=mt.ACCOUNT_TRADE_MODE_DEMO:
        raise RuntimeError('ACCOUNT_BINDING_FAILED')
    out=dict(schema=1,login=login,server=a.server,connected=mt.terminal_info().connected,instruments={},errors={})
    for symbol in universe():
        try:out['instruments'][symbol]=read_symbol(symbol)
        except ValueError as e:out['errors'][symbol]=str(e)
    if len(sys.argv)>3:
        x=json.loads(sys.argv[3]);symbol=x['symbol'];d=mt.ORDER_TYPE_BUY if x['direction']=='BUY' else mt.ORDER_TYPE_SELL
        info=mt.symbol_info(symbol);tick=mt.symbol_info_tick(symbol);price=tick.ask if d==mt.ORDER_TYPE_BUY else tick.bid
        if 'receipt_time' in x:
            stamp=x['receipt_time']
            history=mt.copy_ticks_range(symbol,datetime.fromtimestamp(stamp-6,timezone.utc),datetime.fromtimestamp(stamp+1,timezone.utc),mt.COPY_TICKS_INFO)
            if history is not None:
                before=[r for r in history if int(r['time_msc'])<=stamp*1000]
                if before:
                    q=before[-1]; stop_distance=(q['bid']-x['stop_loss']) if d==mt.ORDER_TYPE_BUY else (x['stop_loss']-q['ask'])
                    out['historical_stop_distance_points']=round(stop_distance/info.point,2)
                    out['required_distance_points']=info.trade_stops_level
        base=dict(action=mt.TRADE_ACTION_DEAL,type=d,symbol=symbol,volume=x['volume'],price=price,sl=x['stop_loss'],tp=x['take_profit'],deviation=10,type_filling=mt.ORDER_FILLING_FOK)
        for label in ('stored_stops_at_current_quote','same_distances_at_current_quote'):
            if label.startswith('same_'):
                base.update(sl=round(price+x['stop_loss']-x['price'],info.digits),tp=round(price+x['take_profit']-x['price'],info.digits))
            r=mt.order_check(base)
            out[label]=[r.retcode,r.comment] if r else [None,str(mt.last_error())]
    start=datetime.fromtimestamp(time.time()-1800,timezone.utc)
    end=datetime.now(timezone.utc)
    deals=mt.history_deals_get(start,end)
    positions=mt.positions_get()
    if deals is not None and positions is not None:
        out['recent_agentic_deals']=[dict(ticket=d.ticket,order=d.order,position=d.position_id,
            symbol=d.symbol,time=d.time,entry=d.entry,type=d.type,price=d.price,volume=d.volume) for d in deals if d.magic==20261120]
        out['broker_position_count']=len(positions)
        out['agentic_positions']=[dict(ticket=v.ticket,position=v.identifier,symbol=v.symbol,sl=v.sl,tp=v.tp,
            price=v.price_open,volume=v.volume,type=v.type,
            gross_pnl_at_stop=mt.order_calc_profit(v.type,v.symbol,v.volume,v.price_open,v.sl) if v.sl>0 else None) for v in positions if v.magic==20261120]
    # Collect final ticks together after terminal history synchronization.
    for name,v in list(out['instruments'].items()):
        q=mt.symbol_info_tick(name)
        if not q or q.bid<=0 or q.ask<q.bid:
            out['errors'][name]='INVALID_FINAL_QUOTE'
            del out['instruments'][name]
            continue
        offset=v['pnl_probe_displacement_ticks']*v['tick_size']
        v.update(bid=q.bid,ask=q.ask,tick_ms=q.time_msc,
            buy_probe_native_ordercalcprofit_usd=mt.order_calc_profit(mt.ORDER_TYPE_BUY,name,v['min_lots'],q.ask,q.ask-offset),
            sell_probe_native_ordercalcprofit_usd=mt.order_calc_profit(mt.ORDER_TYPE_SELL,name,v['min_lots'],q.bid,q.bid+offset))
    b=mt.account_info()
    if not b or b.login!=login or b.server!=a.server:raise RuntimeError('ACCOUNT_CHANGED')
    out['sample_epoch']=time.time()
    print(json.dumps(out,allow_nan=False,separators=(',',':')))
finally:
    mt.shutdown()
