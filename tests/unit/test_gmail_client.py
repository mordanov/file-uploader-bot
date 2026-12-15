import base64
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import gmail_client


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def _make_part(mime: str, body_data: str = "", filename: str = "") -> dict:
    part: dict = {"mimeType": mime, "body": {"size": len(body_data), "data": _b64(body_data)}}
    if filename:
        part["filename"] = filename
    return part


def _make_msg_data(subject="Hello", sender="Alice <a@b.com>", to="me@b.com",
                   body_text="plain body", body_html="<p>html body</p>"):
    return {
        "id": "msgABC",
        "payload": {
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "To", "value": to},
                {"name": "Date", "value": "Mon, 1 Jan 2026 10:00:00 +0000"},
            ],
            "mimeType": "multipart/alternative",
            "parts": [
                _make_part("text/plain", body_text),
                _make_part("text/html", body_html),
            ],
            "body": {"size": 0},
        },
    }


def _make_account(mailbox_id="vera", email="vera@t.com", refresh_token="refresh"):
    acc = MagicMock()
    acc.mailbox_id = mailbox_id
    acc.email = email
    acc.refresh_token = refresh_token
    return acc


def _make_gmail_config(client_id="cid", client_secret="csec"):
    cfg = MagicMock()
    cfg.client_id = client_id
    cfg.client_secret = client_secret
    return cfg


# ---------------------------------------------------------------------------
# Token refresh / caching
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_access_token_refreshes_and_caches():
    gmail_client._token_cache.clear()

    async def fake_post(url, **kwargs):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"access_token": "tok123", "expires_in": 3600})
        return resp

    with patch("gmail_client.httpx.AsyncClient") as mock_cls:
        instance = AsyncMock()
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        instance.post = AsyncMock(side_effect=fake_post)
        mock_cls.return_value = instance

        config = _make_gmail_config()
        account = _make_account()

        tok = await gmail_client.get_access_token(config, account)
        assert tok == "tok123"
        assert "vera" in gmail_client._token_cache


@pytest.mark.asyncio
async def test_get_access_token_uses_cache_before_expiry():
    account = _make_account(mailbox_id="vera_cached")
    gmail_client._token_cache["vera_cached"] = ("cached_tok", time.time() + 3600)

    with patch("gmail_client.httpx.AsyncClient") as mock_cls:
        tok = await gmail_client.get_access_token(_make_gmail_config(), account)
        assert tok == "cached_tok"
        mock_cls.assert_not_called()


@pytest.mark.asyncio
async def test_get_access_token_does_not_log_token(caplog):
    gmail_client._token_cache.clear()

    async def fake_post(url, **kwargs):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"access_token": "SECRET_TOKEN_XYZ", "expires_in": 3600})
        return resp

    with patch("gmail_client.httpx.AsyncClient") as mock_cls:
        instance = AsyncMock()
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        instance.post = AsyncMock(side_effect=fake_post)
        mock_cls.return_value = instance

        import logging
        with caplog.at_level(logging.DEBUG, logger="gmail_client"):
            await gmail_client.get_access_token(_make_gmail_config(), _make_account(mailbox_id="log_test"))

    assert "SECRET_TOKEN_XYZ" not in caplog.text


# ---------------------------------------------------------------------------
# list_inbox_message_ids
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_list_inbox_uses_inbox_query():
    with patch("gmail_client._api_get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = {"messages": [{"id": "1"}, {"id": "2"}]}
        ids = await gmail_client.list_inbox_message_ids("tok")

    assert mock_get.called
    ids_result = ids
    assert ids_result == ["1", "2"]


@pytest.mark.asyncio
async def test_list_inbox_returns_empty_on_no_messages():
    with patch("gmail_client._api_get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = {}
        ids = await gmail_client.list_inbox_message_ids("tok")
    assert ids == []


# ---------------------------------------------------------------------------
# parse_email
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_parse_email_prefers_plain_text():
    msg = _make_msg_data(body_text="plain body", body_html="<p>html body</p>")
    parsed = await gmail_client.parse_email(
        _make_gmail_config(), _make_account(), "tok", msg
    )
    assert "plain body" in parsed["body"]
    assert "<p>" not in parsed["body"]


@pytest.mark.asyncio
async def test_parse_email_falls_back_to_html_via_html2text():
    msg = {
        "id": "msgHTMLONLY",
        "payload": {
            "headers": [
                {"name": "Subject", "value": "HTML only"},
                {"name": "From", "value": "a@b.com"},
                {"name": "To", "value": "me@b.com"},
                {"name": "Date", "value": "Mon, 1 Jan 2026 10:00:00 +0000"},
            ],
            "mimeType": "text/html",
            "body": {"size": 20, "data": _b64("<p>html body only</p>")},
            "parts": [],
        },
    }
    parsed = await gmail_client.parse_email(
        _make_gmail_config(), _make_account(), "tok", msg
    )
    assert "html body only" in parsed["body"]
    assert "<p>" not in parsed["body"]


@pytest.mark.asyncio
async def test_parse_email_extracts_metadata():
    msg = _make_msg_data(subject="Test Subject", sender="Bob <b@c.com>", to="me@c.com")
    parsed = await gmail_client.parse_email(
        _make_gmail_config(), _make_account(), "tok", msg
    )
    assert parsed["subject"] == "Test Subject"
    assert parsed["sender"] == "Bob <b@c.com>"
    assert parsed["message_id"] == "msgABC"
    assert parsed["mailbox_id"] == "vera"


@pytest.mark.asyncio
async def test_parse_email_includes_attachments():
    attachment_data = _b64("PNGDATA")
    msg = {
        "id": "msgATT",
        "payload": {
            "headers": [
                {"name": "Subject", "value": "With attachment"},
                {"name": "From", "value": "a@b.com"},
                {"name": "To", "value": "me@b.com"},
                {"name": "Date", "value": "Mon, 1 Jan 2026 10:00:00 +0000"},
            ],
            "mimeType": "multipart/mixed",
            "body": {"size": 0},
            "parts": [
                _make_part("text/plain", "body"),
                {
                    "mimeType": "image/png",
                    "filename": "photo.png",
                    "body": {"size": 7, "data": attachment_data},
                },
            ],
        },
    }
    parsed = await gmail_client.parse_email(
        _make_gmail_config(), _make_account(), "tok", msg
    )
    assert len(parsed["attachments"]) == 1
    assert parsed["attachments"][0]["filename"] == "photo.png"


@pytest.mark.asyncio
async def test_parse_email_non_ascii_filename():
    msg = {
        "id": "msgNON",
        "payload": {
            "headers": [
                {"name": "Subject", "value": "Привет"},
                {"name": "From", "value": "a@b.com"},
                {"name": "To", "value": "me@b.com"},
                {"name": "Date", "value": "Mon, 1 Jan 2026 10:00:00 +0000"},
            ],
            "mimeType": "multipart/mixed",
            "body": {"size": 0},
            "parts": [
                _make_part("text/plain", "body"),
                {
                    "mimeType": "application/pdf",
                    "filename": "документ.pdf",
                    "body": {"size": 4, "data": _b64("data")},
                },
            ],
        },
    }
    parsed = await gmail_client.parse_email(
        _make_gmail_config(), _make_account(), "tok", msg
    )
    assert parsed["attachments"][0]["filename"] == "документ.pdf"
