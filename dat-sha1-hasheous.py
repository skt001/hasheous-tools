#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "httpx>=0.27,<1",
# ]
# ///
"""DAT SHA-1 → Hasheous MCP lookup → normalized JSONL (dat-sha1-hasheous)."""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx

DEFAULT_ENDPOINT = "https://hasheous.org/api/v1/Mcp"
PROTOCOL_VERSION = "2024-11-05"
LOOKUP_TOOL = "hasheous_lookup_hashes"
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")

JSONL_FILES = (
    "games.jsonl",
    "game_countries.jsonl",
    "game_languages.jsonl",
    "roms.jsonl",
    "game_roms.jsonl",
    "processed_sha1.jsonl",
)


class JobAbort(Exception):
    """Non-zero exit: leave current SHA-1 unprocessed."""


class BusinessError(Exception):
    """Record status=error and continue to next SHA-1."""


def eprint(*args: Any, **kwargs: Any) -> None:
    print(*args, file=sys.stderr, **kwargs)


def parse_sse_message(body: str, request_id: int | None) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    for line in body.splitlines():
        if line.startswith("data:"):
            data = line[5:].strip()
            if data and data != "[DONE]":
                try:
                    parsed = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    messages.append(parsed)
    for message in reversed(messages):
        if request_id is None or message.get("id") == request_id:
            return message
    raise JobAbort(f"SSE response contained no matching JSON-RPC message: {body[:1000]}")


def parse_http_body(response: httpx.Response, request_id: int | None) -> dict[str, Any] | None:
    if not response.content:
        return None
    content_type = response.headers.get("content-type", "")
    body = response.text
    if (
        "text/event-stream" in content_type
        or body.lstrip().startswith("event:")
        or body.lstrip().startswith("data:")
    ):
        return parse_sse_message(body, request_id)
    try:
        data = response.json()
    except json.JSONDecodeError as exc:
        raise JobAbort(
            f"Server returned non-JSON response ({content_type}): {body[:1000]}"
        ) from exc
    if not isinstance(data, dict):
        raise JobAbort(f"JSON-RPC response is not an object: {body[:1000]}")
    return data


def post_rpc(
    client: httpx.Client,
    endpoint: str,
    method: str,
    request_id: int | None,
    params: dict[str, Any] | None,
    headers: dict[str, str],
    *,
    sha1_for_log: str | None = None,
) -> dict[str, Any] | None:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        payload["id"] = request_id
    if params is not None:
        payload["params"] = params

    def once() -> httpx.Response:
        response = client.post(endpoint, json=payload, headers=headers)
        # Keep the session id (returned by initialize) for subsequent requests.
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        return response

    try:
        response = once()
    except httpx.TimeoutException as exc:
        tag = f" on sha1={sha1_for_log}" if sha1_for_log else ""
        eprint(f"Timeout{tag}. Stopping. Resume later with the same --out-dir.")
        raise JobAbort(str(exc)) from exc
    except httpx.HTTPError as exc:
        tag = f" on sha1={sha1_for_log}" if sha1_for_log else ""
        eprint(f"Connection error{tag}: {exc}. Stopping. Resume later with the same --out-dir.")
        raise JobAbort(str(exc)) from exc

    if response.status_code == 429:
        eprint("Rate limited (HTTP 429). Waiting 60s before one retry...")
        time.sleep(60)
        try:
            response = once()
        except httpx.TimeoutException as exc:
            eprint("Timeout after 429 retry. Stopping. Resume later with the same --out-dir.")
            raise JobAbort(str(exc)) from exc
        except httpx.HTTPError as exc:
            eprint(f"Connection error after 429 retry: {exc}. Stopping. Resume later with the same --out-dir.")
            raise JobAbort(str(exc)) from exc
        if response.status_code == 429:
            eprint("Still rate limited (HTTP 429). Stopping. Resume later with the same --out-dir.")
            raise JobAbort("HTTP 429 after retry")
        if response.status_code >= 400:
            tag = f" on sha1={sha1_for_log}" if sha1_for_log else ""
            eprint(
                f"HTTP {response.status_code}{tag}. Stopping. Resume later with the same --out-dir."
            )
            raise JobAbort(f"HTTP {response.status_code}")
    elif response.status_code >= 400:
        tag = f" on sha1={sha1_for_log}" if sha1_for_log else ""
        eprint(
            f"HTTP {response.status_code}{tag}. Stopping. Resume later with the same --out-dir."
        )
        raise JobAbort(f"HTTP {response.status_code}")

    return parse_http_body(response, request_id)


