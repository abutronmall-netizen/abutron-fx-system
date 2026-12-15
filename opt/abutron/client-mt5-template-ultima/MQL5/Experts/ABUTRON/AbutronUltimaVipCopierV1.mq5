// ABUTRON Ultima Markets LIVE VIP copier EA v1.01 (+ABXUG rule-guard channel, 10 Dec 2026; copier logic unchanged) (David Walker 9 Dec 2026 03:21 SAST: "Let it run on ultima markets also").
// Adapted from AbutronFPVipCopierV1 v1.01 (same ABXVP_* request/ack/state protocol, own magic only, cap 9 positions+pendings).
// LIVE account allowed ONLY when: terminal connected, ACCOUNT_LOGIN == root-written bind file login, server == bind server and starts
// with "UltimaMarkets-", company contains "ultima", trade mode REAL, and root writes ABXVP_ENABLE_V1.txt with no ABXVP_KILL_V1.txt.
// Gold symbol is resolved at start (XAUUSD first); the copier always speaks the canonical name "XAUUSD".
// Also writes the native session heartbeat used by the ABUTRON manager (ORDER_EA_VIP_COPIER, not a no-order script).
#property strict
#property version   "1.01"
input long   InpMagicVP=<num>;
const int    VP_MAX=9;
const double VP_MAXLOT=1.00;
const string CSYM="XAUUSD";
string g_cid="",g_login="",g_server="",g_mode="";
string g_nonce="",g_owner="";
string VSYM="";

string D(double v,int d){return DoubleToString(v,d);}
bool Hex32(const string s){
 if(StringLen(s)!=32)return false;
 for(int i=0;i<32;i++){ushort c=StringGetCharacter(s,i);if(!((c>=48&&c<=57)||(c>=97&&c<=102)))return false;}
 return true;
}
string Canon(const string s){return (s==VSYM?CSYM:s);}
long FillMode(const string sym){long fm=SymbolInfoInteger(sym,SYMBOL_FILLING_MODE);
 return ((fm&SYMBOL_FILLING_FOK)!=0?ORDER_FILLING_FOK:((fm&SYMBOL_FILLING_IOC)!=0?ORDER_FILLING_IOC:ORDER_FILLING_RETURN));}
bool ReadBind(){
 int h=FileOpen("ABXUM_TRADE_BIND_V1.txt",FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return false;
 string schema=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),mode=FileReadString(h);
 FileClose(h);
 if(schema!="ABXUM_TRADE_BIND_V1"||!Hex32(cid)||StringLen(login)<4||StringFind(server,"UltimaMarkets-")!=0||mode!="LIVE")return false;
 g_cid=cid;g_login=login;g_server=server;g_mode=mode;return true;
}
bool ReadChallenge(){
 int h=FileOpen("ABUTRON_MT5_CUSTOMER_CHALLENGE_V6.txt",FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return false;
 string schema=FileReadString(h),nonce=FileReadString(h),owner=FileReadString(h);
 FileClose(h);
 if(schema!="ABUTRON_MT5_CUSTOMER_V6"||!Hex32(nonce)||StringLen(owner)!=36)return false;
 g_nonce=nonce;g_owner=owner;return true;
}
void ResolveSymbol(){
 string c[]={"XAUUSD","XAUUSD.s","XAUUSD+","XAUUSD.std","XAUUSDm","GOLD"};
 for(int i=0;i<ArraySize(c);i++){bool custom=false;if(SymbolExist(c[i],custom)&&!custom){VSYM=c[i];SymbolSelect(VSYM,true);return;}}
 VSYM="";
}
bool CompanyOK(){string co=AccountInfoString(ACCOUNT_COMPANY);StringToLower(co);return StringFind(co,"ultima")>=0;}
bool Guard(string &why){
 if(StringLen(g_cid)!=32&&!ReadBind()){why="NO_BIND";return false;}
 if(!TerminalInfoInteger(TERMINAL_CONNECTED)){why="TERMINAL_NOT_CONNECTED";return false;}
 if(IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))!=g_login){why="LOGIN_MISMATCH";return false;}
 if(AccountInfoString(ACCOUNT_SERVER)!=g_server){why="WRONG_SERVER";return false;}
 if(!CompanyOK()){why="WRONG_COMPANY";return false;}
 if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_REAL){why="NOT_REAL";return false;}
 if(VSYM==""){ResolveSymbol();if(VSYM==""){why="NO_GOLD_SYMBOL";return false;}}
 why="OK";return true;
}
void Heartbeat(){
 if(g_nonce==""&&!ReadChallenge())return;
 string why;if(!Guard(why))return;
 string tmp="ABUTRON_SESSION_HEARTBEAT_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABUTRON_MT5_NATIVE_HEARTBEAT_V1\r\n"+g_nonce+"\r\n"+g_owner+"\r\nULTIMA_MARKETS\r\n"+g_server+"\r\nLIVE\r\nCONNECTED\r\nORDER_EA_VIP_COPIER\r\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABUTRON_SESSION_HEARTBEAT_V1_"+g_nonce+".txt",FILE_REWRITE);
}
int OnInit(){
 ReadBind();ReadChallenge();ResolveSymbol();
 EventSetTimer(2);
 return INIT_SUCCEEDED;
}
void OnDeinit(const int reason){EventKillTimer();}
void OnTick(){}

