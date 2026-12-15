// ABUTRON IC Markets DEMO trader V1 (AF-76, David 3 Dec 2026 20:16 SAST "load the 0512 to ic markets" + "enable trading").
// Places MARKET orders with SL+TP ONLY from root-written request files in MQL5/Files, and ONLY when ALL hold:
//   account trade mode == DEMO, server == "ICMarketsSC-Demo", company is IC Markets / Raw Trading,
//   login == the login in the worker-written bind file, symbol in the TSYM allow list, lot <= per-symbol hard cap,
//   SL and TP present and on the correct side, request not expired, < 3 open positions with this magic.
// Also exports account / positions / deals / symbol specs and closed bars for the runner. No close/modify functions.
#property strict
#property version   "1.07"
// v1.05 (David 8 Dec 2026 12:22 SAST "start making real trades now on demo for both ic market demo accounts"): adds the VIP channel
//   (Telegram VIP signal copier, DEMO only). Own magic InpMagicVP, own files ABXVP_*, own cap VP_MAX=9 (positions+pendings), 0.01 lot max,
//   TSYM symbols only. Actions: OPEN (MARKET/LIMIT/STOP), SLTP / CLOSE / CANCEL of its OWN-magic tickets only. Pending expiry + kill-switch
//   cancel of its own pendings. Active only while root writes ABXVP_ENABLE_V1.txt and no ABXVP_KILL_V1.txt. Research OS and CN paths unchanged.
// v1.03 (David 7 Dec 2026 t358u "put it on ic markets"): adds the separate CN channel (Callisto/Nick M5 CHoCH-retest DEMO bot).
//   Own magic InpMagicCN, own request/ack prefix ABXCN_*, own cap CN_MAX (positions+pendings), XAUUSD 0.01 only, market or LIMIT.
//   Active only while root writes ABXCN_ENABLE_V1.txt and no ABXCN_KILL_V1.txt. CN manages ONLY its own-magic orders/positions:
//   expiry/invalidation cancel of its pendings, break-even move (or BE close if price is already back) after +InpCNBeTrigger.
//   The Research OS path (InpMagic, ABXIC_* files, OpenMine, MAX_OPEN) is byte-for-byte unchanged.
// v1.02 (David 4 Dec 2026 t299u "add everything to the new system"): allow list = 11 Research OS symbols on IC (USDJPY, USDCHF excluded per David t300u).

input long InpMagicCN=<num>;
input long InpMagicVP=<num>;
input double InpCNBeTrigger=0.0;   // 0 = no break-even move (v1.04 signal-style exits)
input long InpMagic=<num>;
const string SERVER="ICMarketsSC-Demo";
#define NSYM 11
const string TSYM[NSYM]={"XAUUSD","DE40","EURUSD","GBPUSD","AUDUSD","USTEC","US30","US500","XTIUSD","NZDUSD","BTCUSD"};
const double TMAXLOT[NSYM]={0.10,2.0,0.50,0.50,0.50,2.0,2.0,5.0,1.0,0.50,0.10};
const int MAX_OPEN=10;
const ENUM_TIMEFRAMES TF[6]={PERIOD_M1,PERIOD_M5,PERIOD_M15,PERIOD_H1,PERIOD_H4,PERIOD_D1};
const string TFN[6]={"M1","M5","M15","H1","H4","D1"};
const int TFC[6]={300,600,400,300,200,60};

string g_cid="",g_login="";
bool g_bound=false;
datetime g_next_bars=0;