def extract_sha1s_from_dat(dat_path: Path) -> list[str]:
    try:
        tree = ET.parse(dat_path)
    except ET.ParseError as exc:
        eprint(f"DAT XML parse error: {exc}")
        raise SystemExit(1) from exc
    except OSError as exc:
        eprint(f"DAT read error: {exc}")
        raise SystemExit(1) from exc

    root = tree.getroot()
    ordered: list[str] = []
    seen: set[str] = set()
    for rom in root.iter("rom"):
        raw = rom.get("sha1")
        if raw is None:
            continue
        sha1 = raw.strip().lower()
        if not SHA1_RE.fullmatch(sha1):
            eprint(f"Skipping invalid SHA-1: {raw!r}")
            continue
        if sha1 in seen:
            continue
        seen.add(sha1)
        ordered.append(sha1)
    return ordered


def repair_jsonl_tail(path: Path) -> None:
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    if not text:
        return
    lines = text.splitlines(keepends=True)
    if not lines:
        return
    # Drop trailing incomplete line (no final newline and/or invalid JSON on last line).
    changed = False
    while lines:
        last = lines[-1]
        payload = last.strip()
        if not payload:
            lines.pop()
            changed = True
            continue
        try:
            json.loads(payload)
            break
        except json.JSONDecodeError:
            lines.pop()
            changed = True
    # A surviving last line may lack its trailing newline (crash mid-write);
    # without one the next append would glue onto it and corrupt both lines.
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
        changed = True
    if changed:
        path.write_text("".join(lines), encoding="utf-8")


