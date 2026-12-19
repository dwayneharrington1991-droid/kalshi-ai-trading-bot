"""Tests for the research Telegram setup. Network is mocked; no real token is used. Checks token never leaks."""
import json
import urllib.error
import pytest
import research_road90_telegram_setup as S

FAKE = "123456789:" + "A" * 35


def test_missing_file_gives_a_clear_error_without_secrets(tmp_path):
    with pytest.raises(S.ConfigError) as e:
        S.load_config(tmp_path / "missing.json")
    assert "credential file not found" in str(e.value)


def test_placeholder_token_is_refused(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps(S.template()))
    with pytest.raises(S.ConfigError) as e:
        S.load_config(p)
    assert "bot_token is empty" in str(e.value)


def test_malformed_token_is_refused_without_echoing_it(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"bot_token": "not-a-token-XYZ"}))
    with pytest.raises(S.ConfigError) as e:
        S.load_config(p)
    assert "not-a-token" not in str(e.value)


def test_valid_token_loads(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"bot_token": FAKE}))
    assert S.load_config(p)["bot_token"] == FAKE


def test_http_error_never_contains_the_token(monkeypatch):
    def boom(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)
    monkeypatch.setattr(S.urllib.request, "urlopen", boom)
    with pytest.raises(S.ConfigError) as e:
        S.get_me(FAKE)
    assert FAKE not in str(e.value) and "HTTP 401" in str(e.value)


def test_network_error_never_contains_the_token(monkeypatch):
    def boom(req, timeout=0):
        raise urllib.error.URLError(f"failed for {req.full_url}")
    monkeypatch.setattr(S.urllib.request, "urlopen", boom)
    with pytest.raises(S.ConfigError) as e:
        S.get_me(FAKE)
    assert FAKE not in str(e.value)


def test_chat_discovery_picks_latest_chat(monkeypatch):
    updates = [{"message": {"chat": {"id": 111, "type": "private", "first_name": "A"}}},
               {"message": {"chat": {"id": 222, "type": "private", "first_name": "B"}}}]
    monkeypatch.setattr(S, "_call", lambda token, method, params=None, timeout=20: updates)
    assert S.discover_chat_id(FAKE)["chat_id"] == 222


def test_no_updates_returns_none(monkeypatch):
    monkeypatch.setattr(S, "_call", lambda token, method, params=None, timeout=20: [])
    assert S.discover_chat_id(FAKE) is None


def test_test_message_is_research_labelled(monkeypatch):
    seen = {}
    def fake(token, method, params=None, timeout=20):
        seen.update(params)
        return {"message_id": 7}
    monkeypatch.setattr(S, "_call", fake)
    S.send_test(FAKE, 222)
    assert "Research only" in seen["text"] and "Not a trade instruction" in seen["text"]


def test_save_chat_id_keeps_token_and_adds_chat(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"bot_token": FAKE, "chat_id": None}))
    S.save_chat_id(222, p)
    data = json.loads(p.read_text())
    assert data["chat_id"] == 222 and data["bot_token"] == FAKE
