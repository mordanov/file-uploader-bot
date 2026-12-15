"""Gmail API client: token refresh, message listing and MIME parsing."""
import base64
import logging
import time
from typing import Any

import html2text
import httpx

from config import GmailAccountConfig, GmailConfig

logger = logging.getLogger(__name__)

_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1"
_MAX_ATTACH_BYTES = 50 * 1024 * 1024  # 50 MB – Telegram bot upload limit

# module-level token cache: mailbox_id → (access_token, expires_at)
_token_cache: dict[str, tuple[str, float]] = {}


async def get_access_token(config: GmailConfig, account: GmailAccountConfig) -> str:
    cached = _token_cache.get(account.mailbox_id)
    if cached and cached[1] > time.time() + 60:
        return cached[0]

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            _GOOGLE_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": account.refresh_token,
                "client_id": config.client_id,
                "client_secret": config.client_secret,
            },
        )
        resp.raise_for_status()
    data = resp.json()
    token = data["access_token"]
    expires_in = int(data.get("expires_in", 3600))
    _token_cache[account.mailbox_id] = (token, time.time() + expires_in)
    logger.debug("Token refreshed for mailbox %s", account.mailbox_id)
    # never log the token itself
    return token


async def _api_get(access_token: str, path: str, **params: Any) -> dict:
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{_GMAIL_API_BASE}/{path}",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
        )
        resp.raise_for_status()
    return resp.json()


async def list_inbox_message_ids(access_token: str, max_results: int = 50) -> list[str]:
    data = await _api_get(
        access_token,
        "users/me/messages",
        labelIds="INBOX",
        q="newer_than:2d",
        maxResults=max_results,
    )
    return [m["id"] for m in data.get("messages", [])]


async def get_message_raw(access_token: str, message_id: str) -> dict:
    return await _api_get(access_token, f"users/me/messages/{message_id}", format="full")


async def _fetch_attachment(access_token: str, message_id: str, attachment_id: str) -> bytes:
    data = await _api_get(
        access_token, f"users/me/messages/{message_id}/attachments/{attachment_id}"
    )
    return base64.urlsafe_b64decode(data["data"] + "==")


def _header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode_b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")


def _extract_text(payload: dict) -> str:
    mime = payload.get("mimeType", "")

    if mime == "text/plain":
        raw = payload.get("body", {}).get("data", "")
        return _decode_b64(raw) if raw else ""

    if mime == "text/html":
        raw = payload.get("body", {}).get("data", "")
        if not raw:
            return ""
        return html2text.html2text(_decode_b64(raw))

    if mime.startswith("multipart/"):
        parts = payload.get("parts", [])
        for part in parts:
            if part.get("mimeType") == "text/plain":
                text = _extract_text(part)
                if text:
                    return text
        for part in parts:
            text = _extract_text(part)
            if text:
                return text

    return ""


def _extract_attachment_metas(payload: dict) -> list[dict]:
    """Return list of {filename, mime_type, data_b64?, attachment_id?}."""
    result = []
    filename = payload.get("filename", "")
    if filename:
        mime_type = payload.get("mimeType", "application/octet-stream")
        body = payload.get("body", {})
        entry: dict[str, Any] = {"filename": filename, "mime_type": mime_type}
        if "data" in body:
            entry["data_b64"] = body["data"]
        elif "attachmentId" in body:
            entry["attachment_id"] = body["attachmentId"]
        result.append(entry)
        return result
    for part in payload.get("parts", []):
        result.extend(_extract_attachment_metas(part))
    return result


async def parse_email(
    config: GmailConfig,
    account: GmailAccountConfig,
    access_token: str,
    msg_data: dict,
) -> dict:
    payload = msg_data.get("payload", {})
    headers = payload.get("headers", [])
    message_id = msg_data["id"]

    subject = _header(headers, "subject") or "(no subject)"
    sender = _header(headers, "from") or "unknown"
    date = _header(headers, "date") or ""
    body = _extract_text(payload).strip()

    attachments = []
    for meta in _extract_attachment_metas(payload):
        filename = meta["filename"]
        mime_type = meta["mime_type"]
        try:
            if "data_b64" in meta:
                raw = base64.urlsafe_b64decode(meta["data_b64"] + "==")
            elif "attachment_id" in meta:
                raw = await _fetch_attachment(access_token, message_id, meta["attachment_id"])
            else:
                continue
        except Exception as e:
            logger.warning("Failed to fetch attachment %s for %s: %s", filename, account.mailbox_id, e)
            continue
        if len(raw) > _MAX_ATTACH_BYTES:
            logger.info("Skipping attachment %s: exceeds Telegram 50 MB limit", filename)
            continue
        attachments.append({"filename": filename, "mime_type": mime_type, "data": raw})

    return {
        "mailbox_id": account.mailbox_id,
        "mailbox_email": account.email,
        "message_id": message_id,
        "subject": subject,
        "sender": sender,
        "date": date,
        "body": body,
        "attachments": attachments,
    }
