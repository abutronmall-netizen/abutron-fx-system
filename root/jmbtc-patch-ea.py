import sys
f='/var/lib/abutron-mt5-verify/jmbtc/AbutronJustMarketsTraderV1.mq5'
s=open(f,encoding='utf-8').read()
def sub(old,new,c=1):
    global s
    n=s.count(old)
    if n!=c: sys.exit("MISMATCH %d (want %d): %s"%(n,c,old[:110]))
    s=s.replace(old,new)
sub('string VSYM="";\n','string VSYM="";\nstring BSYM="";datetime BTRY=0;   // AF-jm-btc (David 12 Dec 2026 01:24 SAST): terminal BTCUSD symbol, ABXROS channel only\n')
sub('string Canon(const string s){return (s==VSYM?CSYM:s);}','string Canon(const string s){return (s==VSYM?CSYM:((BSYM!=""&&s==BSYM)?"BTCUSD":s));}')
sub('bool CompanyOK(){','''void ResolveBtc(){
 if(BSYM!="")return;
 if(BTRY>0&&TimeCurrent()-BTRY<60)return;
 BTRY=TimeCurrent();
 string c[]={"BTCUSD.c","BTCUSDc","BTCUSD","BTCUSD.m","BTCUSD.s","BTCUSD_c","BTCUSDm"};
 for(int i=0;i<ArraySize(c);i++){bool custom=false;
  if(SymbolExist(c[i],custom)&&!custom&&SymbolInfoInteger(c[i],SYMBOL_TRADE_MODE)!=SYMBOL_TRADE_MODE_DISABLED){BSYM=c[i];SymbolSelect(BSYM,true);return;}}
 string best="";int n=SymbolsTotal(false);
 for(int i=0;i<n;i++){string nm=SymbolName(i,false);string u=nm;StringToUpper(u);
  if(StringFind(u,"BTCUSD")!=0)continue;bool custom=false;
  if(!SymbolExist(nm,custom)||custom||SymbolInfoInteger(nm,SYMBOL_TRADE_MODE)==SYMBOL_TRADE_MODE_DISABLED)continue;
  if(best==""||StringLen(nm)<StringLen(best))best=nm;}
 if(best!=""){BSYM=best;SymbolSelect(BSYM,true);}
}
bool CompanyOK(){''')
sub(' ReadBind();ReadChallenge();ResolveSymbol();\n',' ReadBind();ReadChallenge();ResolveSymbol();ResolveBtc();\n')
sub(''' if(rsym!=CSYM&&rsym!=VSYM){ROSAck(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0);return;}
 string sym=VSYM;''',''' string sym="";
 if(rsym==CSYM||rsym==VSYM)sym=VSYM;
 else if(rsym=="BTCUSD"||(BSYM!=""&&rsym==BSYM)){ResolveBtc();sym=BSYM;}
 if(sym==""){ROSAck(id,"REJECTED","SYMBOL_NOT_ALLOWED",0,0,0,0,0);return;}''')
sub('FileWriteString(h,"VERSION\\tROS1.00\\n");lines++;','FileWriteString(h,"VERSION\\tROS1.01\\n");lines++;')
sub(' FileWriteString(h,"MAXLOT\\t"+D(ROS_MAXLOT,2)+"\\n");lines++;\n',''' FileWriteString(h,"MAXLOT\\t"+D(ROS_MAXLOT,2)+"\\n");lines++;
 ResolveBtc();
 MqlTick btk;
 if(BSYM!=""&&SymbolInfoTick(BSYM,btk)&&btk.bid>0&&btk.ask>0){
  FileWriteString(h,"BTC_SYMBOL\\t"+BSYM+"\\n");lines++;
  double bmg=0;if(OrderCalcMargin(ORDER_TYPE_BUY,BSYM,1.0,btk.ask,bmg)&&bmg>0){FileWriteString(h,"MPL\\tBTCUSD\\t"+D(bmg,2)+"\\n");lines++;}
  int bdg=(int)SymbolInfoInteger(BSYM,SYMBOL_DIGITS);
  FileWriteString(h,"SPEC\\tBTCUSD\\t"+IntegerToString(bdg)+"\\t"+D(btk.bid,bdg)+"\\t"+D(btk.ask,bdg)+"\\t"+
   D(SymbolInfoDouble(BSYM,SYMBOL_TRADE_CONTRACT_SIZE),2)+"\\t"+IntegerToString((long)SymbolInfoInteger(BSYM,SYMBOL_TRADE_STOPS_LEVEL))+"\\t"+IntegerToString((long)SymbolInfoInteger(BSYM,SYMBOL_TRADE_FREEZE_LEVEL))+"\\t"+
   D(SymbolInfoDouble(BSYM,SYMBOL_VOLUME_MIN),2)+"\\t"+D(SymbolInfoDouble(BSYM,SYMBOL_VOLUME_STEP),2)+"\\t"+D(SymbolInfoDouble(BSYM,SYMBOL_VOLUME_MAX),2)+"\\t"+IntegerToString((long)SymbolInfoInteger(BSYM,SYMBOL_FILLING_MODE))+"\\t"+D(SymbolInfoDouble(BSYM,SYMBOL_POINT),5)+"\\n");lines++;
  FileWriteString(h,"TICK\\tBTCUSD\\t"+D(SymbolInfoDouble(BSYM,SYMBOL_TRADE_TICK_SIZE),5)+"\\t"+D(SymbolInfoDouble(BSYM,SYMBOL_TRADE_TICK_VALUE),5)+"\\t"+D(SymbolInfoDouble(BSYM,SYMBOL_TRADE_CONTRACT_SIZE),2)+"\\t"+AccountInfoString(ACCOUNT_CURRENCY)+"\\n");lines++;
 }
''')
open(f,'w',encoding='utf-8').write(s)
print("EA patched")