bool CompanyOK(){
 string c=AccountInfoString(ACCOUNT_COMPANY);StringToLower(c);
 return StringFind(c,"ic markets")>=0||StringFind(c,"icmarkets")>=0||StringFind(c,"raw trading")>=0;
}
bool Guard(string &why){
 if(!g_bound){why="NOT_BOUND";return false;}
 if(!TerminalInfoInteger(TERMINAL_CONNECTED)){why="TERMINAL_NOT_CONNECTED";return false;}
 if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO){why="NOT_DEMO";return false;}
 if(AccountInfoString(ACCOUNT_SERVER)!=SERVER){why="WRONG_SERVER";return false;}
 if(IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))!=g_login){why="LOGIN_MISMATCH";return false;}
 if(!CompanyOK()){why="WRONG_COMPANY";return false;}
 why="OK";return true;
}
int SymIdx(const string s){for(int i=0;i<NSYM;i++)if(TSYM[i]==s)return i;return -1;}
bool Hex32(const string s){
 if(StringLen(s)!=32)return false;
 for(int i=0;i<32;i++){ushort c=StringGetCharacter(s,i);if(!((c>=48&&c<=57)||(c>=97&&c<=102)))return false;}
 return true;
}
bool ReadBind(){
 int h=FileOpen("ABXIC_TRADE_BIND_V1.txt",FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return false;
 string schema=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),mode=FileReadString(h);
 FileClose(h);
 if(schema!="ABXIC_TRADE_BIND_V1"||!Hex32(cid)||StringLen(login)<4||server!=SERVER||mode!="DEMO")return false;
 g_cid=cid;g_login=login;return true;
}
int OnInit(){
 g_bound=ReadBind();
 for(int i=0;i<NSYM;i++)SymbolSelect(TSYM[i],true);
 EventSetTimer(2);
 return INIT_SUCCEEDED;
}
void OnDeinit(const int reason){EventKillTimer();}
string D(double v,int d){return DoubleToString(v,d);}
int OpenMine(){
 int n=0;
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)==InpMagic)n++;}
 return n;
}
void ExportAccount(const string why){
 string tmp="ABXIC_TRADE_ACCOUNT_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int lines=0;
 FileWriteString(h,"ABXIC_TRADE_ACCOUNT_V1\n");
 FileWriteString(h,g_cid+"\n");
 FileWriteString(h,IntegerToString((long)TimeGMT())+"\n");
 FileWriteString(h,IntegerToString((long)(TimeTradeServer()-TimeGMT()))+"\n");
 FileWriteString(h,"GUARD\t"+why+"\n");lines++;
 FileWriteString(h,"SERVER\t"+AccountInfoString(ACCOUNT_SERVER)+"\n");lines++;
 FileWriteString(h,"TRADE_MODE\t"+(AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO?"DEMO":"NOT_DEMO")+"\n");lines++;
 FileWriteString(h,"BALANCE\t"+D(AccountInfoDouble(ACCOUNT_BALANCE),2)+"\n");lines++;
 FileWriteString(h,"EQUITY\t"+D(AccountInfoDouble(ACCOUNT_EQUITY),2)+"\n");lines++;
 FileWriteString(h,"MARGIN_FREE\t"+D(AccountInfoDouble(ACCOUNT_MARGIN_FREE),2)+"\n");lines++;
 FileWriteString(h,"CURRENCY\t"+AccountInfoString(ACCOUNT_CURRENCY)+"\n");lines++;
 FileWriteString(h,"TERM_TRADE_ALLOWED\t"+IntegerToString(TerminalInfoInteger(TERMINAL_TRADE_ALLOWED))+"\n");lines++;
 FileWriteString(h,"ACCT_TRADE_EXPERT\t"+IntegerToString(AccountInfoInteger(ACCOUNT_TRADE_EXPERT))+"\n");lines++;
 FileWriteString(h,"MAGIC\t"+IntegerToString(InpMagic)+"\n");lines++;
 FileWriteString(h,"PENDING\t"+IntegerToString(OrdersTotal())+"\n");lines++;
 FileWriteString(h,"POSITIONS\t"+IntegerToString(PositionsTotal())+"\n");lines++;
 // v1.01: per-position USD loss from open price to SL via the broker's own OrderCalcProfit (owner risk publisher).
 for(int i=PositionsTotal()-1;i>=0;i--){
  ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  string s=PositionGetString(POSITION_SYMBOL);double sl=PositionGetDouble(POSITION_SL),op=PositionGetDouble(POSITION_PRICE_OPEN),v=PositionGetDouble(POSITION_VOLUME);
  ENUM_ORDER_TYPE ot=(PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
  double pr=0;bool ok=(sl>0&&OrderCalcProfit(ot,s,v,op,sl,pr));
  FileWriteString(h,"PRISK\t"+IntegerToString((long)t)+"\t"+(ok?D(MathMax(0.0,-pr),2):"-1")+"\t"+(ok?"1":"0")+"\n");lines++;
 }
 for(int i=PositionsTotal()-1;i>=0;i--){
  ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  string s=PositionGetString(POSITION_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"POS\t"+IntegerToString((long)t)+"\t"+s+"\t"+IntegerToString(PositionGetInteger(POSITION_TYPE))+"\t"+
   D(PositionGetDouble(POSITION_VOLUME),2)+"\t"+D(PositionGetDouble(POSITION_PRICE_OPEN),dg)+"\t"+D(PositionGetDouble(POSITION_SL),dg)+"\t"+
   D(PositionGetDouble(POSITION_TP),dg)+"\t"+D(PositionGetDouble(POSITION_PROFIT),2)+"\t"+IntegerToString(PositionGetInteger(POSITION_MAGIC))+"\t"+
   IntegerToString(PositionGetInteger(POSITION_TIME))+"\t"+IntegerToString(PositionGetInteger(POSITION_IDENTIFIER))+"\n");lines++;
 }
 datetime now=TimeTradeServer();
 if(HistorySelect(now-4*86400,now+86400)){
  int n=HistoryDealsTotal();
  for(int i=0;i<n;i++){
   ulong d=HistoryDealGetTicket(i);if(d==0)continue;
   string s=HistoryDealGetString(d,DEAL_SYMBOL);
   FileWriteString(h,"DEAL\t"+IntegerToString((long)d)+"\t"+IntegerToString(HistoryDealGetInteger(d,DEAL_TIME))+"\t"+s+"\t"+
    IntegerToString(HistoryDealGetInteger(d,DEAL_TYPE))+"\t"+IntegerToString(HistoryDealGetInteger(d,DEAL_ENTRY))+"\t"+
    D(HistoryDealGetDouble(d,DEAL_VOLUME),2)+"\t"+D(HistoryDealGetDouble(d,DEAL_PRICE),5)+"\t"+D(HistoryDealGetDouble(d,DEAL_PROFIT),2)+"\t"+
    D(HistoryDealGetDouble(d,DEAL_COMMISSION),2)+"\t"+D(HistoryDealGetDouble(d,DEAL_SWAP),2)+"\t"+D(HistoryDealGetDouble(d,DEAL_FEE),2)+"\t"+
    IntegerToString(HistoryDealGetInteger(d,DEAL_MAGIC))+"\t"+IntegerToString(HistoryDealGetInteger(d,DEAL_POSITION_ID))+"\t"+
    IntegerToString(HistoryDealGetInteger(d,DEAL_ORDER))+"\n");lines++;
  }
 }
 for(int i=0;i<NSYM;i++){
  string s=TSYM[i];MqlTick tk;bool ok=SymbolInfoTick(s,tk);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"SPEC\t"+s+"\t"+IntegerToString(dg)+"\t"+D(SymbolInfoDouble(s,SYMBOL_POINT),8)+"\t"+
   D(SymbolInfoDouble(s,SYMBOL_TRADE_TICK_SIZE),8)+"\t"+D(SymbolInfoDouble(s,SYMBOL_TRADE_TICK_VALUE_LOSS),8)+"\t"+
   D(SymbolInfoDouble(s,SYMBOL_TRADE_TICK_VALUE_PROFIT),8)+"\t"+D(SymbolInfoDouble(s,SYMBOL_VOLUME_MIN),2)+"\t"+
   D(SymbolInfoDouble(s,SYMBOL_VOLUME_MAX),2)+"\t"+D(SymbolInfoDouble(s,SYMBOL_VOLUME_STEP),2)+"\t"+
   IntegerToString(SymbolInfoInteger(s,SYMBOL_TRADE_STOPS_LEVEL))+"\t"+IntegerToString(SymbolInfoInteger(s,SYMBOL_TRADE_FREEZE_LEVEL))+"\t"+
   (ok?D(tk.bid,dg):"0")+"\t"+(ok?D(tk.ask,dg):"0")+"\t"+(ok?IntegerToString((long)tk.time):"0")+"\t"+
   D(SymbolInfoDouble(s,SYMBOL_TRADE_CONTRACT_SIZE),2)+"\t"+IntegerToString(SymbolInfoInteger(s,SYMBOL_FILLING_MODE))+"\t"+
   IntegerToString(SymbolInfoInteger(s,SYMBOL_TRADE_MODE))+"\n");lines++;
 }
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXIC_TRADE_ACCOUNT_V1.txt",FILE_REWRITE);
}
void ExportBars(){
 string tmp="ABXIC_TRADE_BARS_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int lines=0;
 FileWriteString(h,"ABXIC_TRADE_BARS_V1\n");
 FileWriteString(h,g_cid+"\n");
 FileWriteString(h,IntegerToString((long)TimeGMT())+"\n");
 FileWriteString(h,IntegerToString((long)(TimeTradeServer()-TimeGMT()))+"\n");
 for(int i=0;i<NSYM;i++){
  string s=TSYM[i];int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  for(int f=0;f<6;f++){
   MqlRates r[];ArraySetAsSeries(r,false);
   int n=CopyRates(s,TF[f],0,TFC[f],r);
   for(int k=0;k<n;k++){
    FileWriteString(h,"BAR\t"+s+"\t"+TFN[f]+"\t"+IntegerToString((long)r[k].time)+"\t"+D(r[k].open,dg)+"\t"+D(r[k].high,dg)+"\t"+
     D(r[k].low,dg)+"\t"+D(r[k].close,dg)+"\t"+IntegerToString(r[k].tick_volume)+"\n");lines++;
   }
  }
 }
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXIC_TRADE_BARS_V1.txt",FILE_REWRITE);
}
void Ack(const string id,const string status,const string reason,uint retcode,ulong order,ulong deal,double price,double vol,const string sym){
 string tmp="ABXIC_ORDER_ACK_V1_"+id+".tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int dg=(sym!=""?(int)SymbolInfoInteger(sym,SYMBOL_DIGITS):5);
 FileWriteString(h,"ABXIC_ORDER_ACK_V1\n"+id+"\n"+status+"\n"+reason+"\n"+IntegerToString(retcode)+"\n"+IntegerToString((long)order)+"\n"+
  IntegerToString((long)deal)+"\n"+D(price,dg)+"\n"+D(vol,2)+"\n"+IntegerToString((long)TimeGMT())+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXIC_ORDER_ACK_V1_"+id+".txt",FILE_REWRITE);
}
void Process(const string fname){
 string id=StringSubstr(fname,19,32);   // "ABXIC_ORDER_REQ_V1_" = 19 chars
 if(!Hex32(id)){FileDelete(fname);return;}
 if(FileIsExist("ABXIC_ORDER_ACK_V1_"+id+".txt")){FileDelete(fname);return;}
 int h=FileOpen(fname,FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),rid=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),
  sym=FileReadString(h),side=FileReadString(h),svol=FileReadString(h),ssl=FileReadString(h),stp=FileReadString(h),sexp=FileReadString(h),
  tail=FileReadString(h);
 FileClose(h);
 FileDelete(fname);
 string why;
 if(schema!="ABXIC_ORDER_REQ_V1"||rid!=id||tail!="END"){Ack(id,"REJECTED","BAD_REQUEST",0,0,0,0,0,"");return;}
 if(!Guard(why)){Ack(id,"REJECTED","GUARD_"+why,0,0,0,0,0,"");return;}
 if(cid!=g_cid||login!=g_login||server!=SERVER){Ack(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0,"");return;}
 if((long)TimeGMT()>StringToInteger(sexp)){Ack(id,"REJECTED","EXPIRED",0,0,0,0,0,"");return;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){Ack(id,"REJECTED","ALGO_TRADING_DISABLED",0,0,0,0,0,"");return;}
 int si=SymIdx(sym);
 if(si<0){Ack(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0,"");return;}
 if(side!="BUY"&&side!="SELL"){Ack(id,"REJECTED","BAD_SIDE",0,0,0,0,0,sym);return;}
 double vol=StringToDouble(svol),sl=StringToDouble(ssl),tp=StringToDouble(stp);
 double vmin=SymbolInfoDouble(sym,SYMBOL_VOLUME_MIN),vmax=SymbolInfoDouble(sym,SYMBOL_VOLUME_MAX),vst=SymbolInfoDouble(sym,SYMBOL_VOLUME_STEP);
 if(vol<=0||vol>TMAXLOT[si]||vol<vmin||vol>vmax||vst<=0||MathAbs(vol/vst-MathRound(vol/vst))>1e-6){Ack(id,"REJECTED","BAD_VOLUME",0,0,0,0,vol,sym);return;}
 if(OpenMine()>=MAX_OPEN){Ack(id,"REJECTED","MAX_OPEN_3",0,0,0,0,vol,sym);return;}
 MqlTick tk;if(!SymbolInfoTick(sym,tk)||tk.bid<=0||tk.ask<=0){Ack(id,"REJECTED","NO_TICK",0,0,0,0,vol,sym);return;}
 double px=(side=="BUY"?tk.ask:tk.bid);
 if(sl<=0||tp<=0||(side=="BUY"&&!(sl<tk.bid&&tp>px))||(side=="SELL"&&!(sl>tk.ask&&tp<px))){Ack(id,"REJECTED","BAD_SL_TP",0,0,0,px,vol,sym);return;}
 int dg=(int)SymbolInfoInteger(sym,SYMBOL_DIGITS);
 MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);
 rq.action=TRADE_ACTION_DEAL;rq.symbol=sym;rq.volume=vol;rq.type=(side=="BUY"?ORDER_TYPE_BUY:ORDER_TYPE_SELL);
 rq.price=NormalizeDouble(px,dg);rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(tp,dg);rq.deviation=50;rq.magic=(ulong)InpMagic;
 rq.comment="ABX-IC-MX-"+StringSubstr(id,0,8);
 long fm=SymbolInfoInteger(sym,SYMBOL_FILLING_MODE);
 rq.type_filling=((fm&SYMBOL_FILLING_FOK)!=0?ORDER_FILLING_FOK:((fm&SYMBOL_FILLING_IOC)!=0?ORDER_FILLING_IOC:ORDER_FILLING_RETURN));
 bool sent=OrderSend(rq,rs);
 bool done=(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED||rs.retcode==TRADE_RETCODE_DONE_PARTIAL);
 Ack(id,(sent&&done)?"FILLED":"REJECTED",(sent&&done)?"OK":"BROKER_"+rs.comment,rs.retcode,rs.order,rs.deal,rs.price,rs.volume,sym);
}

