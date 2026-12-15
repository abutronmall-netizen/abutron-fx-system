// ABUTRON JustMarkets LIVE trader EA v1.00 (David Walker 10 Dec 2026 22:32 SAST "Yes, set up JustMarkets 3304 for bot trading").
// = Ultima VIP copier bridge (same ABXVP_* request/ack/state protocol, own magic, cap 9) + ABXRS own gold range scalper (bottom of file).
// Trading only when: terminal connected, login == root bind file login, server == bind server (case-insensitive, JustMarkets-*), company
// contains "just", trade mode REAL, and root's ABXVP_ENABLE_V1.txt exists without ABXVP_KILL_V1.txt (= portal switch ON).
// Symbol XAUUSD.c resolved at start; the copier speaks canonical XAUUSD. Cent accounts: all money values in account currency (USC) as-is.
// Heartbeat is written by the separate no-order check-in script; this EA writes no heartbeat.
#property strict
#property version   "1.00"
input long   InpMagicVP=731304;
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
bool JMServer(string s){StringToLower(s);return StringFind(s,"justmarkets-")==0;}
bool SameSrv(const string a,const string b){return StringCompare(a,b,false)==0;}
bool ReadBind(){
 int h=FileOpen("ABXJM_TRADE_BIND_V1.txt",FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return false;
 string schema=FileReadString(h),cid=FileReadString(h),login=FileReadString(h),server=FileReadString(h),mode=FileReadString(h);
 FileClose(h);
 if(schema!="ABXJM_TRADE_BIND_V1"||!Hex32(cid)||StringLen(login)<4||!JMServer(server)||mode!="LIVE")return false;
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
 string c[]={"XAUUSD.c","XAUUSDc","XAUUSD","XAUUSD.m","XAUUSD.s","GOLD"};
 for(int i=0;i<ArraySize(c);i++){bool custom=false;if(SymbolExist(c[i],custom)&&!custom){VSYM=c[i];SymbolSelect(VSYM,true);return;}}
 VSYM="";
}
bool CompanyOK(){string co=AccountInfoString(ACCOUNT_COMPANY);StringToLower(co);return StringFind(co,"just")>=0;}
bool Guard(string &why){
 if(StringLen(g_cid)!=32&&!ReadBind()){why="NO_BIND";return false;}
 if(!TerminalInfoInteger(TERMINAL_CONNECTED)){why="TERMINAL_NOT_CONNECTED";return false;}
 if(IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))!=g_login){why="LOGIN_MISMATCH";return false;}
 if(!SameSrv(AccountInfoString(ACCOUNT_SERVER),g_server)){why="WRONG_SERVER";return false;}
 if(!CompanyOK()){why="WRONG_COMPANY";return false;}
 if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_REAL){why="NOT_REAL";return false;}
 if(VSYM==""){ResolveSymbol();if(VSYM==""){why="NO_GOLD_SYMBOL";return false;}}
 why="OK";return true;
}
int OnInit(){
 ReadBind();ReadChallenge();ResolveSymbol();
 EventSetTimer(2);
 ChartSetInteger(0,CHART_SHOW_GRID,false);
 return INIT_SUCCEEDED;
}
void OnDeinit(const int reason){EventKillTimer();ObjectsDeleteAll(0,"ABXRS_");}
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
 if(cid!=g_cid||login!=g_login||!SameSrv(server,g_server)){VPAck(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0);return;}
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
 FileWriteString(h,"VERSION\tJM1.00\n");lines++;
 FileWriteString(h,"VP_MAGIC_DISTINCT\t"+(InpMagicVP>0?"1":"0")+"\n");lines++;
 FileWriteString(h,"ENABLED\t"+(VPEnabled()?"1":"0")+"\n");lines++;
 FileWriteString(h,"KILLED\t"+(VPKilled()?"1":"0")+"\n");lines++;
 string gw;bool gok=Guard(gw);
 FileWriteString(h,"GUARD\t"+(gok?"OK":gw)+"\n");lines++;
 FileWriteString(h,"SERVER\t"+(SameSrv(AccountInfoString(ACCOUNT_SERVER),g_server)?g_server:AccountInfoString(ACCOUNT_SERVER))+"\n");lines++;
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
  FileWriteString(h,"TICK\t"+CSYM+"\t"+D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_SIZE),5)+"\t"+D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_VALUE),5)+"\t"+D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_CONTRACT_SIZE),2)+"\t"+AccountInfoString(ACCOUNT_CURRENCY)+"\n");lines++;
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
 if(cid!=g_cid||login!=g_login||!SameSrv(server,g_server)){ROSAck(id,"REJECTED","IDENTITY_MISMATCH",0,0,0,0,0);return;}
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
 if(InpMagicVP<=0){RSStep();Panel();return;}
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
 RSStep();
 Panel();
}

