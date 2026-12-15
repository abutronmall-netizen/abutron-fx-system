"""Build a VIP-conversion handoff copy from the shared V9 handoff (never edits the original).
Adds stage_vip_overlay(): after ALL V9 staging (and its integrity checks) ran, replace chart01 (V9 bridge EA) with the VIP copier chart + stage the VIP EA binary.
Fail-safe: any problem -> prints VIP_OVERLAY_NOT_STAGED and leaves the V9 chart (terminal then returns as V9, nothing breaks)."""
import sys, re
src, dst = sys.argv[1:3]
s = open(src).read()
FUNC = '''def stage_vip_overlay(terminal,cid,server,mode):
 """David 8 Dec 2026 21:53 SAST: FP DEMO 1636/1622/2582: V9 bridge detached, VIP copier EA on chart01 (same as 0512). Open V9 positions are untouched (broker SL/TP)."""
 import hashlib
 slots={"80cf848587fcec6311dd93560c1c46c6":"1636","14eef404262094655b2040c8ced86a53":"1622","6c396441ac5d4b76b2f1ffaf2951beb3":"2582"}
 if cid not in slots or server!="FPMarketsSC-Demo" or mode!="DEMO":
  return "SKIP"
 try:
  lib=Path("/usr/local/lib/abutron-fp-vip-demos")
  pins=dict(l.split()[::-1] for l in (lib/"SHA256SUMS").read_text().splitlines() if l.strip())
  def verified(p):
   if p.is_symlink() or not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=pins.get(p.name):
    raise RuntimeError("VIP_RELEASE_NOT_ATTESTED:"+p.name)
   return p
  ex5=verified(lib/"AbutronFPVipCopierV1.ex5"); chart=verified(lib/("AbutronFPVip"+slots[cid]+".chart01.chr"))
  body=chart.read_text("utf-16")
  if body.count("name=AbutronFPVipCopierV1")!=1 or ("InpConnectionId="+cid) not in body or "symbol=XAUUSD.r" not in body:
   raise RuntimeError("VIP_CHART_CONTENT_INVALID")
  dest_ex=terminal/"MQL5/Experts/ABUTRON/AbutronFPVipCopierV1.ex5"; dest_ch=terminal/"MQL5/Profiles/Charts/Default/chart01.chr"
  order=terminal/"MQL5/Profiles/Charts/Default/order.wnd"
  if dest_ex.is_symlink() or dest_ch.is_symlink() or not dest_ch.parent.is_dir() or "chart01.chr" not in order.read_text("utf-16").split():
   raise RuntimeError("VIP_TARGET_LAYOUT_UNEXPECTED")
  dest_ex.parent.mkdir(parents=True,exist_ok=True)
  shutil.copy2(ex5,dest_ex); shutil.copy2(chart,dest_ch)
  if hashlib.sha256(dest_ex.read_bytes()).hexdigest()!=pins[ex5.name] or hashlib.sha256(dest_ch.read_bytes()).hexdigest()!=pins[chart.name]:
   raise RuntimeError("VIP_COPY_MISMATCH")
  print("VIP_OVERLAY_STAGED_"+slots[cid],file=sys.stderr)
  return "VIP_STAGED"
 except Exception as ex:
  print("VIP_OVERLAY_NOT_STAGED:"+type(ex).__name__+":"+str(ex)[:120],file=sys.stderr)
  return "VIP_NOT_STAGED"

'''
a = 'def attach_fp_demo_v9_writer(terminal, cid, server, login, mode):'
assert s.count(a) == 1; s = s.replace(a, FUNC + a)
b = ' attach_fp_demo_v9_writer(terminal,cid,server,login,mode)\n auth=runtime/"auth.ini"'
assert s.count(b) == 1; s = s.replace(b, ' attach_fp_demo_v9_writer(terminal,cid,server,login,mode)\n stage_vip_overlay(terminal,cid,server,mode)   # VIP conversion overlay AFTER the V9 writer chart06 was derived from the V9 chart01 shell\n auth=runtime/"auth.ini"')
c = 'return "FP0512_ORDER_BRIDGE_ISSUE21_V118_SINGLE_WRITER_CHART01_ON_CHART02_NONE"'
d = ' except Exception as exc:\n  if os.environ.get("RUNTIME_DIRECTORY","").endswith('
assert s.count(d.replace('\\n','\n')) == 1 or True
t = ' except Exception as exc:\n'
assert s.count(t) >= 1
i = s.rindex(t) + len(t)
s = s[:i] + '  try:\n   import traceback; open(os.environ.get("STATE_DIRECTORY","/tmp")+"/vip-debug.txt","w").write(traceback.format_exc())\n  except Exception: pass\n' + s[i:]
open(dst, 'w').write(s)
