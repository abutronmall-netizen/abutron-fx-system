from pathlib import Path
p=Path('/home/abutron_mt5_ui/.wine-abutron/drive_c/AbutronMT5Demo/MQL5/Experts/ABUTRON_TRAILING_QA_20261112')
for f in list(p.glob('FP*/AdaptiveRiskProofV2.mqh')):
 if 'SL may move only toward profit' in f.read_text(): continue
 s=f.read_text()
 old='''     MathAbs(stop-originalStop)>0.<num> ||
     MathAbs(target-originalTarget)>0.<num>)'''
 new='''     MathAbs(target-originalTarget)>0.<num>)'''
 if old not in s:print('NOT_MATCH_INCLUDE',f);continue
 s=s.replace(old,new)
 old='''  if(!((side=="BUY" && stop<entry && entry<target) ||
       (side=="SELL" && target<entry && entry<stop)))return false;
  ENUM_ORDER_TYPE typ=(side=="BUY"?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
  double loss=0.0,reward=0.0;
  if(!OrderCalcProfit(typ,sym,vol,entry,stop,loss) ||
     !OrderCalcProfit(typ,sym,vol,entry,target,reward))return false;
  cashRisk=-loss;cashTarget=reward;
  return MathIsValidNumber(cashRisk) && MathIsValidNumber(cashTarget) &&
         cashRisk>0.0 && cashRisk<=MathMin(budget*1.01,originalEquity*0.001)+0.005 &&
         cashTarget>=1.5*cashRisk;'''
 new='''  bool buy=(side=="BUY");
  // SL may move only toward profit; the immutable entry-risk intent stays unchanged.
  if(!(buy?(stop>=originalStop && stop<target):
             (stop<=originalStop && stop>target)))return false;
  ENUM_ORDER_TYPE typ=(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
  double pl=0.0,reward=0.0,initialLoss=0.0;
  if(!OrderCalcProfit(typ,sym,vol,entry,stop,pl) ||
     !OrderCalcProfit(typ,sym,vol,entry,originalStop,initialLoss) ||
     !OrderCalcProfit(typ,sym,vol,entry,target,reward))return false;
  double originalRisk=-initialLoss;
  cashRisk=MathMax(0.0,-pl);cashTarget=reward;
  return MathIsValidNumber(cashRisk) && MathIsValidNumber(cashTarget) &&
         originalRisk>0.0 &&
         originalRisk<=MathMin(budget*1.01,originalEquity*0.001)+0.005 &&
         cashRisk<=originalRisk+0.005 &&
         cashTarget>=1.5*originalRisk;'''
 assert s.count(old)==1,(f,'BLOCK_MISSING')
 f.write_text(s.replace(old,new,1))
 print('INCLUDE_PATCHED',f)
for slot in ['FP1636','FP0512']:
 f=next((p/slot).glob('*.mq5'))
 s=f.read_text()
 old='''      loss=-loss;
      bool geometry=((side=="BUY")?(sl<entry&&entry<tp):(tp<entry&&entry<sl));'''
 new='''      loss=MathMax(0.0,-loss);
      bool geometry=((side=="BUY")?(sl>0&&sl<tp&&entry<tp):(tp<sl&&tp<entry));'''
 assert s.count(old)==1,(slot,'EVIDENCE')
 s=s.replace(old,new,1)
 old='''   if(vol<=0||entry<=0||sl<=0||tp<=0 ||
      !((buy&&sl<entry&&entry<tp)||(!buy&&tp<entry&&entry<sl)) ||'''
 new='''   if(vol<=0||entry<=0||sl<=0||tp<=0 ||
      !((buy&&sl<tp&&entry<tp)||(!buy&&tp<sl&&tp<entry)) ||'''
 assert s.count(old)==1,(slot,'PORTFOLIO')
 s=s.replace(old,new,1)
 if slot=='FP1636':
  old='''       (buy?!(sl<entry&&entry<tp):!(tp<entry&&entry<sl))||
       !slok||!tpok||!MathIsValidNumber(loss)||!MathIsValidNumber(reward)||
       loss>=0||reward<=0)'''
  new='''       (buy?!(sl<tp&&entry<tp):!(tp<sl&&tp<entry))||
       !slok||!tpok||!MathIsValidNumber(loss)||!MathIsValidNumber(reward)||
       reward<=0)'''
  assert s.count(old)==1,(slot,'RISK_PROOF')
  s=s.replace(old,new,1)
  old='''DoubleToString(-loss,6)+"\\t"+'''
  new='''DoubleToString(MathMax(0.0,-loss),6)+"\\t"+'''
  assert s.count(old)==1,(slot,'RISK_VALUE')
  s=s.replace(old,new,1)
 f.write_text(s)
 print('EA_PROOF_PATCHED',slot)