bool VPKilled(){return FileIsExist("ABXVP_KILL_V1.txt");}
bool VPEnabled(){return InpMagicVP>0&&FileIsExist("ABXVP_ENABLE_V1.txt")&&!VPKilled();}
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
 string id=StringSubstr(fname,19,32);
 if(!Hex32(id)){FileDelete(fname);return;}
 if(FileIsExist("ABXVP_ORDER_ACK_V1_"+id+".txt")){FileDelete(fname);return;}
 int h=FileOpen(fname,FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),rid=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),
  action=FileReadString(h),rsym=FileReadString(h),side=FileReadString(h),otype=FileReadString(h),svol=FileReadString(h),spx=FileReadString(h),
  ssl=FileReadString(h),stp=FileReadString(h),stk=FileReadString(h),sexp=FileReadString(h),soexp=FileReadString(h),tag=FileReadString(h),tail=FileReadString(h);
 FileClose(h);
 FileDelete(fname);
 string why;
 if(schema!="ABXVP_ORDER_REQ_V1"||rid!=id||tail!="END"){VPAck(id,"REJECTED","BAD_REQUEST",0,0,0,0,0);return;}
 if(!VPEnabled()){VPAck(id,"REJECTED",VPKilled()?"VP_KILLED":"VP_NOT_ENABLED",0,0,0,0,0);return;}
 if(!Guard(why)){VPAck(id,"REJECTED","GUARD_"+why,0,0,0,0,0);return;}
 if(cid!=g_cid||login!=g_login||server!=g_server){VPAck(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0);return;}
 if((long)TimeGMT()>StringToInteger(sexp)){VPAck(id,"REJECTED","EXPIRED",0,0,0,0,0);return;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){VPAck(id,"REJECTED","ALGO_TRADING_DISABLED",0,0,0,0,0);return;}
 if(rsym!=CSYM&&rsym!=VSYM){VPAck(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0);return;}
 string sym=VSYM;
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
 if(StringLen(g_cid)!=32&&!ReadBind())return;
 string tmp="ABXVP_STATE_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int lines=0;
 FileWriteString(h,"ABXVP_STATE_V1\n"+g_cid+"\n"+IntegerToString((long)TimeGMT())+"\n"+IntegerToString((long)(TimeTradeServer()-TimeGMT()))+"\n");
 FileWriteString(h,"VERSION\tUM1.00\n");lines++;
 FileWriteString(h,"VP_MAGIC_DISTINCT\t"+(InpMagicVP>0?"1":"0")+"\n");lines++;
 FileWriteString(h,"ENABLED\t"+(VPEnabled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"KILLED\t"+(VPKilled()?"1":"0")+"\n");lines++;
 string gw;bool gok=Guard(gw);
 FileWriteString(h,"GUARD\t"+(gok?"OK":gw)+"\n");lines++;
 FileWriteString(h,"SERVER\t"+AccountInfoString(ACCOUNT_SERVER)+"\n");lines++;
 FileWriteString(h,"TRADE_MODE\t"+(AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_REAL?"LIVE":(AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO?"DEMO":"OTHER"))+"\n");lines++;
 FileWriteString(h,"CURRENCY\t"+AccountInfoString(ACCOUNT_CURRENCY)+"\n");lines++;
 FileWriteString(h,"GOLD_SYMBOL\t"+VSYM+"\n");lines++;
 FileWriteString(h,"TERM_TRADE_ALLOWED\t"+(TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)?"1":"0")+"\n");lines++;
 FileWriteString(h,"ACCT_TRADE_EXPERT\t"+(AccountInfoInteger(ACCOUNT_TRADE_EXPERT)?"1":"0")+"\n");lines++;
 FileWriteString(h,"EQUITY\t"+D(AccountInfoDouble(ACCOUNT_EQUITY),2)+"\n");lines++;
 FileWriteString(h,"BALANCE\t"+D(AccountInfoDouble(ACCOUNT_BALANCE),2)+"\n");lines++;
 FileWriteString(h,"MAXLOT\t"+D(VP_MAXLOT,2)+"\n");lines++;
 FileWriteString(h,"FREE_MARGIN\t"+D(AccountInfoDouble(ACCOUNT_MARGIN_FREE),2)+"\n");lines++;
 MqlTick stk;
 if(VSYM!=""&&SymbolInfoTick(VSYM,stk)&&stk.bid>0&&stk.ask>0){
  double mg=0;if(OrderCalcMargin(ORDER_TYPE_BUY,VSYM,1.0,stk.ask,mg)&&mg>0){FileWriteString(h,"MPL\t"+CSYM+"\t"+D(mg,2)+"\n");lines++;}
  int dg=(int)SymbolInfoInteger(VSYM,SYMBOL_DIGITS);
  FileWriteString(h,"SPEC\t"+CSYM+"\t"+IntegerToString(dg)+"\t"+D(stk.bid,dg)+"\t"+D(stk.ask,dg)+"\t"+
   D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_CONTRACT_SIZE),2)+"\t"+IntegerToString((long)SymbolInfoInteger(VSYM,SYMBOL_TRADE_STOPS_LEVEL))+"\t"+IntegerToString((long)SymbolInfoInteger(VSYM,SYMBOL_TRADE_FREEZE_LEVEL))+"\t"+
   D(SymbolInfoDouble(VSYM,SYMBOL_VOLUME_MIN),2)+"\t"+D(SymbolInfoDouble(VSYM,SYMBOL_VOLUME_STEP),2)+"\t"+D(SymbolInfoDouble(VSYM,SYMBOL_VOLUME_MAX),2)+"\t"+IntegerToString((long)SymbolInfoInteger(VSYM,SYMBOL_FILLING_MODE))+"\t"+D(SymbolInfoDouble(VSYM,SYMBOL_POINT),5)+"\n");lines++;
 }
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicVP)continue;
  string s=OrderGetString(ORDER_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"ORD\t"+IntegerToString((long)t)+"\t"+Canon(s)+"\t"+IntegerToString(OrderGetInteger(ORDER_TYPE))+"\t"+D(OrderGetDouble(ORDER_PRICE_OPEN),dg)+"\t"+
   D(OrderGetDouble(ORDER_SL),dg)+"\t"+D(OrderGetDouble(ORDER_TP),dg)+"\t"+D(OrderGetDouble(ORDER_VOLUME_CURRENT),2)+"\t"+OrderGetString(ORDER_COMMENT)+"\n");lines++;}
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)!=InpMagicVP)continue;
  string s=PositionGetString(POSITION_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"POS\t"+IntegerToString((long)t)+"\t"+Canon(s)+"\t"+IntegerToString(PositionGetInteger(POSITION_TYPE))+"\t"+D(PositionGetDouble(POSITION_PRICE_OPEN),dg)+"\t"+
   D(PositionGetDouble(POSITION_SL),dg)+"\t"+D(PositionGetDouble(POSITION_TP),dg)+"\t"+D(PositionGetDouble(POSITION_VOLUME),2)+"\t"+D(PositionGetDouble(POSITION_PROFIT),2)+"\t"+
   IntegerToString(PositionGetInteger(POSITION_IDENTIFIER))+"\t"+PositionGetString(POSITION_COMMENT)+"\n");lines++;}
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXVP_STATE_V1.txt",FILE_REWRITE);
}
// ---------------------------------------------------------------------------------------------------------------------
// ABXUG Ultima RULE GUARD channel v1 (David Walker 10 Dec 2026 15:03 SAST: "Do all three, including the Ultima guard").
// Lets root's abutron-ultima-guard.service enforce David's own rules on ANY position of this account (manual included).
// It can ONLY (a) close one whole existing position or (b) set an SL on a position whose SL is 0. It never opens, never
// moves or widens an existing SL and never touches TP. Needs root's ABXUG_ENABLE_V1.txt (guard kill switch); it is
// independent of the VIP copier's ABXVP_ENABLE/ABXVP_KILL flags, which keep governing the copier exactly as before.
// Also exports every position (all magics) and the last 2 days of deals to ABXUG_STATE_V1.txt (read-only snapshot).
// ---------------------------------------------------------------------------------------------------------------------
bool UGEnabled(){return FileIsExist("ABXUG_ENABLE_V1.txt");}
string UGClean(string s){StringReplace(s,"\t"," ");StringReplace(s,"\n"," ");StringReplace(s,"\r"," ");return s;}
long UGOffset(){long off=(long)(TimeTradeServer()-TimeGMT());return (long)MathRound(off/900.0)*900;}
void UGLog(const string s){
 int h=FileOpen("ABXUG_EVENTS_V1.log",FILE_READ|FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileSeek(h,0,SEEK_END);FileWriteString(h,IntegerToString((long)TimeGMT())+"\t"+s+"\n");FileClose(h);
}
void UGAck(const string id,const string status,const string reason,uint retcode,ulong tkt,double price){
 string tmp="ABXUG_ACK_V1_"+id+".tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABXUG_ACK_V1\n"+id+"\n"+status+"\n"+reason+"\n"+IntegerToString(retcode)+"\n"+IntegerToString((long)tkt)+"\n"+D(price,5)+"\n"+IntegerToString((long)TimeGMT())+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXUG_ACK_V1_"+id+".txt",FILE_REWRITE);
 UGLog("ACK\t"+id+"\t"+status+"\t"+reason+"\t"+IntegerToString(retcode)+"\t"+IntegerToString((long)tkt));
}
void UGProcess(const string fname){
 string id=StringSubstr(fname,13,32);
 if(!Hex32(id)){FileDelete(fname);return;}
 if(FileIsExist("ABXUG_ACK_V1_"+id+".txt")){FileDelete(fname);return;}
 int h=FileOpen(fname,FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),rid=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),
  action=FileReadString(h),stk=FileReadString(h),sside=FileReadString(h),svol=FileReadString(h),ssl=FileReadString(h),sexp=FileReadString(h),tail=FileReadString(h);
 FileClose(h);
 FileDelete(fname);
 string why;
 ulong tkt=(ulong)StringToInteger(stk);
 if(schema!="ABXUG_REQ_V1"||rid!=id||tail!="END"){UGAck(id,"REJECTED","BAD_REQUEST",0,tkt,0);return;}
 if(!UGEnabled()){UGAck(id,"REJECTED","UG_NOT_ENABLED",0,tkt,0);return;}
 if(!Guard(why)){UGAck(id,"REJECTED","GUARD_"+why,0,tkt,0);return;}
 if(cid!=g_cid||login!=g_login||server!=g_server){UGAck(id,"REJECTED","IDENTITY_MISMATCH",0,tkt,0);return;}
 if((long)TimeGMT()>StringToInteger(sexp)){UGAck(id,"REJECTED","EXPIRED",0,tkt,0);return;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){UGAck(id,"REJECTED","ALGO_TRADING_DISABLED",0,tkt,0);return;}
 if(tkt==0||!PositionSelectByTicket(tkt)){UGAck(id,"REJECTED","NOT_A_POSITION",0,tkt,0);return;}
 bool buy=(PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY);
 double v=PositionGetDouble(POSITION_VOLUME);string sym=PositionGetString(POSITION_SYMBOL);
 if((buy&&sside!="BUY")||(!buy&&sside!="SELL")){UGAck(id,"REJECTED","SIDE_MISMATCH",0,tkt,0);return;}
 if(MathAbs(v-StringToDouble(svol))>1e-6){UGAck(id,"REJECTED","VOLUME_MISMATCH",0,tkt,0);return;}
 MqlTick tk;if(!SymbolInfoTick(sym,tk)||tk.bid<=0||tk.ask<=0){UGAck(id,"REJECTED","NO_TICK",0,tkt,0);return;}
 int dg=(int)SymbolInfoInteger(sym,SYMBOL_DIGITS);double pt=SymbolInfoDouble(sym,SYMBOL_POINT);
 MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);
 if(action=="CLOSE"){
  rq.action=TRADE_ACTION_DEAL;rq.position=tkt;rq.symbol=sym;rq.volume=v;rq.type=(buy?ORDER_TYPE_SELL:ORDER_TYPE_BUY);
  rq.price=NormalizeDouble(buy?tk.bid:tk.ask,dg);rq.deviation=100;rq.magic=(ulong)InpMagicVP;rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(sym);rq.comment="UG-CLOSE";
  bool sent=OrderSend(rq,rs);
  bool done=sent&&(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED||rs.retcode==TRADE_RETCODE_DONE_PARTIAL);
  UGAck(id,done?"CLOSED":"REJECTED",done?"OK":"BROKER_"+rs.comment,rs.retcode,tkt,(rs.price>0?rs.price:rq.price));return;
 }
 if(action=="SETSL"){
  if(PositionGetDouble(POSITION_SL)!=0.0){UGAck(id,"REJECTED","SL_ALREADY_SET",0,tkt,0);return;}
  double sl=NormalizeDouble(StringToDouble(ssl),dg);
  double gap=(double)SymbolInfoInteger(sym,SYMBOL_TRADE_STOPS_LEVEL)*pt;
  if(sl<=0||(buy&&!(sl<tk.bid-gap))||(!buy&&!(sl>tk.ask+gap))){UGAck(id,"REJECTED","SL_THROUGH_PRICE",0,tkt,sl);return;}
  rq.action=TRADE_ACTION_SLTP;rq.position=tkt;rq.symbol=sym;rq.sl=sl;rq.tp=PositionGetDouble(POSITION_TP);rq.magic=(ulong)InpMagicVP;
  bool sent=OrderSend(rq,rs);
  bool done=sent&&(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED);
  UGAck(id,done?"MODIFIED":"REJECTED",done?"OK":"BROKER_"+rs.comment,rs.retcode,tkt,sl);return;
 }
 UGAck(id,"REJECTED","BAD_ACTION",0,tkt,0);
}
void UGExport(){
 if(StringLen(g_cid)!=32&&!ReadBind())return;
 string tmp="ABXUG_STATE_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 long off=UGOffset();int lines=0;
 FileWriteString(h,"ABXUG_STATE_V1\n"+g_cid+"\n"+IntegerToString((long)TimeGMT())+"\n"+IntegerToString(off)+"\n");
 string gw;bool gok=Guard(gw);
 FileWriteString(h,"UG_VERSION\t1\n");lines++;
 FileWriteString(h,"UG_ENABLED\t"+(UGEnabled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"GUARD\t"+(gok?"OK":gw)+"\n");lines++;
 FileWriteString(h,"CONNECTED\t"+(TerminalInfoInteger(TERMINAL_CONNECTED)?"1":"0")+"\n");lines++;
 FileWriteString(h,"TRADE_OK\t"+((TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)&&AccountInfoInteger(ACCOUNT_TRADE_EXPERT))?"1":"0")+"\n");lines++;
 FileWriteString(h,"CURRENCY\t"+AccountInfoString(ACCOUNT_CURRENCY)+"\n");lines++;
 FileWriteString(h,"EQUITY\t"+D(AccountInfoDouble(ACCOUNT_EQUITY),2)+"\n");lines++;
 FileWriteString(h,"BALANCE\t"+D(AccountInfoDouble(ACCOUNT_BALANCE),2)+"\n");lines++;
 int np=PositionsTotal();
 FileWriteString(h,"NPOS\t"+IntegerToString(np)+"\n");lines++;
 for(int i=np-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  string s=PositionGetString(POSITION_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  long otm=(long)PositionGetInteger(POSITION_TIME_MSC)-off*1000;
  FileWriteString(h,"POS\t"+IntegerToString((long)t)+"\t"+s+"\t"+(PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY?"BUY":"SELL")+"\t"+D(PositionGetDouble(POSITION_VOLUME),2)+"\t"+
   D(PositionGetDouble(POSITION_PRICE_OPEN),dg)+"\t"+D(PositionGetDouble(POSITION_SL),dg)+"\t"+D(PositionGetDouble(POSITION_TP),dg)+"\t"+D(PositionGetDouble(POSITION_PRICE_CURRENT),dg)+"\t"+
   D(PositionGetDouble(POSITION_PROFIT),2)+"\t"+IntegerToString(PositionGetInteger(POSITION_MAGIC))+"\t"+IntegerToString(otm)+"\t"+IntegerToString(PositionGetInteger(POSITION_IDENTIFIER))+"\t"+IntegerToString(dg)+"\n");lines++;}
 datetime now=TimeTradeServer();
 if(HistorySelect(now-3*86400,now+86400)){
  int nd=HistoryDealsTotal();
  for(int i=0;i<nd;i++){ulong d=HistoryDealGetTicket(i);if(d==0)continue;
   long ty=HistoryDealGetInteger(d,DEAL_TYPE);if(ty!=DEAL_TYPE_BUY&&ty!=DEAL_TYPE_SELL)continue;
   long en=HistoryDealGetInteger(d,DEAL_ENTRY);
   string es=(en==DEAL_ENTRY_IN?"IN":(en==DEAL_ENTRY_OUT?"OUT":(en==DEAL_ENTRY_INOUT?"INOUT":"OUTBY")));
   long dtm=(long)HistoryDealGetInteger(d,DEAL_TIME_MSC)-off*1000;
   FileWriteString(h,"DEAL\t"+IntegerToString((long)d)+"\t"+IntegerToString(HistoryDealGetInteger(d,DEAL_POSITION_ID))+"\t"+HistoryDealGetString(d,DEAL_SYMBOL)+"\t"+(ty==DEAL_TYPE_BUY?"BUY":"SELL")+"\t"+es+"\t"+
    D(HistoryDealGetDouble(d,DEAL_VOLUME),2)+"\t"+D(HistoryDealGetDouble(d,DEAL_PRICE),5)+"\t"+D(HistoryDealGetDouble(d,DEAL_PROFIT),2)+"\t"+D(HistoryDealGetDouble(d,DEAL_SWAP),2)+"\t"+
    D(HistoryDealGetDouble(d,DEAL_COMMISSION)+HistoryDealGetDouble(d,DEAL_FEE),2)+"\t"+IntegerToString(HistoryDealGetInteger(d,DEAL_MAGIC))+"\t"+IntegerToString(dtm)+"\t"+UGClean(HistoryDealGetString(d,DEAL_COMMENT))+"\n");lines++;}
  FileWriteString(h,"HISTORY\tOK\n");lines++;
 }else{FileWriteString(h,"HISTORY\tFAIL\n");lines++;}
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXUG_STATE_V1.txt",FILE_REWRITE);
}
void UGTimer(){
 string name;long sh=FileFindFirst("ABXUG_REQ_V1_*.txt",name);
 if(sh!=INVALID_HANDLE){
  string list[];int n=0;
  do{ArrayResize(list,n+1);list[n++]=name;}while(FileFindNext(sh,name)&&n<12);
  FileFindClose(sh);
  for(int i=0;i<n;i++)UGProcess(list[i]);
 }
 UGExport();
}
// =====================================================================================================================
// ABXROS: Research OS lineup channel (David Walker 11 Dec 2026 03:50 SAST "RESEARCH OS MUST ALSO TRADE ALL DEMO AND LIVE
// ACCOUNTS IF TRADING IS ENABLE IN THE PORTAL"). Own magic (731306), cap 3 open+pending, max lot 0.10, OPEN and CANCEL of its
// own pendings only (never closes or modifies any position). Same portal switch as the copier channel: root's ABXVP_ENABLE_V1.txt
// without ABXVP_KILL_V1.txt. Requests ABXROS_ORDER_REQ_V1_<id>.txt -> acks ABXROS_ORDER_ACK_V1_<id>.txt; state ABXROS_STATE_V1.txt.
// The ABXVP copier channel above is unchanged.
input long   InpMagicROS=731306;
const int    ROS_MAX=3;
const double ROS_MAXLOT=0.10;
bool ROSEnabled(){return InpMagicROS>0&&InpMagicROS!=InpMagicVP&&VPEnabled();}
void ROSLog(const string s){
 int h=FileOpen("ABXROS_EVENTS_V1.log",FILE_READ|FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileSeek(h,0,SEEK_END);FileWriteString(h,IntegerToString((long)TimeGMT())+"\t"+s+"\n");FileClose(h);
}
int ROSCount(){int n=0;
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;if(PositionGetInteger(POSITION_MAGIC)==InpMagicROS)n++;}
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;if(OrderGetInteger(ORDER_MAGIC)==InpMagicROS)n++;}
 return n;}
