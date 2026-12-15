#!/usr/bin/env python3
"""Patch just the dispatcher exception-to-exit mapping (not execution logic)."""
from pathlib import Path
import ast
from difflib import unified_diff
SRC=Path("/var/lib/abutron-mcp/abutron-apex11-6207-existing-v4-dispatch.py")
STAGED=Path("/var/tmp/abutron-apex11-6207-dispatch-status-fix-20261116.py")
orig=SRC.read_text()
old="""if __name__=='__main__':
    p=argparse.ArgumentParser()
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument('--probe',action='store_true')
    m.add_argument('--dispatch',action='store_true')
    args=p.parse_args()
    try:run(args.dispatch)
    except Exception as ex:
        print(json.dumps(dict(state='NO_NEW_APEX_NATIVE_ORDER_REQUEST',
             reason=type(ex).__name__+':'+str(ex)[:180],
             orders_confirmed=0,broker_order_ack=False,live_enabled=False)))
        # A missing fresh signal is normal between M5 bars, not a service failure.
        if args.dispatch and not any(str(ex).startswith(x) for x in (
            'NO_FRESH_SAME_SIGNAL_BROKER_NATIVE_ORDER_CHECK',
            'EXCLUSIVE_NATIVE_WRITER_BUSY',
            'SIGNAL_ALREADY_RESERVED_OR_PROCESSED')):
            sys.exit(2)
"""
new="""# A genuinely absent request is an ordinary scheduler tick, not a failure.
# Do not treat account/owner/CRM/ACK refusals as no-requests or mark them
# successful. The broker order dispatcher logic above is unchanged.
_IDLE_NO_ORDER_REASONS = frozenset((
    'NO_FRESH_SAME_SIGNAL_BROKER_NATIVE_ORDER_CHECK',
    'EXCLUSIVE_NATIVE_WRITER_BUSY',
    'SIGNAL_ALREADY_RESERVED_OR_PROCESSED',
))


def _dispatch_exception_status(exc, *, dispatch):
    idle = (dispatch and isinstance(exc, FeedRefused)
            and str(exc) in _IDLE_NO_ORDER_REASONS)
    if idle:
        return 'NO_NEW_APEX_NATIVE_ORDER_REQUEST', 0
    return ('APEX_NATIVE_DISPATCH_REFUSED' if dispatch
            else 'APEX_NATIVE_PROBE_REFUSED'), 2


if __name__=='__main__':
    p=argparse.ArgumentParser()
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument('--probe',action='store_true')
    m.add_argument('--dispatch',action='store_true')
    args=p.parse_args()
    try:
        run(args.dispatch)
    except Exception as ex:
        state, exit_code = _dispatch_exception_status(
            ex, dispatch=args.dispatch)
        print(json.dumps(dict(
            state=state,
            reason=type(ex).__name__+':'+str(ex)[:180],
            orders_confirmed=0,
            broker_order_ack=False,
            live_enabled=False)))
        sys.exit(exit_code)
"""
if orig.count(old)!=1:
    raise RuntimeError("DISPATCHER_SOURCE_ANCHOR_CHANGED_ABORT")
candidate=orig.replace(old,new)
ast.parse(candidate, filename=str(STAGED))
assert candidate[:candidate.index(new)]==orig[:orig.index(old)]
STAGED.write_text(candidate)
STAGED.chmod(0o600)
print("SCOPE_CHECK_PATCH_ONLY_EXCEPTION_WRAPPER")
for line in unified_diff(orig.splitlines(),candidate.splitlines(),
                         fromfile="production-before",tofile="staged"):
    print(line)
print("STAGED",STAGED,len(candidate))
