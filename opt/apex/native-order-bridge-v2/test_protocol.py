#!/usr/bin/env python3
"""Fast no-broker contract tests; no real orders, credentials, or services."""
from __future__ import annotations
import importlib.util
import os
import sys
import tempfile
import time
import types
from pathlib import Path

# Mock imports ONLY for isolated protocol unit tests.
router = types.ModuleType("apex_signal_native_router_v1")
router.ea_state = lambda *args: (None, "NATIVE_MISSING")
router.manager = types.SimpleNamespace(state=lambda cid: Path("/nonexistent"))
router.read = lambda p: {}
router.BASE = Path("/tmp/test-feed-not-used")
router.DB = "/tmp/test-signup-not-used"
router.timestamp = lambda *args: False
sys.modules[router.__name__] = router
ledger = types.ModuleType("customer_order_ledger")
ledger.SYMBOLS = {"Volatility 75 Index.0"}
ledger.Blocked = type("Blocked", (RuntimeError,), {})
sys.modules[ledger.__name__] = ledger
path = Path(__file__).with_name("apex_native_order_runtime.py")
if not path.exists():
    path = Path("/opt/apex-client-mt5/apex_native_order_runtime.py")
if not path.exists():
    raise RuntimeError("APEX_NATIVE_RUNTIME_NOT_INSTALLED")
spec = importlib.util.spec_from_file_location("native_runtime_tested", path)
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
from optionc_native_v2_intent_contract import ContractViolation
key = "c" * 64
nonce = "d" * 32
login = "<num>"
server = "Deriv-Demo"
now = str(int(time.time()))


def test_receipts(directory: Path):
    receipt = directory / "receipt.txt"
    receipt.write_text("\n".join(["APEX_NATIVE_V2", key, "ACK", "BROKER_ORDER_ACK_POSITION_STILL_UNVERIFIED",
                                   "123", "456", now, nonce, login, server]) + "\n")
    x = runtime.parse_receipt(receipt, key, nonce, login, server)
    assert x["kind"] == "ACK" and x["deal"] == 456
    try:
        runtime.parse_receipt(receipt, "e" * 64, nonce, login, server)
        raise AssertionError("mismatched signal was accepted")
    except runtime.Refused:
        pass
    try:
        runtime.parse_receipt(receipt, key, nonce, "other", server)
        raise AssertionError("cross-account receipt was accepted")
    except runtime.Refused:
        pass
    receipt.write_text("\n".join(["APEX_NATIVE_V2", key, "UNKNOWN", "UNCERTAIN",
                                   "0", "0", now, nonce, login, server]) + "\n")
    assert runtime.parse_receipt(receipt, key, nonce, login, server)["kind"] == "UNKNOWN"
    print("PASS_IMMUTABLE_RECEIPT_SCHEMA_AND_ACCOUNT_BINDING")


def test_position_proof(directory: Path):
    proof = directory / "proof.txt"
    fields = ["APEX_BROKER_POSITION_V2", key, nonce, login, server,
              "Volatility 75 Index.0", "BUY", "123", "456", "789",
              "0.15", "100.00", "99.95", "100.10", "50.0", "100.0",
              "OPEN_PROTECTED", now, "0"]
    proof.write_text("\n".join(fields) + "\n")
    result = runtime.parse_position(proof, key, nonce, login, server)
    assert result["state"] == "OPEN_PROTECTED" and result["position"] == 789
    assert runtime.matches_position({"positions": [{"ticket": 789, "symbol": "Volatility 75 Index.0",
           "side": "BUY", "sl": 99.95, "tp": 100.10}]}, result)
    assert not runtime.matches_position({"positions": [{"ticket": 789, "symbol": "Volatility 75 Index.0",
           "side": "BUY", "sl": 0, "tp": 0}]}, result)
    fields[14] = "400.0"  # Wrong broker gross USD stop cannot be certified.
    proof.write_text("\n".join(fields) + "\n")
    try:
        runtime.parse_position(proof, key, nonce, login, server)
        raise AssertionError("unprotected broker position accepted")
    except (runtime.Refused, ContractViolation):
        pass
    print("PASS_BROKER_POSITION_TICKET_AND_USD_PROTECTION_VERIFICATION")


def test_atomic_request(directory: Path):
    path = directory / "APEX_NATIVE_ORDER_V1.req"
    lines = ["APEX_NATIVE_ORDER_V2", nonce, key, login, server,
             "Volatility 75 Index.0", "SELL", "0.15", "50", "100", now, "SEND_DEMO_ONLY"]
    runtime.atomic_native_request(path, lines)
    assert path.read_bytes() == ("\r\n".join(lines) + "\r\n").encode()
    try:
        runtime.atomic_native_request(path, lines)
        raise AssertionError("duplicate request overwritten")
    except runtime.Refused:
        pass
    print("PASS_ATOMIC_NATIVE_REQUEST_AND_NO_OVERWRITE")


with tempfile.TemporaryDirectory() as folder:
    directory = Path(folder)
    test_receipts(directory)
    test_position_proof(directory)
    test_atomic_request(directory)
print("PASS_ALL_NATIVE_PROTOCOL_UNIT_TESTS_NO_ORDERS_SUBMITTED")
