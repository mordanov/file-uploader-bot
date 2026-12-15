import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import gmail_mcp
from gmail_mcp import ALLOWED_GMAIL_TOOLS


# ---------------------------------------------------------------------------
# Allowlist enforcement
# ---------------------------------------------------------------------------

def test_allowed_tools_contains_only_read_ops():
    assert ALLOWED_GMAIL_TOOLS == {"search_threads", "get_thread", "get_message"}


def test_allowed_tools_excludes_write_ops():
    write_ops = {
        "send_message", "reply", "forward", "trash_message", "trash_thread",
        "label_message", "label_thread", "create_draft", "update_draft",
        "mark_as_spam", "create_filter",
    }
    assert ALLOWED_GMAIL_TOOLS.isdisjoint(write_ops)


def test_mcp_tools_to_openai_filters_to_allowlist():
    mcp_tools = [
        {"name": "search_threads", "description": "Search", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "send_message", "description": "Send", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "trash_message", "description": "Trash", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "get_message", "description": "Get", "inputSchema": {"type": "object", "properties": {}}},
    ]
    result = gmail_mcp._mcp_tools_to_openai(mcp_tools)
    names = {t["function"]["name"] for t in result}
    assert names == {"search_threads", "get_message"}
    assert "send_message" not in names
    assert "trash_message" not in names


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_config(mcp_url="https://gmailmcp.example.com/mcp/v1"):
    cfg = MagicMock()
    cfg.gmail = MagicMock()
    cfg.gmail.mcp_server_url = mcp_url
    cfg.gmail.client_id = "cid"
    cfg.gmail.client_secret = "csec"
    cfg.openai_api_key = "oai_key"
    cfg.openai_model = "gpt-4o-mini"
    return cfg


def _make_account(mailbox_id="vera", email="vera@test.com"):
    acc = MagicMock()
    acc.mailbox_id = mailbox_id
    acc.email = email
    return acc


# ---------------------------------------------------------------------------
# _run_search_for_account — tool call blocked at execution
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_write_tool_blocked_at_execution():
    """Even if OpenAI somehow asks for a write tool, it must be blocked before execution."""
    tool_call = MagicMock()
    tool_call.type = "function"
    tool_call.function.name = "trash_message"
    tool_call.function.arguments = "{}"
    tool_call.id = "call_1"

    ai_msg = MagicMock()
    ai_msg.content = None
    ai_msg.tool_calls = [tool_call]
    ai_msg.model_dump = MagicMock(return_value={"role": "assistant", "content": None})

    final_msg = MagicMock()
    final_msg.content = "done"
    final_msg.tool_calls = None
    final_msg.model_dump = MagicMock(return_value={"role": "assistant", "content": "done"})

    mock_openai_client = MagicMock()
    mock_openai_client.chat.completions.create = AsyncMock(
        side_effect=[
            MagicMock(choices=[MagicMock(message=ai_msg, finish_reason="tool_calls")]),
            MagicMock(choices=[MagicMock(message=final_msg, finish_reason="stop")]),
        ]
    )

    with patch("gmail_mcp.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_mcp.AsyncOpenAI", return_value=mock_openai_client), \
         patch("gmail_mcp._mcp_post", new_callable=AsyncMock) as mock_post, \
         patch("gmail_mcp._mcp_notify", new_callable=AsyncMock):
        mock_post.side_effect = [
            {},  # initialize — return value not used
            {"tools": [
                {"name": "search_threads", "description": "s", "inputSchema": {"type": "object", "properties": {}}},
            ]},  # tools/list
            # should NOT be called — write tool blocked before MCP call
        ]

        result = await gmail_mcp._run_search_for_account(
            "Find emails", _make_account(), _make_config()
        )

    # trash_message was never POSTed to MCP as a tools/call
    tools_call_names = []
    for call_args in mock_post.call_args_list:
        # _mcp_post(http, url, method, params, req_id=...)
        args = call_args.args
        if len(args) >= 3 and args[2] == "tools/call":
            params = args[3] if len(args) > 3 else {}
            tools_call_names.append(params.get("name"))
    assert "trash_message" not in tools_call_names


# ---------------------------------------------------------------------------
# Credentials isolation — refresh tokens never reach OpenAI
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_refresh_token_not_sent_to_openai():
    captured_calls: list = []

    async def fake_completions_create(**kwargs):
        captured_calls.append(kwargs)
        msg = MagicMock()
        msg.content = "result"
        msg.tool_calls = None
        msg.model_dump = MagicMock(return_value={"role": "assistant", "content": "result"})
        return MagicMock(choices=[MagicMock(message=msg, finish_reason="stop")])

    mock_openai_client = MagicMock()
    mock_openai_client.chat.completions.create = fake_completions_create

    with patch("gmail_mcp.gmail_client.get_access_token", new_callable=AsyncMock, return_value="SECRET_ACCESS_TOKEN"), \
         patch("gmail_mcp.AsyncOpenAI", return_value=mock_openai_client), \
         patch("gmail_mcp._mcp_post", new_callable=AsyncMock) as mock_post, \
         patch("gmail_mcp._mcp_notify", new_callable=AsyncMock):
        mock_post.side_effect = [
            {},
            {"tools": [
                {"name": "search_threads", "description": "s", "inputSchema": {"type": "object", "properties": {}}},
            ]},
        ]
        await gmail_mcp._run_search_for_account(
            "Find email", _make_account(), _make_config()
        )

    for call_kwargs in captured_calls:
        text = str(call_kwargs)
        assert "SECRET_ACCESS_TOKEN" not in text


# ---------------------------------------------------------------------------
# handle_search — multi-mailbox aggregation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_handle_search_covers_both_mailboxes():
    cfg = _make_config()
    acc1 = _make_account("vera", "v@t.com")
    acc2 = _make_account("taisia", "t@t.com")
    cfg.gmail.accounts = [acc1, acc2]

    with patch("gmail_mcp._run_search_for_account", new_callable=AsyncMock) as mock_search:
        mock_search.side_effect = [
            "Result from vera",
            "Result from taisia",
        ]
        results = await gmail_mcp.handle_search("find email", cfg)

    assert len(results) == 2
    assert mock_search.call_count == 2


@pytest.mark.asyncio
async def test_handle_search_returns_error_when_one_mailbox_fails():
    cfg = _make_config()
    acc1 = _make_account("vera", "v@t.com")
    acc2 = _make_account("taisia", "t@t.com")
    cfg.gmail.accounts = [acc1, acc2]

    with patch("gmail_mcp._run_search_for_account", new_callable=AsyncMock) as mock_search:
        mock_search.side_effect = [Exception("network error"), "Result from taisia"]
        results = await gmail_mcp.handle_search("find email", cfg)

    # Both mailboxes attempted; partial failure surfaced in result
    assert len(results) == 2
    assert any("taisia" in r or "Result" in r for r in results)
    assert any("error" in r.lower() or "unavailable" in r.lower() or "vera" in r.lower() for r in results)
