#property strict
#property version "1.00"
#property description "APEX native MT5 broker order interface; DEMO Deriv only; dormant without signed-off request"
#define BRIDGE_REQ "ABUTRON\\APEX_NATIVE_ORDER_V1.req"
#define BRIDGE_USED "ABUTRON\\APEX_NATIVE_ORDER_V1.consumed"
#define BRIDGE_ACK "ABUTRON\\APEX_NATIVE_ORDER_V1.receipt"
#define BRIDGE_MAGIC <num>
string current_nonce="";
string expected_login="";
string expected_server="";
string readiness_file="";
void ReadyProof()
{
 if(readiness_file=="")return;
 int h=FileOpen(readiness_file,FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"APEX_NATIVE_BRIDGE_READY_V1\r\n"+current_nonce+"\r\n"+expected_login+"\r\n"+expected_server+"\r\nDERIV_DEMO\r\n"+IntegerToString((long)TimeGMT())+"\r\n"+
   IntegerToString(OrdersTotal())+"\r\n"+
   IntegerToString(PositionsTotal())+"\r\n"+
   IntegerToString((long)TerminalInfoInteger(TERMINAL_TRADE_ALLOWED))+"\r\n"+
   IntegerToString((long)AccountInfoInteger(ACCOUNT_TRADE_ALLOWED))+"\r\n");
 FileFlush(h);FileClose(h);
}

