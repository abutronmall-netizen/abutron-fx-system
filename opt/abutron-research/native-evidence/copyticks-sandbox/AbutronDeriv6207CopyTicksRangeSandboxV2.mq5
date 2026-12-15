#property strict
#property script_show_inputs
#property version "2.00"
#property description "ABUTRON read-only CopyTicksRange validation. Isolated MT5 terminal ONLY. No orders."

input int InpLookbackSeconds=60;
string SYM[5]={"Volatility 10 Index.0","Volatility 25 Index.0","Volatility 50 Index.0",
               "Volatility 75 Index.0","Volatility 100 Index.0"};

bool IsIsolatedApproved()
{
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO ||
      AccountInfoString(ACCOUNT_SERVER)!="Deriv-Demo" ||
      AccountInfoString(ACCOUNT_CURRENCY)!="USD" ||
      TerminalInfoInteger(TERMINAL_CONNECTED)==0)
   { Print("ABUTRON_COPYTICKS_DENIED_BROKER_OR_SESSION");return false; }
   string company=AccountInfoString(ACCOUNT_COMPANY);
   StringToLower(company);
   if(StringFind(company,"deriv")<0)
   { Print("ABUTRON_COPYTICKS_DENIED_COMPANY");return false; }
   string login=IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN));
   if(StringLen(login)<4 || StringSubstr(login,StringLen(login)-4)!="6207")
   { Print("ABUTRON_COPYTICKS_DENIED_ACCOUNT");return false; }
   // Separate opt-in marker must exist ONLY in a dedicated nontrading terminal.
   // Never create this marker in an existing client trading terminal.
   int f=FileOpen("ABUTRON_ISOLATED_READONLY_TERMINAL_V1.txt",
                  FILE_READ|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   if(f==INVALID_HANDLE)
   { Print("ABUTRON_COPYTICKS_DENIED_NOT_ISOLATED");return false; }
   string marker=FileReadString(f);
   string marker_account=FileReadString(f);
   FileClose(f);
   if(marker!="ABUTRON_ISOLATED_READONLY_TERMINAL_V1" || marker_account!=login)
   { Print("ABUTRON_COPYTICKS_DENIED_MARKER_OR_ACCOUNT");return false; }
   return true;
}

void OnStart()
{
   if(!IsIsolatedApproved())return;
   if(InpLookbackSeconds<10 || InpLookbackSeconds>90)
   { Print("ABUTRON_COPYTICKS_INVALID_WINDOW");return; }
   long captured=(long)TimeGMT();
   ulong first=(ulong)((captured-InpLookbackSeconds-2)*1000);
   ulong last=(ulong)((captured-2)*1000);
   string login=IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN));
   string path="ABUTRON_DERIV_NATIVE_COPYTICKS_ISOLATED_V2_"+IntegerToString(captured)+".tsv";
   // In an isolated terminal, Files/ is a private source outside the trading terminal.
   int file=FileOpen(path,FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   if(file==INVALID_HANDLE){Print("ABUTRON_COPYTICKS_CANNOT_OPEN_FILE");return;}
   FileWriteString(file,"ABUTRON_DERIV_NATIVE_COPYTICKS_ISOLATED_V2\n"+login+
                   "\nDeriv-Demo\nDEMO\n"+IntegerToString(captured)+
                   "\nsymbol\ttime_msc\tbid\task\tlast\tflags\n");
   int total=0;
   int errors=0;
   for(int k=0;k<5;k++)
   {
      if(!SymbolSelect(SYM[k],true))
      {errors++;Print("ABUTRON_COPYTICKS_SYMBOL_UNAVAILABLE ",SYM[k]);continue;}
      MqlTick ticks[];
      ResetLastError();
      int n=CopyTicksRange(SYM[k],ticks,COPY_TICKS_ALL,first,last);
      if(n<0 || n>10000)
      {
         int err=GetLastError();
         PrintFormat("ABUTRON_COPYTICKS_SOURCE_ERROR sym=%s count=%d err=%d",SYM[k],n,err);
         errors++;continue;
      }
      ulong previous=0;
      for(int i=0;i<n;i++)
      {
         MqlTick t=ticks[i];
         if(t.time_msc==0 || (ulong)t.time_msc<first || (ulong)t.time_msc>last ||
            (ulong)t.time_msc<previous || t.bid<=0 || t.ask<t.bid)
         {errors++;continue;}
         FileWriteString(file,SYM[k]+"\t"+IntegerToString((long)t.time_msc)+"\t"+
                  DoubleToString(t.bid,10)+"\t"+DoubleToString(t.ask,10)+"\t"+
                  DoubleToString(t.last,10)+"\t"+IntegerToString((long)t.flags)+"\n");
         previous=(ulong)t.time_msc;
         total++;
      }
      PrintFormat("ABUTRON_COPYTICKS_NATIVE_READONLY sym=%s rows=%d",SYM[k],n);
   }
   FileWriteString(file,"END\t"+IntegerToString(total)+"\t"+IntegerToString(errors)+"\n");
   FileFlush(file);
   FileClose(file);
   PrintFormat("ABUTRON_COPYTICKS_ISOLATED_VALIDATION_DONE rows=%d errors=%d orders=0",total,errors);
}
