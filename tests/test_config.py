import pytest

from data_agent import config


def test_get_returns_value(monkeypatch):
    monkeypatch.setenv("DA_TEST_SETTING", "hello")
    assert config.get("DA_TEST_SETTING") == "hello"


def test_get_uses_default(monkeypatch):
    monkeypatch.delenv("DA_TEST_SETTING", raising=False)
    assert config.get("DA_TEST_SETTING", "fallback") == "fallback"


def test_get_raises_when_missing(monkeypatch):
    monkeypatch.delenv("DA_TEST_SETTING", raising=False)
    with pytest.raises(RuntimeError, match="DA_TEST_SETTING"):
        config.get("DA_TEST_SETTING")
