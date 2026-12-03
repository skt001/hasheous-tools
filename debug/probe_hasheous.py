#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "httpx>=0.27,<1",
# ]
# ///
"""Minimal Hasheous MCP probe: discover tools, look up one SHA-1, save JSON."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

DEFAULT_ENDPOINT = "https://hasheous.org/api/v1/Mcp"
PROTOCOL_VERSION = "2024-11-05"


def pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pretty(value) + "\n", encoding="utf-8")


def rpc(client: httpx.Client, endpoint: str, method: str, request_id: int | None,
        params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> dict[str, Any] | None:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        payload["id"] = request_id
    if params is not None:
        payload["params"] = params
    request_headers = headers if headers is not None else {}
    response = client.post(endpoint, json=payload, headers=request_headers)
    session_id = response.headers.get("mcp-session-id")
    if session_id:
        request_headers["Mcp-Session-Id"] = session_id
    response.raise_for_status()
    if not response.content:
        return None  # notification responses may be empty
    content_type = response.headers.get("content-type", "")
    body = response.text
    # Some MCP HTTP transports return Server-Sent Events rather than plain JSON.
    if "text/event-stream" in content_type or body.lstrip().startswith("event:") or body.lstrip().startswith("data:"):
        messages = []
        for line in body.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data and data != "[DONE]":
                    try:
                        messages.append(json.loads(data))
                    except json.JSONDecodeError:
                        pass
        for message in reversed(messages):
            if isinstance(message, dict) and (request_id is None or message.get("id") == request_id):
                return message
        raise RuntimeError(f"SSE response contained no matching JSON-RPC message: {body[:1000]}")
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Server returned non-JSON response ({content_type}): {body[:1000]}") from exc


def rpc_result(message: dict[str, Any] | None, method: str) -> dict[str, Any]:
    if message is None:
        raise RuntimeError(f"No response received for {method}")
    if "error" in message:
        raise RuntimeError(f"MCP {method} error: {pretty(message['error'])}")
    result = message.get("result")
    if not isinstance(result, dict):
        raise RuntimeError(f"Unexpected MCP {method} response: {pretty(message)}")
    return result


def key_norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def make_value(name: str, schema: dict[str, Any], sha1: str) -> Any:
    """Best-effort schema-driven argument construction; never hides the schema."""
    norm = key_norm(name)
    typ = schema.get("type")
    if norm in {"sha1", "sha", "hash", "hashvalue", "romhash", "hashsha1"} or "sha1" in norm:
        return sha1
    if norm in {"hashes", "hashlist", "roms", "signatures"}:
        item_schema = schema.get("items", {})
        if item_schema.get("type") == "string":
            return [sha1]
        if item_schema.get("type") == "object":
            return [make_object(item_schema, sha1)]
        # Try the most common shape, but the saved tool schema lets the user verify it.
        return [sha1]
    if typ == "object" or "properties" in schema:
        return make_object(schema, sha1)
    if typ == "array":
        item = schema.get("items", {})
        return [make_value(name, item, sha1)]
    if typ == "string":
        enum = schema.get("enum")
        return enum[0] if isinstance(enum, list) and enum else ""
    if typ == "integer":
        return schema.get("default", 0)
    if typ == "number":
        return schema.get("default", 0)
    if typ == "boolean":
        return schema.get("default", False)
    return schema.get("default")


def make_object(schema: dict[str, Any], sha1: str) -> dict[str, Any]:
    props = schema.get("properties", {})
    required = schema.get("required", [])
    out: dict[str, Any] = {}
    for name, prop_schema in props.items():
        if name in required or key_norm(name) in {
            "sha1", "sha", "hash", "hashvalue", "romhash", "hashsha1", "hashes", "hashlist"
        } or "sha1" in key_norm(name):
            out[name] = make_value(name, prop_schema, sha1)
    return out


def find_tool(tools: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((tool for tool in tools if tool.get("name") == name), None)


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe Hasheous MCP with one SHA-1 and save raw JSON results.")
    parser.add_argument("--sha1", required=True, help="ROM/file SHA-1 (40 hexadecimal characters)")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help=f"MCP endpoint (default: {DEFAULT_ENDPOINT})")
    parser.add_argument("--out", type=Path, default=Path("hasheous_probe"), help="output directory (default: ./hasheous_probe)")
    parser.add_argument("--tool", default="hasheous_lookup_hashes", help="lookup tool name")
    parser.add_argument("--no-details", action="store_true", help="do not call get_game_details even if a game ID is found")
    args = parser.parse_args()

    sha1 = args.sha1.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", sha1):
        parser.error("--sha1 must be exactly 40 hexadecimal characters")

    stamp = datetime.now(timezone.utc).isoformat()
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    # MCP Streamable HTTP servers may issue a session ID during initialize.
    with httpx.Client(timeout=45.0, follow_redirects=True) as client:
        init_msg = rpc(client, args.endpoint, "initialize", 1, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "hasheous-sha1-probe", "version": "0.1.0"},
        }, headers)
        init_result = rpc_result(init_msg, "initialize")
        rpc(client, args.endpoint, "notifications/initialized", None, headers=headers)

        tools_msg = rpc(client, args.endpoint, "tools/list", 2, {}, headers)
        tools_result = rpc_result(tools_msg, "tools/list")
        tools = tools_result.get("tools", [])
        if not isinstance(tools, list):
            raise RuntimeError("tools/list response did not contain a tools array")
        save_json(args.out / "initialize.json", {"checked_at_utc": stamp, "response": init_msg})
        save_json(args.out / "tools.json", {"checked_at_utc": stamp, "response": tools_msg})

        tool = find_tool(tools, args.tool)
        if tool is None:
            available = [t.get("name") for t in tools if isinstance(t, dict)]
            raise RuntimeError(f"Tool {args.tool!r} not advertised. Available tools: {available}. See {args.out / 'tools.json'}")
        schema = tool.get("inputSchema", {})
        tool_args = make_object(schema, sha1)
        # Ensure schema/arguments are recorded before the call, so failures remain diagnosable.
        save_json(args.out / "lookup_request.json", {
            "endpoint": args.endpoint,
            "tool": tool,
            "arguments_generated_from_inputSchema": tool_args,
            "sha1": sha1,
            "note": "Generated arguments are best-effort. Inspect tools.json and this request if the server rejects them.",
        })
        lookup_msg = rpc(client, args.endpoint, "tools/call", 3, {
            "name": args.tool,
            "arguments": tool_args,
        }, headers)
        lookup_result = rpc_result(lookup_msg, "tools/call")
        save_json(args.out / "lookup.json", {"checked_at_utc": stamp, "request": {"name": args.tool, "arguments": tool_args}, "response": lookup_msg})

        print(f"Endpoint: {args.endpoint}")
        print(f"Server: {init_result.get('serverInfo', {})}")
        print(f"Tools discovered: {len(tools)}")
        print(f"Lookup tool: {args.tool}")
        print("Lookup result:")
        print(pretty(lookup_result))

        if args.no_details:
            print(f"\nSaved JSON files under: {args.out.resolve()}")
            return 0

        # Do not assume a game-ID field name or response shape. Print the lookup result first;
        # only auto-call details when a plausible ID is present and the advertised schema fits.
        detail_tool = find_tool(tools, "hasheous_get_game_details")
        game_id = find_game_id(lookup_result)
        if detail_tool and game_id is not None:
            detail_schema = detail_tool.get("inputSchema", {})
            detail_args = make_id_args(detail_schema, game_id)
            save_json(args.out / "details_request.json", {"tool": detail_tool, "arguments": detail_args, "game_id_detected": game_id})
            detail_msg = rpc(client, args.endpoint, "tools/call", 4, {
                "name": detail_tool["name"], "arguments": detail_args,
            }, headers)
            detail_result = rpc_result(detail_msg, "tools/call")
            save_json(args.out / "details.json", {"checked_at_utc": stamp, "request": {"name": detail_tool["name"], "arguments": detail_args}, "response": detail_msg})
            print("\nGame details result:")
            print(pretty(detail_result))
        else:
            print("\nDetails call skipped: no plausible game ID detected or details tool not advertised.")
        print(f"\nSaved JSON files under: {args.out.resolve()}")
    return 0


def find_game_id(value: Any) -> str | int | None:
    """Look for explicit game-ID keys; avoid treating arbitrary nested IDs as game IDs."""
    if isinstance(value, dict):
        for key in ("gameId", "game_id", "GameId"):
            candidate = value.get(key)
            if isinstance(candidate, (str, int)) and str(candidate).strip():
                return candidate
        for child in value.values():
            found = find_game_id(child)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_game_id(child)
            if found is not None:
                return found
    elif isinstance(value, str):
        try:
            return find_game_id(json.loads(value))
        except (json.JSONDecodeError, TypeError):
            return None
    return None


def make_id_args(schema: dict[str, Any], game_id: str | int) -> dict[str, Any]:
    props = schema.get("properties", {})
    required = schema.get("required", [])
    out: dict[str, Any] = {}
    for name, prop_schema in props.items():
        norm = key_norm(name)
        if name in required or norm in {"id", "gameid", "gameidentifier"}:
            if norm in {"id", "gameid", "gameidentifier"}:
                out[name] = game_id
            elif prop_schema.get("type") == "string":
                out[name] = str(game_id)
            elif prop_schema.get("type") in {"integer", "number"}:
                try:
                    out[name] = int(game_id)
                except (ValueError, TypeError):
                    out[name] = game_id
            else:
                out[name] = prop_schema.get("default")
    return out


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except httpx.HTTPStatusError as exc:
        print(f"HTTP error: {exc.response.status_code} {exc.response.reason_phrase}\n{exc.response.text[:2000]}", file=sys.stderr)
        raise SystemExit(2)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
