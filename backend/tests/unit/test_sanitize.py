from app.llm.base import ChatTurn
from app.llm.sanitize import MAX_CHARS, MAX_TURNS, sanitize_history, scrub


def test_scrubs_secrets_and_identifiers():
    text = ("token tg_abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG id cf_" + "a" * 43 +
            " order 6792eb0e-e411-4c78-a908-b1bd0d38454b mail me@x.com at 12.97123, 77.59456 phone 9876543210")
    out = scrub(text)
    for leaked in ("tg_abc", "cf_aaa", "6792eb0e", "me@x.com", "12.97123", "9876543210"):
        assert leaked not in out


def test_history_bounded():
    turns = [ChatTurn("user", "x" * 2000) for _ in range(20)]
    out = sanitize_history(turns)
    assert len(out) <= MAX_TURNS
    assert all(len(t.text) <= MAX_CHARS for t in out)