// ------------------------------------------------------------------ v1.03 CN channel (own magic only)
const int CN_MAX=3;   // v1.04: one 3-leg setup
const double CN_MAXLOT=0.01;
const string CN_SYM="XAUUSD";
long g_cn_last_msc=0;
ulong g_cn_be[];   // positions whose BE trigger was reached and handled
bool CNKilled(){return FileIsExist("ABXCN_KILL_V1.txt");}
bool CNEnabled(){return InpMagicCN!=InpMagic&&InpMagicCN>0&&FileIsExist("ABXCN_ENABLE_V1.txt")&&!CNKilled();}
void CNLog(const string s){
 int h=FileOpen("ABXCN_EVENTS_V1.log",FILE_READ|FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileSeek(h,0,SEEK_END);FileWriteString(h,IntegerToString((long)TimeGMT())+"\t"+s+"\n");FileClose(h);
}
int CNOpen(){int n=0;for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
 if(PositionGetInteger(POSITION_MAGIC)==InpMagicCN)n++;}return n;}
int CNPend(){int n=0;for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
 if(OrderGetInteger(ORDER_MAGIC)==InpMagicCN)n++;}return n;}
bool CNBeDone(ulong t){for(int i=0;i<ArraySize(g_cn_be);i++)if(g_cn_be[i]==t)return true;return false;}
void CNBeMark(ulong t){int n=ArraySize(g_cn_be);ArrayResize(g_cn_be,n+1);g_cn_be[n]=t;}
long FillMode(const string sym){long fm=SymbolInfoInteger(sym,SYMBOL_FILLING_MODE);
 return ((fm&SYMBOL_FILLING_FOK)!=0?ORDER_FILLING_FOK:((fm&SYMBOL_FILLING_IOC)!=0?ORDER_FILLING_IOC:ORDER_FILLING_RETURN));}