def load_jsonl_objects(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                # Mid-file corruption: treat as fatal for safety of resume sets.
                eprint(f"JSONL parse error in non-tail line of {path.name}; aborting.")
                raise SystemExit(1)
            if isinstance(obj, dict):
                out.append(obj)
    return out


def append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def extract_search_data(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("isError") is True:
        raise BusinessError("tool result isError=true")

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured

    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                try:
                    parsed = json.loads(item["text"])
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    return parsed

    raise JobAbort("neither structuredContent nor content text available")


def classify_and_games(
    search_data: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    games = search_data.get("games")
    if games is None or not isinstance(games, list):
        raise JobAbort("games is missing or not an array")

    consistency_ok = True
    if "count" in search_data:
        count = search_data["count"]
        if isinstance(count, bool) or not isinstance(count, int) or count != len(games):
            consistency_ok = False
            eprint(f"count/games length mismatch: count={count!r} len(games)={len(games)}")

    if not consistency_ok:
        status = "warn"
    elif len(games) >= 1:
        status = "hit"
    else:
        status = "miss"
    return status, games


def write_game_records(
    out_dir: Path,
    games: list[dict[str, Any]],
    keys: dict[str, set[Any]],
) -> None:
    games_path = out_dir / "games.jsonl"
    countries_path = out_dir / "game_countries.jsonl"
    languages_path = out_dir / "game_languages.jsonl"
    roms_path = out_dir / "roms.jsonl"
    game_roms_path = out_dir / "game_roms.jsonl"

    for game in games:
        if not isinstance(game, dict):
            continue
        game_id = game.get("id")
        if not isinstance(game_id, int):
            try:
                game_id = int(game_id)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                eprint(f"Skipping game without integer id: {game.get('id')!r}")
                continue

        if game_id not in keys["games"]:
            rec = {
                "id": game_id,
                "name": game.get("name", ""),
                "year": game.get("year", ""),
                "publisher": game.get("publisher", ""),
                "platform": game.get("platform", ""),
                "score": game.get("score", 0),
            }
            append_jsonl(games_path, rec)
            keys["games"].add(game_id)

        countries = game.get("countries")
        if isinstance(countries, dict) and countries:
            for code, name in countries.items():
                pair = (game_id, str(code))
                if pair in keys["countries"]:
                    continue
                append_jsonl(
                    countries_path,
                    {"game_id": game_id, "code": str(code), "name": name},
                )
                keys["countries"].add(pair)

        languages = game.get("languages")
        if isinstance(languages, dict) and languages:
            for code, name in languages.items():
                pair = (game_id, str(code))
                if pair in keys["languages"]:
                    continue
                append_jsonl(
                    languages_path,
                    {"game_id": game_id, "code": str(code), "name": name},
                )
                keys["languages"].add(pair)

        matched = game.get("matchedRoms")
        if not isinstance(matched, list):
            continue
        for rom in matched:
            if not isinstance(rom, dict):
                continue
            rom_id = rom.get("id")
            if not isinstance(rom_id, int):
                try:
                    rom_id = int(rom_id)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    eprint(f"Skipping rom without integer id: {rom.get('id')!r}")
                    continue
            if rom_id not in keys["roms"]:
                append_jsonl(
                    roms_path,
                    {
                        "id": rom_id,
                        "name": rom.get("name", ""),
                        "size": rom.get("size", 0),
                        "crc": rom.get("crc", ""),
                        "md5": rom.get("md5", ""),
                        "sha1": rom.get("sha1", ""),
                        "sha256": rom.get("sha256", ""),
                    },
                )
                keys["roms"].add(rom_id)
            pair = (game_id, rom_id)
            if pair not in keys["game_roms"]:
                append_jsonl(game_roms_path, {"game_id": game_id, "rom_id": rom_id})
                keys["game_roms"].add(pair)


def record_processed(out_dir: Path, sha1: str, status: str, processed: set[str]) -> None:
    if sha1 in processed:
        return
    append_jsonl(out_dir / "processed_sha1.jsonl", {"sha1": sha1, "status": status})
    processed.add(sha1)


def ensure_lookup_args(schema: dict[str, Any], sha1: str) -> dict[str, Any]:
    props = schema.get("properties")
    if not isinstance(props, dict) or "sha1" not in props:
        eprint("inputSchema has no sha1 property")
        raise SystemExit(1)
    return {"sha1": sha1}


def main() -> int:
    parser = argparse.ArgumentParser(description="DAT SHA-1 → Hasheous MCP → JSONL")
    parser.add_argument("--dat", required=True, type=Path, help="No-Intro DAT path")
    parser.add_argument("--out-dir", type=Path, default=Path("output"), help="JSONL output directory")
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_ENDPOINT,
        help=f"MCP endpoint (default: {DEFAULT_ENDPOINT})",
    )
    args = parser.parse_args()

    if not args.dat.is_file():
        eprint(f"DAT not found: {args.dat}")
        return 1

    sha1_list = extract_sha1s_from_dat(args.dat)
    if not sha1_list:
        eprint("No valid SHA-1 found in DAT")
        return 1

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    for name in JSONL_FILES:
        repair_jsonl_tail(out_dir / name)

    processed: set[str] = set()
    for obj in load_jsonl_objects(out_dir / "processed_sha1.jsonl"):
        s = obj.get("sha1")
        if isinstance(s, str) and SHA1_RE.fullmatch(s.strip().lower()):
            processed.add(s.strip().lower())

    keys: dict[str, set[Any]] = {
        "games": set(),
        "roms": set(),
        "countries": set(),
        "languages": set(),
        "game_roms": set(),
    }
    for obj in load_jsonl_objects(out_dir / "games.jsonl"):
        if "id" in obj:
            keys["games"].add(obj["id"])
    for obj in load_jsonl_objects(out_dir / "roms.jsonl"):
        if "id" in obj:
            keys["roms"].add(obj["id"])
    for obj in load_jsonl_objects(out_dir / "game_countries.jsonl"):
        if "game_id" in obj and "code" in obj:
            keys["countries"].add((obj["game_id"], str(obj["code"])))
    for obj in load_jsonl_objects(out_dir / "game_languages.jsonl"):
        if "game_id" in obj and "code" in obj:
            keys["languages"].add((obj["game_id"], str(obj["code"])))
    for obj in load_jsonl_objects(out_dir / "game_roms.jsonl"):
        if "game_id" in obj and "rom_id" in obj:
            keys["game_roms"].add((obj["game_id"], obj["rom_id"]))

    pending = [s for s in sha1_list if s not in processed]
    total = len(sha1_list)
    done0 = total - len(pending)

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=45.0, follow_redirects=True) as client:
        init_msg = post_rpc(
            client,
            args.endpoint,
            "initialize",
            1,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "dat-sha1-hasheous", "version": "0.1.0"},
            },
            headers,
        )
        if not isinstance(init_msg, dict) or "error" in init_msg:
            eprint(f"initialize failed: {init_msg}")
            return 1
        if not isinstance(init_msg.get("result"), dict):
            eprint("initialize: result is not an object")
            return 1

        post_rpc(client, args.endpoint, "notifications/initialized", None, None, headers)

        tools_msg = post_rpc(client, args.endpoint, "tools/list", 2, {}, headers)
        if not isinstance(tools_msg, dict) or "error" in tools_msg:
            eprint(f"tools/list failed: {tools_msg}")
            return 1
        tools_result = tools_msg.get("result")
        if not isinstance(tools_result, dict):
            eprint("tools/list: result is not an object")
            return 1
        tools = tools_result.get("tools")
        if not isinstance(tools, list):
            eprint("tools/list: tools is not an array")
            return 1

        lookup_tool = next(
            (t for t in tools if isinstance(t, dict) and t.get("name") == LOOKUP_TOOL),
            None,
        )
        if lookup_tool is None:
            eprint(f"Tool {LOOKUP_TOOL!r} not advertised")
            return 1
        schema = lookup_tool.get("inputSchema")
        if not isinstance(schema, dict):
            eprint("lookup tool has no inputSchema object")
            return 1

        rpc_id = 3
        finished = done0
        for sha1 in pending:
            finished += 1
            pct = 100.0 * finished / total if total else 100.0
            eprint(f"[{finished}/{total}] Processing SHA-1: {sha1} ({pct:.1f}%)")

            tool_args = ensure_lookup_args(schema, sha1)
            try:
                lookup_msg = post_rpc(
                    client,
                    args.endpoint,
                    "tools/call",
                    rpc_id,
                    {"name": LOOKUP_TOOL, "arguments": tool_args},
                    headers,
                    sha1_for_log=sha1,
                )
            except JobAbort:
                return 1
            rpc_id += 1

            if not isinstance(lookup_msg, dict):
                eprint(f"Empty tools/call response for {sha1}. Stopping.")
                return 1

            if "error" in lookup_msg:
                eprint(f"JSON-RPC error for {sha1}: {lookup_msg['error']}")
                record_processed(out_dir, sha1, "error", processed)
                continue

            result = lookup_msg.get("result")
            if not isinstance(result, dict):
                eprint(f"tools/call result is not an object for {sha1}. Stopping.")
                return 1

            try:
                if result.get("isError") is True:
                    raise BusinessError("isError=true")
                search_data = extract_search_data(result)
                status, games = classify_and_games(search_data)
            except BusinessError as exc:
                eprint(f"Business error for {sha1}: {exc}")
                record_processed(out_dir, sha1, "error", processed)
                continue
            except JobAbort as exc:
                eprint(f"Response format error for {sha1}: {exc}. Stopping.")
                return 1

            try:
                if status in ("hit", "warn") and games:
                    write_game_records(out_dir, games, keys)
                record_processed(out_dir, sha1, status, processed)
            except OSError as exc:
                eprint(f"Write error for {sha1}: {exc}. Stopping.")
                return 1

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except JobAbort as exc:
        eprint(str(exc))
        raise SystemExit(1) from exc