// =====================================================================================================================
// ABXRS: ABUTRON cent-account gold RANGE SCALPER v1.00 (David Walker 10 Dec 2026 22:34 SAST). Own code, own magic.
// Trades ONLY while root's ABXVP_ENABLE_V1.txt exists and ABXVP_KILL_V1.txt does not (written by abutron-tg-copier from the
// portal 'Automatic trading' switch: OFF = no file = zero orders), Guard() is OK and algo trading is allowed.
// Fixed lot (InpRSLot, default 0.01), hard SL on every order, daily loss cap, per-trade risk cap in ACCOUNT currency
// (cent accounts: USC as-is). Never touches positions of other magics. Switch OFF leaves its open positions untouched (SL/TP stay).
// =====================================================================================================================
input bool   InpRSOn=false; // scalper OFF: David 11 Dec 2026 03:44 SAST              // range scalper module on (still needs the portal switch)
input bool   InpRSDryRun=false;         // true = evaluate + log only, never send
input long   InpRSMagic=731305;
input double InpRSLot=0.01;             // fixed lot
input int    InpRSRangeBars=24;         // M5 bars that define the range (24 = 2 h)
input double InpRSMinRange=4.0;         // min range width (price units, $)
input double InpRSMaxRange=30.0;        // max range width
input double InpRSEdgePct=0.20;         // entry zone: bottom/top 20% of the range
input double InpRSSLBuffer=1.0;         // SL beyond the range edge
input double InpRSMaxSL=8.0;            // skip if SL distance is larger
input double InpRSMinTP=1.5;            // skip if TP (range midpoint) is closer than this
input double InpRSMaxRiskPct=0.15;      // skip if one trade's SL risk > 15% of equity (account currency)
input double InpRSDailyLossPct=0.20;    // stop for the day at -20% of the day-start balance (closed + floating, this EA only)
input int    InpRSMaxOpen=1;
input int    InpRSMaxTradesDay=20;
input int    InpRSCooldownMin=10;
input int    InpRSMaxSpreadPts=80;
input double InpRSEffMax=0.35;          // market = RANGE when 10-candle efficiency <= this ...
input double InpRSBiasMax=0.60;         // ... and |body bias| <= this
string  RS_dec="INIT",RS_lastlog="",RS_dir="WAIT",RS_market="?";
double  RS_level=-1,RS_move=0,RS_eff=0,RS_bias=0,RS_lastlot=0,RS_hi=0,RS_lo=0;
int     RS_bull=0,RS_bear=0;
datetime RS_lastbar=0,RS_lastentry=0,RS_lastlogt=0;
double  RS_todaypl=0,RS_dayall=0;int RS_wins=0,RS_losses=0,RS_closed=0,RS_tradestoday=0;
void RSLog(const string s){
 if(s==RS_lastlog&&TimeCurrent()-RS_lastlogt<600)return;
 RS_lastlog=s;RS_lastlogt=TimeCurrent();
 int h=FileOpen("ABXRS_EVENTS_V1.log",FILE_READ|FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileSeek(h,0,SEEK_END);FileWriteString(h,IntegerToString((long)TimeGMT())+"\t"+s+"\n");FileClose(h);
}
datetime RSDay0(){MqlDateTime d;TimeToStruct(TimeTradeServer(),d);d.hour=0;d.min=0;d.sec=0;return StructToTime(d);}
void RSStats(){
 RS_todaypl=0;RS_dayall=0;RS_wins=0;RS_losses=0;RS_closed=0;RS_tradestoday=0;
 datetime d0=RSDay0();
 if(!HistorySelect(d0,TimeTradeServer()+86400))return;
 int n=HistoryDealsTotal();
 for(int i=0;i<n;i++){ulong d=HistoryDealGetTicket(i);if(d==0)continue;
  long ty=HistoryDealGetInteger(d,DEAL_TYPE);if(ty!=DEAL_TYPE_BUY&&ty!=DEAL_TYPE_SELL)continue;
  long en=HistoryDealGetInteger(d,DEAL_ENTRY);
  double pl=HistoryDealGetDouble(d,DEAL_PROFIT)+HistoryDealGetDouble(d,DEAL_SWAP)+HistoryDealGetDouble(d,DEAL_COMMISSION)+HistoryDealGetDouble(d,DEAL_FEE);
  if(en!=DEAL_ENTRY_IN)RS_dayall+=pl;
  if(HistoryDealGetInteger(d,DEAL_MAGIC)!=InpRSMagic)continue;
  if(en==DEAL_ENTRY_IN){RS_tradestoday++;continue;}
  RS_closed++;RS_todaypl+=pl;if(pl>=0)RS_wins++;else RS_losses++;
 }
}
int RSOpen(double &fl){int k=0;fl=0;
 for(int i=PositionsTotal()-1;i>=0;i--){ulong t=PositionGetTicket(i);if(t==0||!PositionSelectByTicket(t))continue;
  if(PositionGetInteger(POSITION_MAGIC)!=InpRSMagic)continue;k++;fl+=PositionGetDouble(POSITION_PROFIT)+PositionGetDouble(POSITION_SWAP);}
 return k;}
void RSEngine(){
 if(VSYM=="")return;
 double o[],c[];ArraySetAsSeries(o,true);ArraySetAsSeries(c,true);
 if(CopyOpen(VSYM,PERIOD_M5,1,11,o)<11||CopyClose(VSYM,PERIOD_M5,1,11,c)<11){RS_market="NO_DATA";return;}
 RS_move=c[0]-c[10];double path=0,bs=0,ba=0;RS_bull=0;RS_bear=0;
 for(int i=0;i<10;i++){path+=MathAbs(c[i]-c[i+1]);double b=c[i]-o[i];bs+=b;ba+=MathAbs(b);if(b>0)RS_bull++;else if(b<0)RS_bear++;}
 RS_eff=(path>0?MathAbs(RS_move)/path:0);RS_bias=(ba>0?bs/ba:0);
 RS_market=((RS_eff<=InpRSEffMax&&MathAbs(RS_bias)<=InpRSBiasMax)?"RANGE":"TREND");
 double hi[],lo[];ArraySetAsSeries(hi,true);ArraySetAsSeries(lo,true);
 if(CopyHigh(VSYM,PERIOD_M5,1,InpRSRangeBars,hi)<InpRSRangeBars||CopyLow(VSYM,PERIOD_M5,1,InpRSRangeBars,lo)<InpRSRangeBars){RS_level=-1;return;}
 RS_hi=hi[ArrayMaximum(hi)];RS_lo=lo[ArrayMinimum(lo)];
 MqlTick tk;if(!SymbolInfoTick(VSYM,tk)||RS_hi<=RS_lo){RS_level=-1;return;}
 RS_level=(tk.bid-RS_lo)/(RS_hi-RS_lo)*100.0;
}
bool RSGate(string &why){
 if(!InpRSOn){why="MODULE_OFF";return false;}
 if(VPKilled()){why="SWITCH_OFF_KILL_FLAG";return false;}
 if(!VPEnabled()){why="SWITCH_OFF_NOT_ENABLED";return false;}
 string g;if(!Guard(g)){why="GUARD_"+g;return false;}
 if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)||!AccountInfoInteger(ACCOUNT_TRADE_EXPERT)){why="ALGO_TRADING_DISABLED";return false;}
 why="OK";return true;
}
void RSStep(){
 RSStats();RSEngine();
 double fl;int nopen=RSOpen(fl);
 if(VSYM==""){RS_dec="NO_GOLD_SYMBOL";return;}
 datetime bar=iTime(VSYM,PERIOD_M1,0);
 if(bar==RS_lastbar)return;            // evaluate once per new M1 bar
 RS_lastbar=bar;
 MqlTick tk;if(!SymbolInfoTick(VSYM,tk)||tk.bid<=0){RS_dec="NO_TICK";return;}
 double w=RS_hi-RS_lo;RS_dir="WAIT";
 string setup="";
 if(RS_market!="RANGE")setup="NO_SETUP_MARKET_"+RS_market;
 else if(w<InpRSMinRange||w>InpRSMaxRange)setup="NO_SETUP_RANGE_WIDTH_"+D(w,2);
 else{
  double o1=iOpen(VSYM,PERIOD_M1,1),c1=iClose(VSYM,PERIOD_M1,1);
  if(RS_level>=0&&RS_level<=InpRSEdgePct*100&&c1>o1&&tk.bid>RS_lo)RS_dir="BUY";
  else if(RS_level>=100-InpRSEdgePct*100&&c1<o1&&tk.ask<RS_hi)RS_dir="SELL";
  else setup="NO_SETUP_LEVEL_"+D(RS_level,0);
 }
 if(RS_dir=="WAIT"){RS_dec=setup;return;}
 bool buy=(RS_dir=="BUY");
 double px=(buy?tk.ask:tk.bid),sl=(buy?RS_lo-InpRSSLBuffer:RS_hi+InpRSSLBuffer),tp=(RS_hi+RS_lo)/2.0;
 double dist=MathAbs(px-sl),tpd=MathAbs(tp-px);
 string pre="SETUP_"+RS_dir+"_px="+D(px,2)+"_sl="+D(sl,2)+"_tp="+D(tp,2);
 // ---- gate (portal switch) FIRST: switch OFF => logged, never sent
 string why;if(!RSGate(why)){RS_dec="BLOCKED_"+why;RSLog(pre+"\tBLOCKED\t"+why);return;}
 if(dist>InpRSMaxSL){RS_dec="SKIP_SL_TOO_WIDE_"+D(dist,2);RSLog(pre+"\tSKIP\t"+RS_dec);return;}
 if(tpd<InpRSMinTP){RS_dec="SKIP_TP_TOO_CLOSE_"+D(tpd,2);RSLog(pre+"\tSKIP\t"+RS_dec);return;}
 if((long)SymbolInfoInteger(VSYM,SYMBOL_SPREAD)>InpRSMaxSpreadPts){RS_dec="SKIP_SPREAD";RSLog(pre+"\tSKIP\tSPREAD");return;}
 if(nopen>=InpRSMaxOpen){RS_dec="SKIP_MAX_OPEN";return;}
 if(RS_tradestoday>=InpRSMaxTradesDay){RS_dec="SKIP_MAX_TRADES_DAY";RSLog(pre+"\tSKIP\tMAX_TRADES_DAY");return;}
 if(RS_lastentry>0&&TimeCurrent()-RS_lastentry<InpRSCooldownMin*60){RS_dec="SKIP_COOLDOWN";return;}
 double bal=AccountInfoDouble(ACCOUNT_BALANCE),eq=AccountInfoDouble(ACCOUNT_EQUITY),day0=bal-RS_dayall;
 if(InpRSDailyLossPct>0&&RS_todaypl+fl<=-InpRSDailyLossPct*day0){RS_dec="STOP_DAILY_LOSS_CAP";RSLog(pre+"\tSKIP\tDAILY_LOSS_CAP_"+D(RS_todaypl+fl,2)+"_of_"+D(day0,2));return;}
 double vmin=SymbolInfoDouble(VSYM,SYMBOL_VOLUME_MIN),vst=SymbolInfoDouble(VSYM,SYMBOL_VOLUME_STEP);
 if(vst<=0)vst=0.01;
 double lot=MathFloor(InpRSLot/vst+1e-9)*vst;
 if(lot<vmin-1e-9){RS_dec="SKIP_FIXED_LOT_BELOW_BROKER_MIN_"+D(vmin,2);RSLog(pre+"\tSKIP\t"+RS_dec);return;}
 double ts=SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_SIZE),tv=SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_VALUE_LOSS);
 if(tv<=0)tv=SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_VALUE);
 if(ts<=0||tv<=0){RS_dec="SKIP_NO_TICK_VALUE";RSLog(pre+"\tSKIP\tNO_TICK_VALUE");return;}
 double risk=dist/ts*tv*lot;   // in ACCOUNT currency (USC on a cent account)
 if(InpRSMaxRiskPct>0&&risk>InpRSMaxRiskPct*eq){RS_dec="SKIP_RISK_"+D(risk,2)+"_"+AccountInfoString(ACCOUNT_CURRENCY)+"_GT_"+D(InpRSMaxRiskPct*100,0)+"PCT";RSLog(pre+"\tSKIP\t"+RS_dec);return;}
 double mg=0;if(OrderCalcMargin(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL,VSYM,lot,px,mg)&&mg>AccountInfoDouble(ACCOUNT_MARGIN_FREE)*0.80){RS_dec="SKIP_MARGIN";RSLog(pre+"\tSKIP\tMARGIN");return;}
 if(InpRSDryRun){RS_dec="DRYRUN_WOULD_"+RS_dir;RSLog(pre+"\tDRYRUN\trisk="+D(risk,2));return;}
 int dg=(int)SymbolInfoInteger(VSYM,SYMBOL_DIGITS);
 MqlTradeRequest rq;MqlTradeResult rr;ZeroMemory(rq);ZeroMemory(rr);
 rq.action=TRADE_ACTION_DEAL;rq.symbol=VSYM;rq.volume=lot;rq.type=(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL);rq.price=NormalizeDouble(px,dg);
 rq.sl=NormalizeDouble(sl,dg);rq.tp=NormalizeDouble(tp,dg);rq.deviation=30;rq.magic=(ulong)InpRSMagic;rq.comment="ABXRS";
 rq.type_filling=(ENUM_ORDER_TYPE_FILLING)FillMode(VSYM);
 if(rq.sl<=0){RS_dec="SKIP_NO_SL";return;}   // hard SL on every trade
 bool ok=OrderSend(rq,rr);
 RS_lastentry=TimeCurrent();RS_lastlot=lot;
 RS_dec=(ok&&(rr.retcode==TRADE_RETCODE_DONE||rr.retcode==TRADE_RETCODE_PLACED))?"OPENED_"+RS_dir:"REJECTED_"+IntegerToString(rr.retcode);
 RSLog(pre+"\tSEND\t"+RS_dec+"\tlot="+D(lot,2)+"\trisk="+D(risk,2)+"\tdeal="+IntegerToString((long)rr.deal));
}
// ------------------------------------------------------------------ on-chart panel
void PL(const int row,const string txt,const color clr){
 string n="ABXRS_P"+IntegerToString(row);
 if(ObjectFind(0,n)<0){ObjectCreate(0,n,OBJ_LABEL,0,0,0);ObjectSetInteger(0,n,OBJPROP_CORNER,CORNER_LEFT_UPPER);
  ObjectSetInteger(0,n,OBJPROP_XDISTANCE,14);ObjectSetInteger(0,n,OBJPROP_YDISTANCE,12+row*17);ObjectSetInteger(0,n,OBJPROP_FONTSIZE,9);
  ObjectSetString(0,n,OBJPROP_FONT,"Consolas");ObjectSetInteger(0,n,OBJPROP_SELECTABLE,false);}
 ObjectSetString(0,n,OBJPROP_TEXT,txt);ObjectSetInteger(0,n,OBJPROP_COLOR,clr);
}
void Panel(){
 string bg="ABXRS_BG";
 if(ObjectFind(0,bg)<0){ObjectCreate(0,bg,OBJ_RECTANGLE_LABEL,0,0,0);ObjectSetInteger(0,bg,OBJPROP_XDISTANCE,6);ObjectSetInteger(0,bg,OBJPROP_YDISTANCE,6);
  ObjectSetInteger(0,bg,OBJPROP_XSIZE,360);ObjectSetInteger(0,bg,OBJPROP_YSIZE,24*17+14);ObjectSetInteger(0,bg,OBJPROP_BGCOLOR,C'16,20,32');
  ObjectSetInteger(0,bg,OBJPROP_BORDER_TYPE,BORDER_FLAT);ObjectSetInteger(0,bg,OBJPROP_COLOR,C'60,140,255');ObjectSetInteger(0,bg,OBJPROP_SELECTABLE,false);}
 string cur=AccountInfoString(ACCOUNT_CURRENCY);
 double fl;int nopen=RSOpen(fl);double bal=AccountInfoDouble(ACCOUNT_BALANCE),eq=AccountInfoDouble(ACCOUNT_EQUITY);
 string gw;bool on=RSGate(gw);
 color W=clrWhite,G=C'90,220,120',R=C'255,95,95',Y=C'255,205,80',B=C'110,170,255';
 int r=0;
 PL(r++,"ABUTRON GOLD RANGE SCALPER v1.00  ["+VSYM+"]",B);
 PL(r++,"Balance        "+D(bal,2)+" "+cur,W);
 PL(r++,"Equity         "+D(eq,2)+" "+cur,W);
 PL(r++,"Floating P/L   "+D(eq-bal,2)+" "+cur,(eq-bal>=0?G:R));
 PL(r++,"Today Closed   "+D(RS_todaypl,2)+" "+cur,(RS_todaypl>=0?G:R));
 PL(r++,"Level          "+(RS_level<0?"-":D(RS_level,0)+"% of range "+D(RS_lo,2)+" - "+D(RS_hi,2)),W);
 PL(r++,"Direction      "+RS_dir,(RS_dir=="BUY"?G:(RS_dir=="SELL"?R:Y)));
 PL(r++,"Last lot       "+(RS_lastlot>0?D(RS_lastlot,2):"-")+"   fixed "+D(InpRSLot,2),W);
 PL(r++,"Open trades    "+IntegerToString(nopen)+" / "+IntegerToString(InpRSMaxOpen),W);
 PL(r++,"Mode           RANGE  "+(on?(InpRSDryRun?"DRY RUN":"LIVE ON"):"OFF ("+gw+")"),(on?G:Y));
 PL(r++,"-- MARKET ENGINE (M5, 10 candles) --",B);
 PL(r++,"10-candle move "+D(RS_move,2),W);
 PL(r++,"Efficiency     "+D(RS_eff,2),W);
 PL(r++,"Bull / Bear    "+IntegerToString(RS_bull)+" / "+IntegerToString(RS_bear),W);
 PL(r++,"Body bias      "+D(RS_bias,2),W);
 PL(r++,"Market         "+RS_market,(RS_market=="RANGE"?G:Y));
 PL(r++,"-- TODAY --",B);
 PL(r++,"Closed today   "+IntegerToString(RS_closed),W);
 PL(r++,"Wins / Losses  "+IntegerToString(RS_wins)+" / "+IntegerToString(RS_losses),W);
 PL(r++,"Win rate       "+(RS_closed>0?D(100.0*RS_wins/RS_closed,1)+"%":"-"),W);
 PL(r++,"Daily loss cap "+D(InpRSDailyLossPct*100,0)+"%   risk cap "+D(InpRSMaxRiskPct*100,0)+"%/trade",W);
 PL(r++,"Decision       "+StringSubstr(RS_dec,0,34),Y);
 PL(r++,"Copier channel "+(VPEnabled()?"ENABLED":"OFF")+"   switch = portal",W);
 ChartRedraw(0);
 if(FileIsExist("ABXRS_SHOT_REQ_V1.txt")){FileDelete("ABXRS_SHOT_REQ_V1.txt");ChartScreenShot(0,"ABXRS_PANEL_V1.png",1000,620,ALIGN_LEFT);}
 int h=FileOpen("ABXRS_STATE_V1.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h!=INVALID_HANDLE){FileWriteString(h,"ABXRS_STATE_V1\n"+IntegerToString((long)TimeGMT())+"\nGATE\t"+(on?"OK":gw)+"\nDECISION\t"+RS_dec+"\nMARKET\t"+RS_market+"\nLEVEL\t"+D(RS_level,1)+"\nDIR\t"+RS_dir+
  "\nEFF\t"+D(RS_eff,2)+"\nBIAS\t"+D(RS_bias,2)+"\nOPEN\t"+IntegerToString(nopen)+"\nCLOSED_TODAY\t"+IntegerToString(RS_closed)+"\nWINS\t"+IntegerToString(RS_wins)+"\nLOSSES\t"+IntegerToString(RS_losses)+
  "\nTODAY_PL\t"+D(RS_todaypl,2)+"\nCURRENCY\t"+cur+"\nVMIN\t"+D(SymbolInfoDouble(VSYM,SYMBOL_VOLUME_MIN),2)+"\nVSTEP\t"+D(SymbolInfoDouble(VSYM,SYMBOL_VOLUME_STEP),2)+
  "\nCONTRACT\t"+D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_CONTRACT_SIZE),2)+"\nTICK_SIZE\t"+D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_SIZE),5)+"\nTICK_VALUE\t"+D(SymbolInfoDouble(VSYM,SYMBOL_TRADE_TICK_VALUE),5)+"\nEND\n");
  FileClose(h);FileMove("ABXRS_STATE_V1.tmp",0,"ABXRS_STATE_V1.txt",FILE_REWRITE);}
}