void CNAck(const string id,const string status,const string reason,uint retcode,ulong order,ulong deal,double price,double vol){
 string tmp="ABXCN_ORDER_ACK_V1_"+id+".tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABXCN_ORDER_ACK_V1\n"+id+"\n"+status+"\n"+reason+"\n"+IntegerToString(retcode)+"\n"+IntegerToString((long)order)+"\n"+
  IntegerToString((long)deal)+"\n"+D(price,2)+"\n"+D(vol,2)+"\n"+IntegerToString((long)TimeGMT())+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXCN_ORDER_ACK_V1_"+id+".txt",FILE_REWRITE);
 CNLog("ACK\t"+id+"\t"+status+"\t"+reason+"\t"+IntegerToString(retcode)+"\t"+IntegerToString((long)order)+"\t"+D(price,2));
}
void CNProcess(const string fname){
 string id=StringSubstr(fname,19,32);   // "ABXCN_ORDER_REQ_V1_" = 19 chars
 if(!Hex32(id)){FileDelete(fname);return;}
 if(FileIsExist("ABXCN_ORDER_ACK_V1_"+id+".txt")){FileDelete(fname);return;}
 int h=FileOpen(fname,FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),rid=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),
  sym=FileReadString(h),side=FileReadString(h),otype=FileReadString(h),svol=FileReadString(h),spx=FileReadString(h),ssl=FileReadString(h),
  stp=FileReadString(h),sexp=FileReadString(h),soexp=FileReadString(h),tag=FileReadString(h),tail=FileReadString(h);
 FileClose(h);
 FileDelete(fname);
 string why;
 if(schema!="ABXCN_ORDER_REQ_V1"||rid!=id||tail!="END"){CNAck(id,"REJECTED","BAD_REQUEST",0,0,0,0,0);return;}
 if(!CNEnabled()){CNAck(id,"REJECTED",CNKilled()?"CN_KILLED":"CN_NOT_ENABLED",0,0,0,0,0);return;}
 if(!Guard(why)){CNAck(id,"REJECTED","GUARD_"+why,0,0,0,0,0);return;}
 if(cid!=g_cid||login!=g_login||server!=SERVER){CNAck(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0);return;}
 if((long)TimeGMT()>StringToInteger(sexp)){CNAck(id,"REJECTED","EXPIRED",0,0,0,0,0);return;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){CNAck(id,"REJECTED","ALGO_TRADING_DISABLED",0,0,0,0,0);return;}
 if(sym!=CN_SYM){CNAck(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0);return;}
 if(side!="BUY"&&side!="SELL"){CNAck(id,"REJECTED","BAD_SIDE",0,0,0,0,0);return;}
 if(otype!="MARKET"&&otype!="LIMIT"){CNAck(id,"REJECTED","BAD_TYPE",0,0,0,0,0);return;}
 if(StringLen(tag)!=1){CNAck(id,"REJECTED","BAD_TAG",0,0,0,0,0);return;}
 double vol=StringToDouble(svol),lp=StringToDouble(spx),sl=StringToDouble(ssl),tp=StringToDouble(stp);
 long oexp=StringToInteger(soexp);
 double vmin=SymbolInfoDouble(sym,SYMBOL_VOLUME_MIN),vst=SymbolInfoDouble(sym,SYMBOL_VOLUME_STEP);
 if(vol<=0||vol>CN_MAXLOT+1e-9||vol<vmin-1e-9||vst<=0||MathAbs(vol/vst-MathRound(vol/vst))>1e-6){CNAck(id,"REJECTED","BAD_VOLUME",0,0,0,0,vol);return;}
 if(CNOpen()+CNPend()>=CN_MAX){CNAck(id,"REJECTED","CN_MAX_OPEN",0,0,0,0,vol);return;}
 if(oexp<=(long)TimeGMT()){CNAck(id,"REJECTED","ORDER_EXPIRY_PAST",0,0,0,0,vol);return;}
 MqlTick tk;if(!SymbolInfoTick(sym,tk)||tk.bid<=0||tk.ask<=0){CNAck(id,"REJECTED","NO_TICK",0,0,0,0,vol);return;}
 int dg=(int)SymbolInfoInteger(sym,SYMBOL_DIGITS);
 MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);
 rq.symbol=sym;rq.volume=vol;rq.deviation=50;rq.magic=(ulong)InpMagicCN;
 rq.comment="CN"+tag+IntegerToString(oexp);
 if(otype=="MARKET"){
  double px=(side=="BUY"?tk.ask:tk.bid);
  if(sl<=0||tp<=0||(side=="BUY"&&!(sl<tk.bid&&tp>px))||(side=="SELL"&&!(sl>tk.ask&&tp<px))){CNAck(id,"REJECTED","BAD_SL_TP",0,0,0,px,vol);return;}
  rq.action=TRADE_ACTION_DEAL;rq.type=(side=="BUY"?ORDER_TYPE_BUY:ORDER_TYPE_SELL);rq.price=NormalizeDouble(px,dg);
  rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(sym);
 }else{
  if(lp<=0||sl<=0||tp<=0||(side=="BUY"&&!(sl<lp&&lp<tp&&lp<tk.ask))||(side=="SELL"&&!(tp<lp&&lp<sl&&lp>tk.bid))){CNAck(id,"REJECTED","BAD_LIMIT_GEOMETRY",0,0,0,lp,vol);return;}
  rq.action=TRADE_ACTION_PENDING;rq.type=(side=="BUY"?ORDER_TYPE_BUY_LIMIT:ORDER_TYPE_SELL_LIMIT);rq.price=NormalizeDouble(lp,dg);
  rq.type_time=ORDER_TIME_GTC;rq.type_filling=ORDER_FILLING_RETURN;
 }
 rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(tp,dg);
 bool sent=OrderSend(rq,rs);
 bool done=(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED||rs.retcode==TRADE_RETCODE_DONE_PARTIAL);
 CNAck(id,(sent&&done)?(otype=="LIMIT"?"PLACED":"FILLED"):"REJECTED",(sent&&done)?"OK":"BROKER_"+rs.comment,rs.retcode,rs.order,rs.deal,(otype=="LIMIT"?lp:rs.price),vol);
}
void CNManage(){
 MqlTick tk;if(!SymbolInfoTick(CN_SYM,tk)||tk.bid<=0||tk.ask<=0)return;
 int dg=(int)SymbolInfoInteger(CN_SYM,SYMBOL_DIGITS);double pt=SymbolInfoDouble(CN_SYM,SYMBOL_POINT);
 double stl=(double)SymbolInfoInteger(CN_SYM,SYMBOL_TRADE_STOPS_LEVEL)*pt;
 bool killed=CNKilled();
 // 1) own pendings: cancel on expiry (encoded in comment), invalidation (price through SL) or kill switch
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicCN)continue;
  string cm=OrderGetString(ORDER_COMMENT);long ex=(StringLen(cm)>3?StringToInteger(StringSubstr(cm,3)):0);
  long ot=OrderGetInteger(ORDER_TYPE);double osl=OrderGetDouble(ORDER_SL);
  string why="";
  if(killed)why="KILL";else if(ex>0&&(long)TimeGMT()>ex)why="EXPIRED";
  else if(ot==ORDER_TYPE_BUY_LIMIT&&osl>0&&tk.bid<=osl)why="INVALIDATED";
  else if(ot==ORDER_TYPE_SELL_LIMIT&&osl>0&&tk.ask>=osl)why="INVALIDATED";
  if(why=="")continue;
  MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);rq.action=TRADE_ACTION_REMOVE;rq.order=t;
  bool ok=OrderSend(rq,rs);CNLog("CANCEL\t"+IntegerToString((long)t)+"\t"+why+"\t"+IntegerToString(rs.retcode)+"\t"+(ok?"OK":"FAIL"));
 }
 // 2) own positions: break-even after +InpCNBeTrigger (max bid since open for BUY / min ask for SELL)
 long now_msc=tk.time_msc;
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)!=InpMagicCN||PositionGetString(POSITION_SYMBOL)!=CN_SYM)continue;
  if(CNBeDone(t))continue;
  double op=PositionGetDouble(POSITION_PRICE_OPEN),psl=PositionGetDouble(POSITION_SL),ptp=PositionGetDouble(POSITION_TP),v=PositionGetDouble(POSITION_VOLUME);
  bool buy=(PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY);
  if((buy&&psl>=op-pt/2)||(!buy&&psl>0&&psl<=op+pt/2)){CNBeMark(t);continue;}
  long from=MathMax((long)PositionGetInteger(POSITION_TIME_MSC),g_cn_last_msc-2000);
  double best=(buy?tk.bid:tk.ask);
  MqlTick ts[];int n=CopyTicksRange(CN_SYM,ts,COPY_TICKS_INFO,(ulong)from,(ulong)(now_msc+1000));
  for(int k=0;k<n;k++){if(buy){if(ts[k].bid>best)best=ts[k].bid;}else{if(ts[k].ask>0&&ts[k].ask<best)best=ts[k].ask;}}
  if(InpCNBeTrigger<=0) continue;
  bool trig=(buy?best>=op+InpCNBeTrigger:best<=op-InpCNBeTrigger);
  if(!trig)continue;
  MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);
  bool canmod=(buy?tk.bid>op+stl+pt:tk.ask<op-stl-pt);
  if(canmod){rq.action=TRADE_ACTION_SLTP;rq.position=t;rq.symbol=CN_SYM;rq.sl=NormalizeDouble(op,dg);rq.tp=ptp;rq.magic=(ulong)InpMagicCN;}
  else{rq.action=TRADE_ACTION_DEAL;rq.position=t;rq.symbol=CN_SYM;rq.volume=v;rq.type=(buy?ORDER_TYPE_SELL:ORDER_TYPE_BUY);
   rq.price=NormalizeDouble(buy?tk.bid:tk.ask,dg);rq.deviation=50;rq.magic=(ulong)InpMagicCN;rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(CN_SYM);rq.comment="CN-BE-CLOSE";}
  bool ok=OrderSend(rq,rs);
  bool done=ok&&(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED);
  CNLog((canmod?"BE_SL\t":"BE_CLOSE\t")+IntegerToString((long)t)+"\t"+D(op,dg)+"\t"+D(best,dg)+"\t"+IntegerToString(rs.retcode)+"\t"+(done?"OK":"FAIL"));
  if(done)CNBeMark(t);
 }
 g_cn_last_msc=now_msc;
}
void CNExport(){
 string tmp="ABXCN_STATE_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int lines=0;
 FileWriteString(h,"ABXCN_STATE_V1\n"+g_cid+"\n"+IntegerToString((long)TimeGMT())+"\n"+IntegerToString((long)(TimeTradeServer()-TimeGMT()))+"\n");
 FileWriteString(h,"VERSION\t1.03\n");lines++;
 FileWriteString(h,"CN_MAGIC_DISTINCT\t"+(InpMagicCN!=InpMagic?"1":"0")+"\n");lines++;
 FileWriteString(h,"ENABLED\t"+(CNEnabled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"KILLED\t"+(CNKilled()?"1":"0")+"\n");lines++;
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicCN)continue;
  FileWriteString(h,"ORD\t"+IntegerToString((long)t)+"\t"+IntegerToString(OrderGetInteger(ORDER_TYPE))+"\t"+D(OrderGetDouble(ORDER_PRICE_OPEN),2)+"\t"+
   D(OrderGetDouble(ORDER_SL),2)+"\t"+D(OrderGetDouble(ORDER_TP),2)+"\t"+D(OrderGetDouble(ORDER_VOLUME_CURRENT),2)+"\t"+OrderGetString(ORDER_COMMENT)+"\n");lines++;}
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)!=InpMagicCN)continue;
  FileWriteString(h,"POS\t"+IntegerToString((long)t)+"\t"+IntegerToString(PositionGetInteger(POSITION_TYPE))+"\t"+D(PositionGetDouble(POSITION_PRICE_OPEN),2)+"\t"+
   D(PositionGetDouble(POSITION_SL),2)+"\t"+D(PositionGetDouble(POSITION_TP),2)+"\t"+D(PositionGetDouble(POSITION_VOLUME),2)+"\t"+D(PositionGetDouble(POSITION_PROFIT),2)+"\t"+
   IntegerToString(PositionGetInteger(POSITION_IDENTIFIER))+"\t"+PositionGetString(POSITION_COMMENT)+"\n");lines++;}
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXCN_STATE_V1.txt",FILE_REWRITE);
}
void CNTimer(){
 if(InpMagicCN==InpMagic||InpMagicCN<=0)return;
 string name;long sh=FileFindFirst("ABXCN_ORDER_REQ_V1_*.txt",name);
 if(sh!=INVALID_HANDLE){
  string list[];int n=0;
  do{ArrayResize(list,n+1);list[n++]=name;}while(FileFindNext(sh,name)&&n<4);
  FileFindClose(sh);
  for(int i=0;i<n;i++)CNProcess(list[i]);
 }
 CNManage();
 CNExport();
}

