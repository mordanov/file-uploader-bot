"""Gmail MCP search: direct MCP over HTTP + OpenAI Chat Completions loop.

Uses the MCP streamable-HTTP transport (JSON-RPC 2.0 POSTs).
openai.responses is not available in this SDK version; tool-call loop is manual.
"""
import json
import logging
from typing import Any

import httpx
from openai import AsyncOpenAI

from config import AppConfig, GmailAccountConfig, GmailConfig
import gmail_client

logger = logging.getLogger(__name__)

ALLOWED_GMAIL_TOOLS = {"search_threads", "get_thread", "get_message"}

_SYSTEM_PROMPT = (
    "You are an email search assistant. Help the user find and retrieve emails. "
    "Use the available search tools to answer the query. "
    "Present results with subject, sender, date, and a brief summary. "
    "Do not perform any action that modifies emails."
)
_MAX_TOOL_ROUNDS = 6
_JSONRPC_VERSION = "2.0"
_MCP_PROTOCOL_VERSION = "2024-11-05"


class MCPError(RuntimeError):
    pass


async def _mcp_post(client: httpx.AsyncClient, url: str, method: str, params: dict, req_id: int) -> dict:
    payload = {
        "jsonrpc": _JSONRPC_VERSION,
        "id": req_id,
        "method": method,
        "params": params,
    }
    resp = await client.post(
        url,
        json=payload,
        headers={"Content-Type": "application/json"},
    )
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise MCPError(f"MCP error on {method}: {data['error']}")
    return data.get("result", {})


async def _mcp_notify(client: httpx.AsyncClient, url: str, method: str, params: dict) -> None:
    """Send a JSON-RPC notification (no id, no response expected)."""
    payload = {"jsonrpc": _JSONRPC_VERSION, "method": method, "params": params}
    try:
        await client.post(url, json=payload, headers={"Content-Type": "application/json"})
    except Exception:
        pass  # notifications are fire-and-forget


def _mcp_tools_to_openai(mcp_tools: list[dict]) -> list[dict]:
    result = []
    for tool in mcp_tools:
        name = tool.get("name", "")
        if name not in ALLOWED_GMAIL_TOOLS:
            continue
        result.append({
            "type": "function",
            "function": {
                "name": name,
                "description": tool.get("description", ""),
                "parameters": tool.get("inputSchema", {"type": "object", "properties": {}}),
            },
        })
    return result


async def _run_search_for_account(
    query: str,
    account: GmailAccountConfig,
    config: AppConfig,
) -> str:
    assert config.gmail is not None
    gmail_cfg: GmailConfig = config.gmail
    mcp_url = gmail_cfg.mcp_server_url

    access_token = await gmail_client.get_access_token(gmail_cfg, account)
    auth_headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient(headers=auth_headers, timeout=30) as http:
        # Initialize MCP session
        try:
            await _mcp_post(
                http, mcp_url, "initialize",
                {
                    "protocolVersion": _MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "file-uploader-bot", "version": "1.0"},
                },
                req_id=1,
            )
        except Exception as e:
            logger.warning("MCP initialize failed for %s: %s", account.mailbox_id, e)
            return f"[{account.mailbox_id}] Search unavailable: MCP initialization failed."

        await _mcp_notify(http, mcp_url, "notifications/initialized", {})

        try:
            tools_result = await _mcp_post(http, mcp_url, "tools/list", {}, req_id=2)
        except Exception as e:
            return f"[{account.mailbox_id}] Search unavailable: could not list tools ({e})."

        mcp_tools = tools_result.get("tools", [])
        openai_tools = _mcp_tools_to_openai(mcp_tools)
        if not openai_tools:
            return f"[{account.mailbox_id}] No search tools available."

        openai_client = AsyncOpenAI(api_key=config.openai_api_key)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"Mailbox: {account.email}\n\n{query}"},
        ]

        req_id = 3
        for _ in range(_MAX_TOOL_ROUNDS):
            resp = await openai_client.chat.completions.create(
                model=config.openai_model,
                messages=messages,
                tools=openai_tools,
                tool_choice="auto",
            )
            choice = resp.choices[0]
            msg = choice.message
            messages.append(msg.model_dump(exclude_unset=True))

            if not msg.tool_calls:
                return msg.content or "[no results]"

            for tc in msg.tool_calls:
                tool_name = tc.function.name
                # enforce allowlist even after OpenAI returned it
                if tool_name not in ALLOWED_GMAIL_TOOLS:
                    tool_result = json.dumps({"error": f"Tool '{tool_name}' is not permitted."})
                else:
                    try:
                        args = json.loads(tc.function.arguments)
                        mcp_resp = await _mcp_post(
                            http, mcp_url, "tools/call",
                            {"name": tool_name, "arguments": args},
                            req_id=req_id,
                        )
                        req_id += 1
                        content = mcp_resp.get("content", [])
                        # MCP content is a list of {type, text} blocks
                        tool_result = " ".join(
                            block.get("text", "") for block in content if block.get("type") == "text"
                        ) or json.dumps(mcp_resp)
                    except Exception as e:
                        tool_result = json.dumps({"error": str(e)})

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": tool_result,
                })

        return "Search reached the tool-round limit without a final answer."


async def handle_search(query: str, config: AppConfig) -> list[str]:
    """Search all configured mailboxes; return one result string per mailbox."""
    assert config.gmail is not None
    results = []
    for account in config.gmail.accounts:
        try:
            result = await _run_search_for_account(query, account, config)
        except Exception as e:
            logger.error("Search failed for %s: %s", account.mailbox_id, e)
            result = f"[{account.mailbox_id}] Search failed: {e}"
        results.append(result)
    return results
