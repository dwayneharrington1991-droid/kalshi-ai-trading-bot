"""ROAD TO 90 research Telegram: credential config check, bot identity, chat discovery, connection test.

DEVELOPMENT ONLY. Research bot only. Never touches the production Telegram bot or its files.
Credential file: ~/.kalshi-research/telegram_research.json (restricted folder). Fields: "bot_token", "chat_id".
The token is NEVER printed, logged or placed in an exception message. Network errors report only the HTTP status.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

CONFIG = Path(os.path.expanduser("~")) / ".kalshi-research" / "telegram_research.json"
TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")
API = "https://api.telegram.org/bot{token}/{method}"
TEST_TEXT = "ROAD TO 90 research connection test. Research only. Not a trade instruction. No action required."


class ConfigError(RuntimeError):
    pass


def load_config(path: Path = CONFIG) -> dict:
    if not path.exists():
        raise ConfigError(f"credential file not found: {path}. Create it and enter the new research bot token in the bot_token field.")
    data = json.loads(path.read_text(encoding="utf-8"))
    token = str(data.get("bot_token", "")).strip()
    if not token or token.startswith("PASTE_"):
        raise ConfigError(f"bot_token is empty in {path}. Enter the new research bot token there (not in chat).")
    if not TOKEN_RE.match(token):
        raise ConfigError("bot_token has an unexpected format; re-enter it exactly as BotFather issued it")
    return data


def _call(token: str, method: str, params: dict | None = None, timeout: int = 20) -> dict:
    url = API.format(token=token, method=method)
    body = json.dumps(params or {}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ConfigError(f"Telegram {method} failed with HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ConfigError(f"Telegram {method} network error") from None
    if not payload.get("ok"):
        raise ConfigError(f"Telegram {method} returned ok=false")
    return payload["result"]


def get_me(token: str) -> dict:
    me = _call(token, "getMe")
    if not me.get("is_bot"):
        raise ConfigError("the configured account is not a bot")
    return {"id": me["id"], "username": me.get("username"), "first_name": me.get("first_name")}


def discover_chat_id(token: str) -> dict | None:
    updates = _call(token, "getUpdates", {"limit": 100})
    chats = {}
    for u in updates:
        msg = u.get("message") or u.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            chats[chat["id"]] = {"chat_id": chat["id"], "type": chat.get("type"), "title": chat.get("title") or chat.get("username") or chat.get("first_name")}
    if not chats:
        return None
    return list(chats.values())[-1]


def send_test(token: str, chat_id) -> dict:
    res = _call(token, "sendMessage", {"chat_id": chat_id, "text": TEST_TEXT, "disable_notification": False})
    return {"message_id": res.get("message_id")}


def save_chat_id(chat_id, path: Path = CONFIG) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["chat_id"] = chat_id
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")


def template() -> dict:
    return {"bot_token": "PASTE_NEW_RESEARCH_BOT_TOKEN_HERE", "chat_id": None,
            "note": "Research bot only. Separate from the production Telegram bot. Never commit this file."}


def main() -> int:
    """Steps: load config -> verify bot identity -> discover chat id (needs one message sent to the bot first)
    -> send a harmless research connection test. Prints no token. Never touches the production bot."""
    try:
        cfg = load_config()
        token = cfg["bot_token"]
        me = get_me(token)
        print(f"bot identity verified: @{me['username']} (id {me['id']}), research bot")
        chat = cfg.get("chat_id")
        if not chat:
            found = discover_chat_id(token)
            if not found:
                print("no chat found yet: open the research bot in Telegram, press Start, send any message, then rerun.")
                return 2
            save_chat_id(found["chat_id"])
            chat = found["chat_id"]
            print(f"chat id retrieved and saved to the credential file: type={found['type']}")
        res = send_test(token, chat)
        print(f"connection test sent (message_id {res['message_id']}).")
        return 0
    except ConfigError as exc:
        print(f"setup stopped: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
