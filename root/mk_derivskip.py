import re,sys,os
D="/opt/abutron-ro-monitors-derivskip-20261127"
os.makedirs(D,exist_ok=True)
FLAGLINE='DERIV_REMOVED_FLAG=Path("/etc/abutron/deriv-removed-20261127")  # 2026-11-27 owner approved: Deriv removed\n'
def rep(s,a,b,cnt=1):
    assert s.count(a)==cnt,(a[:60],s.count(a)); return s.replace(a,b)
# ---- reconcile
s=open("/usr/local/sbin/abutron-six-broker-native-history-reconcile").read()
s=rep(s,'DERIV_REPORT=Path(','%sDERIV_REPORT=Path('%FLAGLINE)
s=rep(s,'''def inspect():
    deriv=load_report(DERIV_REPORT,190)
    if (deriv.get("schema")!="abutron.deriv.three_demo.native_dualproof.readonly.v1"
        or deriv.get("all_verified") is not True):
        raise ValueError("INDEPENDENT_DERIV_BROKER_PROOFS_UNVERIFIED")
    # FP account identity, current open positions and every native deal are
    # independently verified below. History does not authorize execution.
    derivmap={x["account_suffix"]:x for x in deriv["accounts"]}
    if sorted(derivmap)!=["6207","7593","9244"]:
        raise ValueError("DERIV_BROKER_ACCOUNT_SCOPE_CHANGED")
''','''def inspect():
    # 2026-11-27: with Deriv removed (flag file), Deriv DEMO windows are reported
    # as skipped and never counted as reconciled; FP DEMO checks are unchanged.
    deriv_removed=DERIV_REMOVED_FLAG.is_file()
    derivmap={}
    if not deriv_removed:
        deriv=load_report(DERIV_REPORT,190)
        if (deriv.get("schema")!="abutron.deriv.three_demo.native_dualproof.readonly.v1"
            or deriv.get("all_verified") is not True):
            raise ValueError("INDEPENDENT_DERIV_BROKER_PROOFS_UNVERIFIED")
        # FP account identity, current open positions and every native deal are
        # independently verified below. History does not authorize execution.
        derivmap={x["account_suffix"]:x for x in deriv["accounts"]}
        if sorted(derivmap)!=["6207","7593","9244"]:
            raise ValueError("DERIV_BROKER_ACCOUNT_SCOPE_CHANGED")
''')
s=rep(s,'''        or any(x[5]!="CONNECTED" for x in rows if (str(x[2]),x[3],x[4]) in supported and x[4]=="DEMO")):''',
'''        or any(x[5]!="CONNECTED" for x in rows if (str(x[2]),x[3],x[4]) in supported and x[4]=="DEMO"
               and not (deriv_removed and x[3]=="Deriv"))):''')
s=rep(s,'''        elif broker=="Deriv" and mode=="DEMO":
            x=deriv_one(cid,login,derivmap)
''','''        elif broker=="Deriv" and mode=="DEMO" and deriv_removed:
            x={"account_suffix":suffix,"broker":"Deriv","environment":"DEMO",
               "state":"DERIV_REMOVED_SKIPPED_NOT_RECONCILED",
               "cashflow_to_current_balance_certified":False,
               "selected_window_entry_exit_reconciled":False,
               "all_time_history_complete":False,"current_execution_ack":False}
        elif broker=="Deriv" and mode=="DEMO":
            x=deriv_one(cid,login,derivmap)
''')
s=rep(s,'''    passed=(len(demo)==5 and all(x["selected_window_entry_exit_reconciled"] for x in demo))
''','''    passed=(len(demo)==5 and all(x["selected_window_entry_exit_reconciled"] for x in demo))
    fp_demo=[x for x in demo if x["broker"]=="FP Markets"]
    fp_passed=(deriv_removed and len(fp_demo)==2
               and all(x["selected_window_entry_exit_reconciled"] for x in fp_demo))
''')
s=rep(s,'''            "state":"FIVE_DEMO_NATIVE_WINDOW_RECONCILED_LIVE_HISTORY_UNVERIFIED" if passed else "BLOCKED",''',
'''            "state":("FIVE_DEMO_NATIVE_WINDOW_RECONCILED_LIVE_HISTORY_UNVERIFIED" if passed else
                     "FP_DEMO_NATIVE_WINDOW_RECONCILED_DERIV_REMOVED" if fp_passed else "BLOCKED"),
            "deriv_removed_skipped":deriv_removed,
            "deriv_removed_fp_demo_windows_reconciled":fp_passed,''')