void ROSAck(const string id,const string status,const string reason,uint retcode,ulong order,ulong deal,double price,double vol){
 string tmp="ABXROS_ORDER_ACK_V1_"+id+".tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABXROS_ORDER_ACK_V1\n"+id+"\n"+status+"\n"+reason+"\n"+IntegerToString(retcode)+"\n"+IntegerToString((long)order)+"\n"+
  IntegerToString((long)deal)+"\n"+D(price,5)+"\n"+D(vol,2)+"\n"+IntegerToString((long)TimeGMT())+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXROS_ORDER_ACK_V1_"+id+".txt",FILE_REWRITE);
 ROSLog("ACK\t"+id+"\t"+status+"\t"+reason+"\t"+IntegerToString(retcode)+"\t"+IntegerToString((long)order)+"\t"+D(price,5));
}
void ROSDone(const string id,bool sent,MqlTradeResult &rs,const string okstatus,double price,double vol){
 bool done=sent&&(rs.retcode==TRADE_RETCODE_DONE||rs.retcode==TRADE_RETCODE_PLACED||rs.retcode==TRADE_RETCODE_DONE_PARTIAL);
 ROSAck(id,done?okstatus:"REJECTED",done?"OK":"BROKER_"+rs.comment,rs.retcode,rs.order,rs.deal,(rs.price>0?rs.price:price),vol);
}
void ROSProcess(const string fname){
 string id=StringSubstr(fname,20,32);
 if(!Hex32(id)){FileDelete(fname);return;}
 if(FileIsExist("ABXROS_ORDER_ACK_V1_"+id+".txt")){FileDelete(fname);return;}
 int h=FileOpen(fname,FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),rid=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),
  action=FileReadString(h),rsym=FileReadString(h),side=FileReadString(h),otype=FileReadString(h),svol=FileReadString(h),spx=FileReadString(h),
  ssl=FileReadString(h),stp=FileReadString(h),stk=FileReadString(h),sexp=FileReadString(h),soexp=FileReadString(h),tag=FileReadString(h),tail=FileReadString(h);
 FileClose(h);
 FileDelete(fname);
 string why;
 if(schema!="ABXROS_ORDER_REQ_V1"||rid!=id||tail!="END"){ROSAck(id,"REJECTED","BAD_REQUEST",0,0,0,0,0);return;}
 if(!ROSEnabled()){ROSAck(id,"REJECTED",VPKilled()?"ROS_KILLED":"ROS_NOT_ENABLED",0,0,0,0,0);return;}
 if(!Guard(why)){ROSAck(id,"REJECTED","GUARD_"+why,0,0,0,0,0);return;}
 if(cid!=g_cid||login!=g_login||server!=g_server){ROSAck(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0);return;}
 if((long)TimeGMT()>StringToInteger(sexp)){ROSAck(id,"REJECTED","EXPIRED",0,0,0,0,0);return;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){ROSAck(id,"REJECTED","ALGO_TRADING_DISABLED",0,0,0,0,0);return;}
 if(rsym!=CSYM&&rsym!=VSYM){ROSAck(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0);return;}
 string sym=VSYM;
 MqlTick tk;if(!SymbolInfoTick(sym,tk)||tk.bid<=0||tk.ask<=0){ROSAck(id,"REJECTED","NO_TICK",0,0,0,0,0);return;}
 int dg=(int)SymbolInfoInteger(sym,SYMBOL_DIGITS);
 double vol=StringToDouble(svol),lp=StringToDouble(spx),sl=StringToDouble(ssl),tp=StringToDouble(stp);
 ulong tkt=(ulong)StringToInteger(stk);
 MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);
 if(action=="OPEN"){
  if(side!="BUY"&&side!="SELL"){ROSAck(id,"REJECTED","BAD_SIDE",0,0,0,0,0);return;}
  if(otype!="MARKET"&&otype!="LIMIT"){ROSAck(id,"REJECTED","BAD_TYPE",0,0,0,0,0);return;}
  if(StringLen(tag)!=1){ROSAck(id,"REJECTED","BAD_TAG",0,0,0,0,0);return;}
  double vmin=SymbolInfoDouble(sym,SYMBOL_VOLUME_MIN),vst=SymbolInfoDouble(sym,SYMBOL_VOLUME_STEP);
  if(vol<=0||vol>ROS_MAXLOT+1e-9||vol<vmin-1e-9||vst<=0||MathAbs(vol/vst-MathRound(vol/vst))>1e-6){ROSAck(id,"REJECTED","BAD_VOLUME",0,0,0,0,vol);return;}
  if(ROSCount()>=ROS_MAX){ROSAck(id,"REJECTED","MAX_OPEN_3",0,0,0,0,vol);return;}
  long oexp=StringToInteger(soexp);
  if(oexp<=(long)TimeGMT()){ROSAck(id,"REJECTED","ORDER_EXPIRY_PAST",0,0,0,0,vol);return;}
  bool buy=(side=="BUY");
  rq.symbol=sym;rq.volume=vol;rq.deviation=50;rq.magic=(ulong)InpMagicROS;rq.comment="ROS"+tag+IntegerToString(oexp);
  if(otype=="MARKET"){
   double px=(buy?tk.ask:tk.bid);
   if(sl<=0||tp<=0||(buy&&!(sl<tk.bid&&tp>px))||(!buy&&!(sl>tk.ask&&tp<px))){ROSAck(id,"REJECTED","BAD_SL_TP",0,0,0,px,vol);return;}
   rq.action=TRADE_ACTION_DEAL;rq.type=(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL);rq.price=NormalizeDouble(px,dg);rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(sym);
   lp=px;
  }else{
   if(lp<=0||sl<=0||tp<=0||(buy&&!(sl<lp&&lp<tp))||(!buy&&!(tp<lp&&lp<sl))){ROSAck(id,"REJECTED","BAD_PENDING_GEOMETRY",0,0,0,lp,vol);return;}
   if((buy&&!(lp<tk.ask))||(!buy&&!(lp>tk.bid))){ROSAck(id,"REJECTED","LIMIT_WRONG_SIDE",0,0,0,lp,vol);return;}
   rq.action=TRADE_ACTION_PENDING;rq.price=NormalizeDouble(lp,dg);rq.type_time=ORDER_TIME_GTC;rq.type_filling=ORDER_FILLING_RETURN;
   rq.type=(buy?ORDER_TYPE_BUY_LIMIT:ORDER_TYPE_SELL_LIMIT);
  }
  rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(tp,dg);
  {double mg=0;if(OrderCalcMargin((buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL),sym,vol,(buy?tk.ask:tk.bid),mg)&&mg>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*0.95){ROSAck(id,"REJECTED","MARGIN_LOW",0,0,0,lp,vol);return;}}
  bool sent=OrderSend(rq,rs);
  ROSDone(id,sent,rs,(otype=="MARKET"?"FILLED":"PLACED"),lp,vol);return;
 }
 if(action=="CANCEL"){
  if(tkt==0||!OrderSelect(tkt)||OrderGetInteger(ORDER_MAGIC)!=InpMagicROS||OrderGetString(ORDER_SYMBOL)!=sym){ROSAck(id,"REJECTED","NOT_OWN_PENDING",0,tkt,0,0,0);return;}
  rq.action=TRADE_ACTION_REMOVE;rq.order=tkt;
  bool sent=OrderSend(rq,rs);ROSDone(id,sent,rs,"CANCELLED",0,0);return;
 }
 ROSAck(id,"REJECTED","BAD_ACTION",0,0,0,0,0);
}
void ROSManage(){
 bool killed=VPKilled();
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicROS)continue;
  string cm=OrderGetString(ORDER_COMMENT);long ex=(StringLen(cm)>4?StringToInteger(StringSubstr(cm,4)):0);
  string s=OrderGetString(ORDER_SYMBOL);long ot=OrderGetInteger(ORDER_TYPE);double osl=OrderGetDouble(ORDER_SL);
  MqlTick tk;bool tok=(SymbolInfoTick(s,tk)&&tk.bid>0&&tk.ask>0);
  string why="";
  if(killed)why="KILL";else if(ex>0&&(long)TimeGMT()>ex)why="EXPIRED";
  else if(tok&&osl>0&&ot==ORDER_TYPE_BUY_LIMIT&&tk.bid<=osl)why="INVALIDATED";
  else if(tok&&osl>0&&ot==ORDER_TYPE_SELL_LIMIT&&tk.ask>=osl)why="INVALIDATED";
  if(why=="")continue;
  MqlTradeRequest rq;MqlTradeResult rs;ZeroMemory(rq);ZeroMemory(rs);rq.action=TRADE_ACTION_REMOVE;rq.order=t;
  bool ok=OrderSend(rq,rs);ROSLog("CANCEL\t"+IntegerToString((long)t)+"\t"+why+"\t"+IntegerToString(rs.retcode)+"\t"+(ok?"OK":"FAIL"));
 }
}
void ROSExport(){
 if(StringLen(g_cid)!=32&&!ReadBind())return;
 string tmp="ABXROS_STATE_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int lines=0;
 FileWriteString(h,"ABXROS_STATE_V1\n"+g_cid+"\n"+IntegerToString((long)TimeGMT())+"\n"+IntegerToString((long)(TimeTradeServer()-TimeGMT()))+"\n");
 FileWriteString(h,"VERSION\tROS1.00\n");lines++;
 FileWriteString(h,"ROS_MAGIC\t"+IntegerToString(InpMagicROS)+"\n");lines++;
 FileWriteString(h,"ENABLED\t"+(ROSEnabled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"MAX_OPEN\t"+IntegerToString(ROS_MAX)+"\n");lines++;
 FileWriteString(h,"MAXLOT\t"+D(ROS_MAXLOT,2)+"\n");lines++;
 for(int i=OrdersTotal()-1;i>=0;i--){ulong t=OrderGetTicket(i);if(t==0||!OrderSelect(t))continue;
  if(OrderGetInteger(ORDER_MAGIC)!=InpMagicROS)continue;
  string s=OrderGetString(ORDER_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"ORD\t"+IntegerToString((long)t)+"\t"+Canon(s)+"\t"+IntegerToString(OrderGetInteger(ORDER_TYPE))+"\t"+D(OrderGetDouble(ORDER_PRICE_OPEN),dg)+"\t"+
   D(OrderGetDouble(ORDER_SL),dg)+"\t"+D(OrderGetDouble(ORDER_TP),dg)+"\t"+D(OrderGetDouble(ORDER_VOLUME_CURRENT),2)+"\t"+OrderGetString(ORDER_COMMENT)+"\n");lines++;}
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)!=InpMagicROS)continue;
  string s=PositionGetString(POSITION_SYMBOL);int dg=(int)SymbolInfoInteger(s,SYMBOL_DIGITS);
  FileWriteString(h,"POS\t"+IntegerToString((long)t)+"\t"+Canon(s)+"\t"+IntegerToString(PositionGetInteger(POSITION_TYPE))+"\t"+D(PositionGetDouble(POSITION_PRICE_OPEN),dg)+"\t"+
   D(PositionGetDouble(POSITION_SL),dg)+"\t"+D(PositionGetDouble(POSITION_TP),dg)+"\t"+D(PositionGetDouble(POSITION_VOLUME),2)+"\t"+D(PositionGetDouble(POSITION_PROFIT),2)+"\t"+
   IntegerToString(PositionGetInteger(POSITION_IDENTIFIER))+"\t"+PositionGetString(POSITION_COMMENT)+"\n");lines++;}
 FileWriteString(h,"END\t"+IntegerToString(lines)+"\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABXROS_STATE_V1.txt",FILE_REWRITE);
}
void ROSStep(){
 if(InpMagicROS<=0||InpMagicROS==InpMagicVP)return;
 string name;long sh=FileFindFirst("ABXROS_ORDER_REQ_V1_*.txt",name);
 if(sh!=INVALID_HANDLE){
  string list[];int n=0;
  do{ArrayResize(list,n+1);list[n++]=name;}while(FileFindNext(sh,name)&&n<6);
  FileFindClose(sh);
  for(int i=0;i<n;i++)ROSProcess(list[i]);
 }
 ROSManage();
 ROSExport();
}
void OnTimer(){
 Heartbeat();
 UGTimer();
 if(InpMagicVP<=0)return;
 string name;long sh=FileFindFirst("ABXVP_ORDER_REQ_V1_*.txt",name);
 if(sh!=INVALID_HANDLE){
  string list[];int n=0;
  do{ArrayResize(list,n+1);list[n++]=name;}while(FileFindNext(sh,name)&&n<12);
  FileFindClose(sh);
  for(int i=0;i<n;i++)VPProcess(list[i]);
 }
 VPManage();
 VPExport();
 ROSStep();
}
