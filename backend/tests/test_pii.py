import os, sys, importlib.util

_spec = importlib.util.spec_from_file_location(
    "pii", os.path.join(os.path.dirname(__file__), "..", "app", "security", "pii.py"))
pii = importlib.util.module_from_spec(_spec)
sys.modules["pii"] = pii
_spec.loader.exec_module(pii)


def test_email_and_masking():
    r = pii.scan_pii("contact me at john.doe@example.com please")
    assert r.types == ["EMAIL"]
    assert r.sanitized_prompt == "contact me at [EMAIL_REDACTED] please"


def test_credit_card_luhn():
    assert pii.scan_pii("card 4111 1111 1111 1111").types == ["CREDIT_CARD"]
    assert not pii.scan_pii("order 1234 5678 9012 3456").has_pii


def test_egypt_national_id():
    r = pii.scan_pii("ID 29001011234567 thanks")
    assert r.types == ["NATIONAL_ID_EG"]
    assert not pii.scan_pii("number 99999999999999").has_pii


def test_egypt_phone_and_intl():
    assert "PHONE" in pii.scan_pii("call 01012345678").types
    assert "PHONE" in pii.scan_pii("call +201278186873").types
    assert "PHONE" in pii.scan_pii("call +1 415 555 2671").types


def test_ssn_iban():
    assert pii.scan_pii("ssn 123-45-6789").types == ["SSN_US"]
    assert pii.scan_pii("iban GB82 WEST 1234 5698 7654 32").types == ["IBAN"]


def test_clean_prompt():
    r = pii.scan_pii("Summarize the quarterly report in 3 bullets.")
    assert not r.has_pii and r.sanitized_prompt.startswith("Summarize")


def test_multiple():
    r = pii.scan_pii("a@b.co and 4111111111111111")
    assert r.counts == {"EMAIL": 1, "CREDIT_CARD": 1}
    assert "4111" not in r.sanitized_prompt