s=rep(s,'''    return 0 if result["five_demo_native_trade_windows_reconciled"] else 2''',
'''    return 0 if (result["five_demo_native_trade_windows_reconciled"]
                 or result.get("deriv_removed_fp_demo_windows_reconciled") is True) else 2''')
open(D+"/abutron-six-broker-native-history-reconcile","w").write(s)
# ---- equity observer
s=open("/usr/local/sbin/abutron-six-account-native-equity-observer").read()
s=rep(s,'ROOT=Path("/var/lib/abutron-v4-broker-crm-supervisor-6207")\n','ROOT=Path("/var/lib/abutron-v4-broker-crm-supervisor-6207")\n'+FLAGLINE)
s=rep(s,'''        or ledger.get("five_demo_native_trade_windows_reconciled") is not True''',
'''        or not (ledger.get("five_demo_native_trade_windows_reconciled") is True
                or (DERIV_REMOVED_FLAG.is_file()
                    and ledger.get("deriv_removed_skipped") is True
                    and ledger.get("deriv_removed_fp_demo_windows_reconciled") is True))''')
open(D+"/abutron-six-account-native-equity-observer","w").write(s)
# ---- daystart
s=open("/usr/local/sbin/abutron-six-daystart-broker-cash-ro").read()
s=rep(s,'PRIV=Path("/var/lib/private")\n','PRIV=Path("/var/lib/private")\n'+FLAGLINE)
s=rep(s,'''    if (fin.get("five_demo_native_trade_windows_reconciled") is not True or
        fin.get("fp_two_demo_balance_cashflows_reconciled") is not True):
        raise ValueError("SUPPORTED_NATIVE_HISTORY_PARENT_UNVERIFIED")''',
'''    deriv_removed=DERIV_REMOVED_FLAG.is_file()
    if (not (fin.get("five_demo_native_trade_windows_reconciled") is True or
             (deriv_removed and fin.get("deriv_removed_skipped") is True and
              fin.get("deriv_removed_fp_demo_windows_reconciled") is True)) or
        fin.get("fp_two_demo_balance_cashflows_reconciled") is not True):
        raise ValueError("SUPPORTED_NATIVE_HISTORY_PARENT_UNVERIFIED")''')
s=rep(s,'''    for suffix,login in DERIV_ACCTS:
        accounts.append(native_deriv(suffix,login,catalog["Deriv",suffix],midnight))''',
'''    for suffix,login in DERIV_ACCTS:
        if deriv_removed:
            accounts.append({"account_suffix":suffix,"broker":"Deriv","environment":"DEMO",
                             "state":"DERIV_REMOVED_SKIPPED_NOT_RECONSTRUCTED"})
            continue
        accounts.append(native_deriv(suffix,login,catalog["Deriv",suffix],midnight))''')
s=rep(s,'''            "deriv_fullrange_daystart_cash_balances_reconstructed":3,''',
'''            "deriv_fullrange_daystart_cash_balances_reconstructed":0 if deriv_removed else 3,
            "deriv_removed_skipped":deriv_removed,''')
open(D+"/abutron-six-daystart-broker-cash-ro","w").write(s)
for n in os.listdir(D): os.chmod(D+"/"+n,0o755)
print("ok")