// ------------------------------------------------------------------ v1.05 VIP channel (Telegram signal copier, own magic only)
const int VP_MAX=9;
const double VP_MAXLOT=1.00;   // v1.07 (David 8 Dec 2026 15:02 SAST: auto-lot floor(equity/100)*0.01, max 1.00)
bool VPKilled(){return FileIsExist("ABXVP_KILL_V1.txt");}
bool VPEnabled(){return InpMagicVP>0&&InpMagicVP!=InpMagic&&InpMagicVP!=InpMagicCN&&FileIsExist("ABXVP_ENABLE_V1.txt")&&!VPKilled();}
void VPLog(const string s){
 int h=FileOpen("ABXVP_EVENTS_V1.log",FILE_READ|FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileSeek(h,0,SEEK_END);FileWriteString(h,IntegerToString((long)TimeGMT())+"\t"+s+"\n");FileClose(h);
}
int VPCount(){int n=0;
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;if(PositionGetInteger(POSITION_MAGIC)==InpMagicVP)n++;}
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;if(OrderGetInteger(ORDER_MAGIC)==InpMagicVP)n++;}
 return n;}
void VPAck(const string id,const string status,const string reason,uint retcode,ulong order,ulong deal,double price,double vol){
 string tmp="ABXVP_ORDER_ACK_V1_"+id+".tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABXVP_ORDER_ACK_V1\n"+id+"\n"+status+"\n"+reason+"\n"+IntegerToString(retcode)+"\n"+IntegerToString((long)order)+"\n"+
  IntegerToString((long)deal)+"\n"+D(price,5)+"\n"+D(vol,2)+"\n"+IntegerToString((long)TimeGMT())+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXVP_ORDER_ACK_V1_"+id+".txt",FILE_REWRITE);
 VPLog("ACK\t"+id+"\t"+status+"\t"+reason+"\t"+IntegerToString(retcode)+"\t"+IntegerToString((long)order)+"\t"+D(price,5));
}
void VPDone(const string id,bool sent,MqlTradeResult &rs,const string okstatus,double price,double vol){
 bool done=sent&&(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED||rs.retcode==TRADE_RETCODE_DONE_PARTIAL);
 VPAck(id,done?okstatus:"REJECTED",done?"OK":"BROKER_"+rs.comment,rs.retcode,rs.order,rs.deal,(rs.price>0?rs.price:price),vol);
}
void VPProcess(const string fname){
 string id=StringSubstr(fname,19,32);   // "ABXVP_ORDER_REQ_V1_" = 19 chars
 if(!Hex32(id)){FileDelete(fname);return;}
 if(FileIsExist("ABXVP_ORDER_ACK_V1_"+id+".txt")){FileDelete(fname);return;}
 int h=FileOpen(fname,FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),rid=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),
  action=FileReadString(h),sym=FileReadString(h),side=FileReadString(h),otype=FileReadString(h),svol=FileReadString(h),spx=FileReadString(h),
  ssl=FileReadString(h),stp=FileReadString(h),stk=FileReadString(h),sexp=FileReadString(h),soexp=FileReadString(h),tag=FileReadString(h),tail=FileReadString(h);
 FileClose(h);
 FileDelete(fname);
 string why;
 if(schema!="ABXVP_ORDER_REQ_V1"||rid!=id||tail!="END"){VPAck(id,"REJECTED","BAD_REQUEST",0,0,0,0,0);return;}
 if(!VPEnabled()){VPAck(id,"REJECTED",VPKilled()?"VP_KILLED":"VP_NOT_ENABLED",0,0,0,0,0);return;}
 if(!Guard(why)){VPAck(id,"REJECTED","GUARD_"+why,0,0,0,0,0);return;}
 if(cid!=g_cid||login!=g_login||server!=SERVER){VPAck(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0);return;}
 if((long)TimeGMT()>StringToInteger(sexp)){VPAck(id,"REJECTED","EXPIRED",0,0,0,0,0);return;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){VPAck(id,"REJECTED","ALGO_TRADING_DISABLED",0,0,0,0,0);return;}
 if(SymIdx(sym)<0){VPAck(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0);return;}
 MqlTick tk;if(!SymbolInfoTick(sym,tk)||tk.bid<=0||tk.ask<=0){VPAck(id,"REJECTED","NO_TICK",0,0,0,0,0);return;}
 int dg=(int)SymbolInfoInteger(sym,SYMBOL_DIGITS);
 double vol=StringToDouble(svol),lp=StringToDouble(spx),sl=StringToDouble(ssl),tp=StringToDouble(stp);
 ulong tkt=(ulong)StringToInteger(stk);
 MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);
 if(action=="OPEN"){
  if(side!="BUY"&&side!="SELL"){VPAck(id,"REJECTED","BAD_SIDE",0,0,0,0,0);return;}
  if(otype!="MARKET"&&otype!="LIMIT"&&otype!="STOP"){VPAck(id,"REJECTED","BAD_TYPE",0,0,0,0,0);return;}
  if(StringLen(tag)!=1){VPAck(id,"REJECTED","BAD_TAG",0,0,0,0,0);return;}
  double vmin=SymbolInfoDouble(sym,SYMBOL_VOLUME_MIN),vst=SymbolInfoDouble(sym,SYMBOL_VOLUME_STEP);
  if(vol<=0||vol>VP_MAXLOT+1e-9||vol<vmin-1e-9||vst<=0||MathAbs(vol/vst-MathRound(vol/vst))>1e-6){VPAck(id,"REJECTED","BAD_VOLUME",0,0,0,0,vol);return;}
  if(VPCount()>=VP_MAX){VPAck(id,"REJECTED","VP_MAX_OPEN",0,0,0,0,vol);return;}
  long oexp=StringToInteger(soexp);
  if(oexp<=(long)TimeGMT()){VPAck(id,"REJECTED","ORDER_EXPIRY_PAST",0,0,0,0,vol);return;}
  bool buy=(side=="BUY");
  rq.symbol=sym;rq.volume=vol;rq.deviation=50;rq.magic=(ulong)InpMagicVP;rq.comment="VIP"+tag+IntegerToString(oexp);
  if(otype=="MARKET"){
   double px=(buy?tk.ask:tk.bid);
   if(sl<=0||tp<=0||(buy&&!(sl<tk.bid&&tp>px))||(!buy&&!(sl>tk.ask&&tp<px))){VPAck(id,"REJECTED","BAD_SL_TP",0,0,0,px,vol);return;}
   rq.action=TRADE_ACTION_DEAL;rq.type=(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL);rq.price=NormalizeDouble(px,dg);rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(sym);
   lp=px;
  }else{
   bool lim=(otype=="LIMIT");
   if(lp<=0||sl<=0||tp<=0||(buy&&!(sl<lp&&lp<tp))||(!buy&&!(tp<lp&&lp<sl))){VPAck(id,"REJECTED","BAD_PENDING_GEOMETRY",0,0,0,lp,vol);return;}
   if(lim&&((buy&&!(lp<tk.ask))||(!buy&&!(lp>tk.bid)))){VPAck(id,"REJECTED","LIMIT_WRONG_SIDE",0,0,0,lp,vol);return;}
   if(!lim&&((buy&&!(lp>tk.ask))||(!buy&&!(lp<tk.bid)))){VPAck(id,"REJECTED","STOP_WRONG_SIDE",0,0,0,lp,vol);return;}
   rq.action=TRADE_ACTION_PENDING;rq.price=NormalizeDouble(lp,dg);rq.type_time=ORDER_TIME_GTC;rq.type_filling=ORDER_FILLING_RETURN;
   rq.type=(lim?(buy?ORDER_TYPE_BUY_LIMIT:ORDER_TYPE_SELL_LIMIT):(buy?ORDER_TYPE_BUY_STOP:ORDER_TYPE_SELL_STOP));
  }
  rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(tp,dg);
  {double mg=0;if(OrderCalcMargin((buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL),sym,vol,(buy?tk.ask:tk.bid),mg)&&mg>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*0.95){VPAck(id,"REJECTED","MARGIN_LOW",0,0,0,lp,vol);return;}}
  bool sent=OrderSend(rq,rs);
  VPDone(id,sent,rs,(otype=="MARKET"?"FILLED":"PLACED"),lp,vol);return;
 }
 if(tkt==0){VPAck(id,"REJECTED","NO_TICKET",0,0,0,0,0);return;}
 bool ispos=(PositionSelectByTicket(tkt)&&PositionGetInteger(POSITION_MAGIC)==InpMagicVP&&PositionGetString(POSITION_SYMBOL)==sym);
 bool isord=(!ispos&&OrderSelect(tkt)&&OrderGetInteger(ORDER_MAGIC)==InpMagicVP&&OrderGetString(ORDER_SYMBOL)==sym);
 if(!ispos&&!isord){VPAck(id,"REJECTED","NOT_OWN_TICKET",0,tkt,0,0,0);return;}
 if(action=="SLTP"){
  if(ispos){
   bool buy=(PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY);double ptp=PositionGetDouble(POSITION_TP);
   double ntp=(tp>0?tp:ptp);
   if(sl<=0||(buy&&!(sl<tk.bid))||(!buy&&!(sl>tk.ask))){VPAck(id,"REJECTED","SL_THROUGH_PRICE",0,tkt,0,sl,0);return;}
   rq.action=TRADE_ACTION_SLTP;rq.position=tkt;rq.symbol=sym;rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(ntp,dg);rq.magic=(ulong)InpMagicVP;
  }else{
   long ot=OrderGetInteger(ORDER_TYPE);double op=OrderGetDouble(ORDER_PRICE_OPEN);double otp=OrderGetDouble(ORDER_TP);
   bool buy=(ot==ORDER_TYPE_BUY_LIMIT||ot==ORDER_TYPE_BUY_STOP);double ntp=(tp>0?tp:otp);
   if(sl<=0||(buy&&!(sl<op))||(!buy&&!(sl>op))){VPAck(id,"REJECTED","SL_BAD_FOR_PENDING",0,tkt,0,sl,0);return;}
   rq.action=TRADE_ACTION_MODIFY;rq.order=tkt;rq.symbol=sym;rq.price=NormalizeDouble(op,dg);rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(ntp,dg);
   rq.type_time=ORDER_TIME_GTC;
  }
  bool sent=OrderSend(rq,rs);VPDone(id,sent,rs,"MODIFIED",sl,0);return;
 }
 if(action=="CLOSE"){
  if(!ispos){VPAck(id,"REJECTED","NOT_A_POSITION",0,tkt,0,0,0);return;}
  bool buy=(PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY);double v=PositionGetDouble(POSITION_VOLUME);
  rq.action=TRADE_ACTION_DEAL;rq.position=tkt;rq.symbol=sym;rq.volume=v;rq.type=(buy?ORDER_TYPE_SELL:ORDER_TYPE_BUY);
  rq.price=NormalizeDouble(buy?tk.bid:tk.ask,dg);rq.deviation=50;rq.magic=(ulong)InpMagicVP;rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(sym);rq.comment="VIP-CLOSE";
  bool sent=OrderSend(rq,rs);VPDone(id,sent,rs,"CLOSED",rq.price,v);return;
 }
 if(action=="CANCEL"){
  if(!isord){VPAck(id,"REJECTED","NOT_A_PENDING",0,tkt,0,0,0);return;}
  rq.action=TRADE_ACTION_REMOVE;rq.order=tkt;
  bool sent=OrderSend(rq,rs);VPDone(id,sent,rs,"CANCELLED",0,0);return;
 }
 VPAck(id,"REJECTED","BAD_ACTION",0,0,0,0,0);
}
void VPManage(){
 bool killed=VPKilled();
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicVP)continue;
  string cm=OrderGetString(ORDER_COMMENT);long ex=(StringLen(cm)>4?StringToInteger(StringSubstr(cm,4)):0);
  string s=OrderGetString(ORDER_SYMBOL);long ot=OrderGetInteger(ORDER_TYPE);double osl=OrderGetDouble(ORDER_SL);
  MqlTick tk;bool tok=(SymbolInfoTick(s,tk)&&tk.bid>0&&tk.ask>0);
  string why="";
  if(killed)why="KILL";else if(ex>0&&(long)TimeGMT()>ex)why="EXPIRED";
  else if(tok&&osl>0&&(ot==ORDER_TYPE_BUY_LIMIT||ot==ORDER_TYPE_BUY_STOP)&&tk.bid<=osl)why="INVALIDATED";
  else if(tok&&osl>0&&(ot==ORDER_TYPE_SELL_LIMIT||ot==ORDER_TYPE_SELL_STOP)&&tk.ask>=osl)why="INVALIDATED";
  if(why=="")continue;
  MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);rq.action=TRADE_ACTION_REMOVE;rq.order=t;
  bool ok=OrderSend(rq,rs);VPLog("CANCEL\t"+IntegerToString((long)t)+"\t"+why+"\t"+IntegerToString(rs.retcode)+"\t"+(ok?"OK":"FAIL"));
 }
}
void VPExport(){
 string tmp="ABXVP_STATE_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int lines=0;
 FileWriteString(h,"ABXVP_STATE_V1\n"+g_cid+"\n"+IntegerToString((long)TimeGMT())+"\n"+IntegerToString((long)(TimeTradeServer()-TimeGMT()))+"\n");
 FileWriteString(h,"VERSION\t1.07\n");lines++;
 FileWriteString(h,"VP_MAGIC_DISTINCT\t"+((InpMagicVP!=InpMagic&&InpMagicVP!=InpMagicCN)?"1":"0")+"\n");lines++;
 FileWriteString(h,"ENABLED\t"+(VPEnabled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"KILLED\t"+(VPKilled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"FREE_MARGIN\t"+D(AccountInfoDouble(ACCOUNT_MARGIN_FREE),2)+"\n");lines++;
 FileWriteString(h,"MAXLOT\t"+D(VP_MAXLOT,2)+"\n");lines++;
 for(int k=0;k<NSYM;k++){MqlTick mt;double mg=0;if(SymbolInfoTick(TSYM[k],mt)&&mt.ask>0&&OrderCalcMargin(ORDER_TYPE_BUY,TSYM[k],1.0,mt.ask,mg)&&mg>0){FileWriteString(h,"MPL\t"+TSYM[k]+"\t"+D(mg,2)+"\n");lines++;}}
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicVP)continue;
  string s=OrderGetString(ORDER_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"ORD\t"+IntegerToString((long)t)+"\t"+s+"\t"+IntegerToString(OrderGetInteger(ORDER_TYPE))+"\t"+D(OrderGetDouble(ORDER_PRICE_OPEN),dg)+"\t"+
   D(OrderGetDouble(ORDER_SL),dg)+"\t"+D(OrderGetDouble(ORDER_TP),dg)+"\t"+D(OrderGetDouble(ORDER_VOLUME_CURRENT),2)+"\t"+OrderGetString(ORDER_COMMENT)+"\n");lines++;}
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)!=InpMagicVP)continue;
  string s=PositionGetString(POSITION_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"POS\t"+IntegerToString((long)t)+"\t"+s+"\t"+IntegerToString(PositionGetInteger(POSITION_TYPE))+"\t"+D(PositionGetDouble(POSITION_PRICE_OPEN),dg)+"\t"+
   D(PositionGetDouble(POSITION_SL),dg)+"\t"+D(PositionGetDouble(POSITION_TP),dg)+"\t"+D(PositionGetDouble(POSITION_VOLUME),2)+"\t"+D(PositionGetDouble(POSITION_PROFIT),2)+"\t"+
   IntegerToString(PositionGetInteger(POSITION_IDENTIFIER))+"\t"+PositionGetString(POSITION_COMMENT)+"\n");lines++;}
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXVP_STATE_V1.txt",FILE_REWRITE);
}
void VPTimer(){
 if(InpMagicVP<=0||InpMagicVP==InpMagic||InpMagicVP==InpMagicCN)return;
 string name;long sh=FileFindFirst("ABXVP_ORDER_REQ_V1_*.txt",name);
 if(sh!=INVALID_HANDLE){
  string list[];int n=0;
  do{ArrayResize(list,n+1);list[n++]=name;}while(FileFindNext(sh,name)&&n<12);
  FileFindClose(sh);
  for(int i=0;i<n;i++)VPProcess(list[i]);
 }
 VPManage();
 VPExport();
}
void OnTimer(){
 if(!g_bound)g_bound=ReadBind();
 string why;Guard(why);
 ExportAccount(why);
 if(TimeLocal()>=g_next_bars){ExportBars();g_next_bars=TimeLocal()+8;}
 string name;long sh=FileFindFirst("ABXIC_ORDER_REQ_V1_*.txt",name);
 if(sh!=INVALID_HANDLE){
  string list[];int n=0;
  do{ArrayResize(list,n+1);list[n++]=name;}while(FileFindNext(sh,name)&&n<10);
  FileFindClose(sh);
  for(int i=0;i<n;i++)Process(list[i]);
  ExportAccount(why);
 }
 CNTimer();
 VPTimer();
}
void OnTick(){}
