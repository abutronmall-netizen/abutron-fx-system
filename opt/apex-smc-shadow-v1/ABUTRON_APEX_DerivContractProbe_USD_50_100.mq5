// ABUTRON APEX Deriv MT5 contract feasibility probe (research only).
// Never sends orders, edits positions, logs in, or modifies trading permissions.
// Must be compiled/tested in an ISOLATED Deriv DEMO MT5 session before use.
#property strict
#property script_show_inputs
#property version "1.10"

input bool RunOrderCheck = false; // defaults OFF; OrderCheck is a non-executing preflight

bool DollarPrice(string sym,bool buy,double vol,double entry,double dollars,bool target,double &level,double &gross)
{
   if(vol<=0||entry<=0||dollars<=0)return false;
   ENUM_ORDER_TYPE side=(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
   int direction=(buy?1:-1)*(target?1:-1);
   double tick=SymbolInfoDouble(sym,SYMBOL_TRADE_TICK_SIZE);
   if(tick<=0)tick=SymbolInfoDouble(sym,SYMBOL_POINT);
   if(tick<=0)return false;
   double lo=0.0,hi=tick,cash=0.0;
   bool reached=false;
   for(int i=0;i<65;i++)
   {
      double price=entry+direction*hi;
      if(price<=tick||!OrderCalcProfit(side,sym,vol,entry,price,cash))return false;
      if((target?cash:-cash)>=dollars){reached=true;break;}
      hi*=2.0;
   }
   if(!reached)return false;
   for(int j=0;j<55;j++)
   {
      double mid=(lo+hi)/2.0;
      if(!OrderCalcProfit(side,sym,vol,entry,entry+direction*mid,cash))return false;
      if((target?cash:-cash)>=dollars)hi=mid;
      else lo=mid;
   }
   double raw=entry+direction*hi;
   double ticks=(direction>0?MathCeil(raw/tick-1.0e-8):MathFloor(raw/tick+1.0e-8));
   level=NormalizeDouble(ticks*tick,(int)SymbolInfoInteger(sym,SYMBOL_DIGITS));
   if(level<=0||((direction>0)&&(level<=entry))||((direction<0)&&(level>=entry)))return false;
   if(!OrderCalcProfit(side,sym,vol,entry,level,cash))return false;
   gross=(target?cash:-cash);
   return MathIsValidNumber(gross)&&gross>0&&MathAbs(gross-dollars)<=2.0;
}

void OnStart()
{
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
   {
      Print("ABUTRON_CONTRACT_PROBE_DENIED: DEMO_ACCOUNT_REQUIRED");return;
   }
   string syms[]={"Volatility 10 Index.0","Volatility 25 Index.0","Volatility 50 Index.0",
                  "Volatility 75 Index.0","Volatility 100 Index.0","Crash 150 Index.0",
                  "Crash 300 Index.0","Crash 600 Index.0","Crash 1000 Index.0",
                  "Boom 150 Index.0","Boom 300 Index.0","Boom 600 Index.0","Boom 1000 Index.0"};
   double lots[]={6.0,1.0,10.0,0.15,1.5,1.0,1.0,0.5,0.2,1.0,1.0,0.5,0.2};
   Print("ABUTRON_CONTRACT_PROBE_USD_50_100_HEADER|symbol|lot|stop_points|point|tick_size|volume_min|volume_max|volume_step|buy_sl_dist|buy_tp_dist|sell_sl_dist|sell_tp_dist|status|order_check_buy|order_check_sell");
   for(int i=0;i<ArraySize(syms);i++)
   {
      string s=syms[i];
      MqlTick tick;
      if(!SymbolInfoTick(s,tick)||tick.ask<=0||tick.bid<=0)
      {Print("ABUTRON_CONTRACT_PROBE|",s,"|BROKER_TICK_NOT_AVAILABLE");continue;}
      double point=SymbolInfoDouble(s,SYMBOL_POINT);
      double ticksize=SymbolInfoDouble(s,SYMBOL_TRADE_TICK_SIZE);
      double vmin=SymbolInfoDouble(s,SYMBOL_VOLUME_MIN);
      double vmax=SymbolInfoDouble(s,SYMBOL_VOLUME_MAX);
      double step=SymbolInfoDouble(s,SYMBOL_VOLUME_STEP);
      int stops=(int)SymbolInfoInteger(s,SYMBOL_TRADE_STOPS_LEVEL);
      double vol=lots[i];
      bool volok=(step>0&&vol>=vmin&&vol<=vmax&&MathAbs((vol-vmin)/step-MathRound((vol-vmin)/step))<=0.00001);
      double bsl=0,btp=0,ssl=0,stp=0,g=0;
      bool bok=(DollarPrice(s,true,vol,tick.ask,50.0,false,bsl,g)&&DollarPrice(s,true,vol,tick.ask,100.0,true,btp,g));
      bool sok=(DollarPrice(s,false,vol,tick.bid,50.0,false,ssl,g)&&DollarPrice(s,false,vol,tick.bid,100.0,true,stp,g));
      double d1=bok?tick.ask-bsl:-1,d2=bok?btp-tick.ask:-1;
      double d3=sok?ssl-tick.bid:-1,d4=sok?tick.bid-stp:-1;
      double minstop=stops*point;
      bool both=volok&&bok&&sok&&MathMin(MathMin(d1,d2),MathMin(d3,d4))>=minstop;
      string status=both?"PASS_PRICE_VOLUME_PRECHECK":"FAIL_PRICE_VOLUME_PRECHECK";
      string check_buy="SKIPPED",check_sell="SKIPPED";
      if(RunOrderCheck&&both)
      {
         MqlTradeRequest req={};MqlTradeCheckResult check={};
         req.action=TRADE_ACTION_DEAL;req.symbol=s;req.volume=vol;req.price=tick.ask;
         req.sl=bsl;req.tp=btp;req.type=ORDER_TYPE_BUY;
         bool ok=OrderCheck(req,check);
         check_buy=ok?IntegerToString((long)check.retcode):"ORDER_CHECK_API_FAILED";
         MqlTradeRequest sell={};MqlTradeCheckResult check2={};
         sell.action=TRADE_ACTION_DEAL;sell.symbol=s;sell.volume=vol;
         sell.price=tick.bid;sell.sl=ssl;sell.tp=stp;sell.type=ORDER_TYPE_SELL;
         bool ok2=OrderCheck(sell,check2);
         check_sell=ok2?IntegerToString((long)check2.retcode):"ORDER_CHECK_API_FAILED";
      }
      PrintFormat("ABUTRON_CONTRACT_PROBE_USD_50_100|%s|%.8f|%d|%.10f|%.10f|%.8f|%.8f|%.8f|%.10f|%.10f|%.10f|%.10f|%s|%s|%s",s,vol,stops,point,ticksize,vmin,vmax,step,d1,d2,d3,d4,status,check_buy,check_sell);
   }
   Print("ABUTRON_CONTRACT_PROBE_USD_50_100_FINISHED_NO_ORDERS");
}
