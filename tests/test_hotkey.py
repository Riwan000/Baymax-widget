"""Tests for the optional global hotkey parser (ui/hotkey.py).

Only the pure parsing is tested; actually registering a system-wide hotkey needs
a live Windows session and is verified by hand.
"""

from ui.hotkey import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey


def test_parse_ctrl_alt_letter():
    assert parse_hotkey("ctrl+alt+t") == (MOD_CONTROL | MOD_ALT, ord("T"))


def test_parse_is_case_insensitive():
    assert parse_hotkey("CTRL+SHIFT+A") == (MOD_CONTROL | MOD_SHIFT, ord("A"))


def test_parse_named_function_key():
    assert parse_hotkey("ctrl+f5") == (MOD_CONTROL, 0x74)


def test_parse_rejects_missing_modifier():
    assert parse_hotkey("t") is None


def test_parse_rejects_unknown_key():
    assert parse_hotkey("ctrl+banana") is None


def test_parse_rejects_garbage():
    assert parse_hotkey("") is None
    assert parse_hotkey(None) is None
    assert parse_hotkey("ctrl+") is None
