// ABUTRON JustMarkets session heartbeat SCRIPT v1.01 (David Walker 10 Dec 2026, pt572u: "1st complete just markets on the portals admin portal").
// READ-ONLY session proof for the ABUTRON client MT5 manager. Contains NO order/position functions at all (no OrderSend, no CTrade).
// Writes the native heartbeat (JUST_MARKETS ... NO_ORDER_FUNCTIONS) only when: terminal connected, ACCOUNT_LOGIN == challenge login,
// server == challenge server (starts with "JustMarkets-"), company contains "just", and account trade mode matches DEMO/LIVE.
#property strict
#property version   "1.00"
string g_nonce="",g_owner="",g_login="",g_server="",g_mode="";
bool Hex32(const string s){
 if(StringLen(s)!=32)return false;
 for(int i=0;i<32;i++){ushort c=StringGetCharacter(s,i);if(!((c>=48&&c<=57)||(c>=97&&c<=102)))return false;}
 return true;
}
bool ReadChallenge(){
 int h=FileOpen("ABUTRON_MT5_CUSTOMER_CHALLENGE_V6.txt",FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return false;
 string schema=FileReadString(h),nonce=FileReadString(h),owner=FileReadString(h),code=FileReadString(h),login=FileReadString(h),server=FileReadString(h),mode=FileReadString(h);
 FileClose(h);
 if(schema!="ABUTRON_MT5_CUSTOMER_V6"||!Hex32(nonce)||StringLen(owner)!=36||code!="JUST_MARKETS"||StringLen(login)<4||
    StringFind(server,"JustMarkets-")!=0||(mode!="DEMO"&&mode!="LIVE"))return false;
 g_nonce=nonce;g_owner=owner;g_login=login;g_server=server;g_mode=mode;return true;
}
bool Guard(){
 if(!TerminalInfoInteger(TERMINAL_CONNECTED))return false;
 if(IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))!=g_login)return false;
 // MT5 server names are case-insensitive: the broker reports "JustMarkets-Live7" for a config of "JustMarkets-LIVE7".
 if(StringCompare(AccountInfoString(ACCOUNT_SERVER),g_server,false)!=0)return false;
 string co=AccountInfoString(ACCOUNT_COMPANY);StringToLower(co);if(StringFind(co,"just")<0)return false;
 long tm=AccountInfoInteger(ACCOUNT_TRADE_MODE);
 if(g_mode=="LIVE"&&tm!=ACCOUNT_TRADE_MODE_REAL)return false;
 if(g_mode=="DEMO"&&tm!=ACCOUNT_TRADE_MODE_DEMO)return false;
 return true;
}

void AccountSnapshot(){
 int a=FileOpen("ABUTRON_JM_ACCOUNT_V1.txt",FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(a==INVALID_HANDLE)return;
 FileWriteString(a,"BALANCE\t"+DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE),2)+"\nEQUITY\t"+DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY),2)+"\nCURRENCY\t"+AccountInfoString(ACCOUNT_CURRENCY)+"\nPOSITIONS\t"+IntegerToString(PositionsTotal())+"\nORDERS\t"+IntegerToString(OrdersTotal())+"\nTRADE_ALLOWED\t"+IntegerToString((int)TerminalInfoInteger(TERMINAL_TRADE_ALLOWED))+"\nSERVER\t"+AccountInfoString(ACCOUNT_SERVER)+"\n");
 FileClose(a);
}
void Heartbeat(){
 if(g_nonce==""&&!ReadChallenge())return;
 if(!Guard())return;
 string tmp="ABUTRON_SESSION_HEARTBEAT_V1.tmp";
 int h=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABUTRON_MT5_NATIVE_HEARTBEAT_V1\r\n"+g_nonce+"\r\n"+g_owner+"\r\nJUST_MARKETS\r\n"+g_server+"\r\n"+g_mode+"\r\nCONNECTED\r\nNO_ORDER_FUNCTIONS\r\n");
 FileFlush(h);FileClose(h);
 FileMove(tmp,0,"ABUTRON_SESSION_HEARTBEAT_V1_"+g_nonce+".txt",FILE_REWRITE);
 AccountSnapshot();
}
// Runs as a SCRIPT (like the other ABUTRON broker feeds): scripts run even with algo trading disabled (AllowLiveTrading=0).
void OnStart(){ReadChallenge();while(!IsStopped()){Heartbeat();Sleep(2000);}}
