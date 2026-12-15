"""ABUTRON APEX Deriv DEMO restored 13-symbol entry scope.

The 13-symbol raw MT5 feed and historical ledger MUST remain intact.
This allowlist is a fail-closed NEW-ORDER scope, not a position-closing command.
"""
TRADE_SYMBOLS=frozenset((
    'Volatility 10 Index.0',
    'Volatility 25 Index.0',
    'Volatility 50 Index.0',
    'Volatility 75 Index.0',
    'Volatility 100 Index.0',
    'Crash 150 Index.0',
    'Crash 300 Index.0',
    'Crash 600 Index.0',
    'Crash 1000 Index.0',
    'Boom 150 Index.0',
    'Boom 300 Index.0',
    'Boom 600 Index.0',
    'Boom 1000 Index.0',
))
assert len(TRADE_SYMBOLS)==13