void Receipt(string id,string status,string reason,long ticket=0,long deal=0)
{
 int h=FileOpen(BRIDGE_ACK,FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
 if(h==INVALID_HANDLE){Print("APEX_RECEIPT_WRITE_FAILED ",GetLastError());return;}
 FileWriteString(h,"APEX_NATIVE_V1\r\n"+id+"\r\n"+status+"\r\n"+reason+"\r\n"+IntegerToString(ticket)+"\r\n"+IntegerToString(deal)+"\r\n"+IntegerToString((long)TimeGMT())+"\r\n");
 FileFlush(h);FileClose(h);
}
bool IsApprovedDemo()
{
 string co=AccountInfoString(ACCOUNT_COMPANY),sv=AccountInfoString(ACCOUNT_SERVER);
 StringToLower(co);StringToLower(sv);
 return (bool)TerminalInfoInteger(TERMINAL_CONNECTED) &&
        AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO &&
        StringFind(co,"deriv")>=0 && StringFind(sv,"demo")>=0 &&
        AccountInfoString(ACCOUNT_CURRENCY)=="USD" &&
        IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))==expected_login &&
        AccountInfoString(ACCOUNT_SERVER)==expected_server;
}
bool IsApprovedSymbol(string sym)
{
 const string allowed[]={"Volatility 10 Index.0","Volatility 25 Index.0","Volatility 50 Index.0",
 "Volatility 75 Index.0","Volatility 100 Index.0","Crash 150 Index.0","Crash 300 Index.0",
 "Crash 600 Index.0","Crash 1000 Index.0","Boom 150 Index.0","Boom 300 Index.0",
 "Boom 600 Index.0","Boom 1000 Index.0"};
 for(int j=0;j<ArraySize(allowed);j++)if(sym==allowed[j])return true;
 return false;
}
bool BrokerUsdPrice(string sym,bool buy,double vol,double entry,double cash,bool target,double &quoted,double &actual)
{
 if(cash<=0||vol<=0||entry<=0)return false;
 ENUM_ORDER_TYPE typ=(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
 int dir=(buy?1:-1)*(target?1:-1);
 double point=SymbolInfoDouble(sym,SYMBOL_POINT);
 double ticksize=SymbolInfoDouble(sym,SYMBOL_TRADE_TICK_SIZE);
 if(ticksize<=0)ticksize=point;
 if(point<=0||ticksize<=0)return false;
 double low=0.0,high=ticksize,gross=0.0;
 for(int step=0;step<65;step++)
 {
    double price=entry+dir*high;
    if(price<=ticksize||!OrderCalcProfit(typ,sym,vol,entry,price,gross))return false;
    double result=target?gross:-gross;
    if(!MathIsValidNumber(result))return false;
    if(result>=cash)break;
    high*=2.0;
    if(step==64)return false;
 }
 for(int i=0;i<55;i++)
 {
   double mid=(low+high)/2.0,price=entry+dir*mid;
   if(price<=ticksize||!OrderCalcProfit(typ,sym,vol,entry,price,gross))return false;
   if((target?gross:-gross)>=cash)high=mid; else low=mid;
 }
 double raw=entry+dir*high;
 double ticks=buy?MathCeil(raw/ticksize-1.0e-8):MathFloor(raw/ticksize+1.0e-8);
 quoted=NormalizeDouble(ticks*ticksize,(int)SymbolInfoInteger(sym,SYMBOL_DIGITS));
 if(quoted<=0||((dir>0)&&(quoted<=entry))||((dir<0)&&(quoted>=entry)))return false;
 if(!OrderCalcProfit(typ,sym,vol,entry,quoted,gross))return false;
 actual=target?gross:-gross;
 return MathIsValidNumber(actual) && actual>0.0 && MathAbs(actual-cash)<=1.0;
}

bool VerifyNativeHeartbeat(bool bind_nonce)
{
 string name="";
 long search=FileFindFirst("ABUTRON_SESSION_HEARTBEAT_V1_*.txt",name);
 if(search==INVALID_HANDLE)return false;
 string extra="";
 bool duplicate=FileFindNext(search,extra);
 FileFindClose(search);
 if(duplicate)return false;
 long modified=FileGetInteger(name,FILE_MODIFY_DATE);
 if(modified<=0 || MathAbs((double)((long)TimeGMT()-modified))>15.0)return false;
 int f=FileOpen(name,FILE_READ|FILE_TXT|FILE_ANSI,0,CP_UTF8);
 if(f==INVALID_HANDLE)return false;
 string head=FileReadString(f), nonce=FileReadString(f);
 string owner=FileReadString(f), broker=FileReadString(f);
 string server=FileReadString(f),mode=FileReadString(f);
 string state=FileReadString(f),no_orders=FileReadString(f);
 FileClose(f);
 if(head!="ABUTRON_MT5_NATIVE_HEARTBEAT_V1"||StringLen(nonce)!=32 ||
   name!="ABUTRON_SESSION_HEARTBEAT_V1_"+nonce+".txt"||
   StringLen(owner)!=36||broker!="DERIV_BVI"||server!="Deriv-Demo"||
   mode!="DEMO"||state!="CONNECTED"||no_orders!="NO_ORDER_FUNCTIONS")return false;
 if(bind_nonce)
 {
   current_nonce=nonce;
   expected_login=IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN));
   expected_server=AccountInfoString(ACCOUNT_SERVER);
 }
 return current_nonce==nonce && expected_server==server && IsApprovedDemo();
}
int OnInit()
{
 // Bind to the existing, fresh account-isolated native broker heartbeat.
 // The one-time broker login challenge has already been consumed after login.
 if(!VerifyNativeHeartbeat(true)){
   Print("APEX_BRIDGE_FRESH_NATIVE_BROKER_HEARTBEAT_REQUIRED");return INIT_FAILED;}
 readiness_file="ABUTRON_APEX_BRIDGE_READY_V1_"+current_nonce+".txt";
 ReadyProof();
 EventSetTimer(2);
 Print("APEX_BRIDGE_INITIALIZED_DEMO_ONLY_NO_UNSOLICITED_ORDERS");
 return INIT_SUCCEEDED;
}
void OnDeinit(const int reason){EventKillTimer();}
void OnTimer()
{
 if(!VerifyNativeHeartbeat(false))return;
 ReadyProof();
 if(!FileIsExist(BRIDGE_REQ))return;
 int h=FileOpen(BRIDGE_REQ,FILE_READ|FILE_TXT|FILE_ANSI|FILE_SHARE_READ,0,CP_UTF8);
 if(h==INVALID_HANDLE)return;
 string ver=FileReadString(h), nonce=FileReadString(h);
 string id=FileReadString(h), login=FileReadString(h),server=FileReadString(h);
 string sym=FileReadString(h),side=FileReadString(h);
 string vol_s=FileReadString(h),sl_s=FileReadString(h),tp_s=FileReadString(h);
 string expires_s=FileReadString(h),mode=FileReadString(h);
 FileClose(h);
 // Consume a request BEFORE even considering OrderSend. Never replay after restart.
 if(!FileMove(BRIDGE_REQ,0,BRIDGE_USED,FILE_REWRITE)){
   Receipt(id,"BLOCKED","REQUEST_CONSUME_FAILED");return;
 }
 if(ver!="APEX_NATIVE_ORDER_V1" || nonce!=current_nonce || StringLen(id)!=64 ||
    login!=expected_login || server!=expected_server || mode!="SEND_DEMO_ONLY" ||
    !IsApprovedDemo() || !IsApprovedSymbol(sym) || (side!="BUY"&&side!="SELL")){
   Receipt(id,"BLOCKED","REQUEST_IDENTITY_OR_PERMISSION_FAILED");return;
 }
 long expires=(long)StringToInteger(expires_s);
 if(expires<(long)TimeGMT() || expires>(long)TimeGMT()+20){Receipt(id,"BLOCKED","STALE_REQUEST");return;}
 if(!(bool)TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) ||
    !(bool)MQLInfoInteger(MQL_TRADE_ALLOWED) ||
    !(bool)AccountInfoInteger(ACCOUNT_TRADE_ALLOWED)){
    Receipt(id,"BLOCKED","TERMINAL_ALGO_TRADING_DISABLED");return;
 }
 if(PositionsTotal()>=13){Receipt(id,"BLOCKED","MAX_CONCURRENT_EXPOSURE");return;}
 for(int i=0;i<PositionsTotal();i++)
    if(PositionGetSymbol(i)==sym){Receipt(id,"BLOCKED","SYMBOL_ALREADY_OPEN");return;}
 for(int i=0;i<OrdersTotal();i++)
    if(OrderGetTicket(i)>0&&OrderGetString(ORDER_SYMBOL)==sym){Receipt(id,"BLOCKED","SYMBOL_ORDER_ALREADY_PENDING");return;}
 if(!SymbolSelect(sym,true)){Receipt(id,"BLOCKED","SYMBOL_UNAVAILABLE");return;}
 double lots=StringToDouble(vol_s),cash_sl=StringToDouble(sl_s),cash_tp=StringToDouble(tp_s);
 double sl=0,tp=0,loss_cash=0,target_cash=0;
 double vmin=SymbolInfoDouble(sym,SYMBOL_VOLUME_MIN),vmax=SymbolInfoDouble(sym,SYMBOL_VOLUME_MAX);
 double step=SymbolInfoDouble(sym,SYMBOL_VOLUME_STEP);
 if(!MathIsValidNumber(lots)||!MathIsValidNumber(cash_sl)||!MathIsValidNumber(cash_tp)||
    MathAbs(cash_sl-50.0)>0.001||MathAbs(cash_tp-100.0)>0.001||lots<vmin||lots>vmax||step<=0||
    MathAbs((lots-vmin)/step-MathRound((lots-vmin)/step))>0.00001){
   Receipt(id,"BLOCKED","INVALID_VOLUME_OR_STOPS");return;
 }
 MqlTick tick;
 if(!SymbolInfoTick(sym,tick)){Receipt(id,"BLOCKED","NO_BROKER_TICK");return;}
 double entry=(side=="BUY"?tick.ask:tick.bid);
 if(entry<=0||!BrokerUsdPrice(sym,side=="BUY",lots,entry,cash_sl,false,sl,loss_cash)||
    !BrokerUsdPrice(sym,side=="BUY",lots,entry,cash_tp,true,tp,target_cash)){
   Receipt(id,"BLOCKED","NATIVE_USD_STOP_TARGET_PLANNING_FAILED");return;}
 double min_stop=(double)SymbolInfoInteger(sym,SYMBOL_TRADE_STOPS_LEVEL)*SymbolInfoDouble(sym,SYMBOL_POINT);
 if((side=="BUY"&&(sl>=entry||tp<=entry||entry-sl<min_stop||tp-entry<min_stop))||
    (side=="SELL"&&(sl<=entry||tp>=entry||sl-entry<min_stop||entry-tp<min_stop))){
   Receipt(id,"BLOCKED","BROKER_STOPS_LEVEL_VIOLATION");return;}
 double margin=0;
 ENUM_ORDER_TYPE typ=(side=="BUY"?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
 if(!OrderCalcMargin(typ,sym,lots,entry,margin)||!MathIsValidNumber(margin)||
    margin<0||margin>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*0.10){
   Receipt(id,"BLOCKED","MARGIN_RESERVE_EXCEEDED");return;}
 MqlTradeRequest req={};MqlTradeCheckResult check={};MqlTradeResult result={};
 req.action=TRADE_ACTION_DEAL;req.symbol=sym;req.volume=lots;
 req.type=typ;req.price=entry;req.sl=sl;req.tp=tp;
 req.magic=BRIDGE_MAGIC;req.deviation=15;req.type_time=ORDER_TIME_GTC;
 int modes=(int)SymbolInfoInteger(sym,SYMBOL_FILLING_MODE);
 if((modes & SYMBOL_FILLING_IOC)!=0)req.type_filling=ORDER_FILLING_IOC;
 else if((modes & SYMBOL_FILLING_FOK)!=0)req.type_filling=ORDER_FILLING_FOK;
 else req.type_filling=ORDER_FILLING_RETURN;
 req.comment="APEX DEMO NATIVE";
 if(!OrderCheck(req,check)||check.retcode!=TRADE_RETCODE_DONE){
   Receipt(id,"BLOCKED","BROKER_ORDER_CHECK_REJECTED_"+IntegerToString((long)check.retcode));return;}
 // Exactly one broker send attempt. Unknown outcome is not retried.
 bool sent=OrderSend(req,result);
 if(!sent || (result.retcode!=TRADE_RETCODE_DONE && result.retcode!=TRADE_RETCODE_DONE_PARTIAL)){
    Receipt(id,"UNKNOWN","BROKER_SEND_RESULT_"+IntegerToString((long)result.retcode),(long)result.order,(long)result.deal);return;}
 Receipt(id,"BROKER_ACK","CHECK_BROKER_SLTP_AND_DEAL_HISTORY",(long)result.order,(long)result.deal);
}
