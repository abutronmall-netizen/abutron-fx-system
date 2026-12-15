import sys
f='/opt/apex-client-portal/server.py'
s=open(f).read()
a='import abutron_mt5_portal_adapter\n'
assert s.count(a)==1
s=s.replace(a,a+'import abutron_client_trade_history\n')
b='        if self.path=="/account/api/client/account-health":\n'
assert s.count(b)==1
new='''        if self.path=="/account/api/client/trade-history":
            account=self.authenticated()
            if account is None:return
            if account[4]!="approved":return self.reply(403,{"available":False,"reason":"VERIFY_EMAIL_FIRST"})
            try:return self.reply(200,abutron_client_trade_history.client_snapshot(db_connect,account[0]))
            except (OSError,ValueError,TypeError,KeyError,OverflowError,sqlite3.Error):
                return self.reply(503,{"available":False,"reason":"TRADE_HISTORY_UNAVAILABLE"})
'''
s=s.replace(b,new+b)
open(f,'w').write(s); print("server.py patched")
