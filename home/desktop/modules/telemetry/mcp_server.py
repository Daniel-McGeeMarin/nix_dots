#!/usr/bin/env python3
"""Minimal stdio MCP server exposing Dan's XiaServer telemetry DB to T3/dstack/Dan_reflections."""

from __future__ import annotations

import json
import os
import subprocess
import sys


TELEM_BIN = os.environ.get("DAN_TELEM_BIN", "dan-telem")

WINDOW_PROPS = {
    "today": {"type": "boolean", "description": "Today's waking day (5:00 AM PT to now)."},
    "yesterday": {"type": "boolean", "description": "Yesterday's full waking day (5:00 AM PT to 5:00 AM PT)."},
    "days": {"type": "integer", "description": "Last N waking days including today."},
    "hours": {"type": "number", "description": "Last H hours."},
    "date": {"type": "string", "description": "Specific date YYYY-MM-DD (PT)."},
    "since": {"type": "string", "description": "Start ISO timestamp or YYYY-MM-DD."},
    "until": {"type": "string", "description": "End ISO timestamp or YYYY-MM-DD."},
}

TOOLS = [
    {
        "name": "telemetry_health",
        "description": "Check XiaServer telemetry DB status, row counts, and sync freshness across all sources.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "telemetry_day",
        "description": "Daily work-hours map: start/stop times, total work hours, high/low-value split, active sessions, off-computer gaps, and hourly breakdown.",
        "inputSchema": {"type": "object", "properties": WINDOW_PROPS},
    },
    {
        "name": "telemetry_distractions",
        "description": "Distraction report: top distractors (X, LinkedIn, YouTube, etc.), tab-out triggers (what preceded each detour & whether a T3 agent was spinning), and hour-of-day patterns.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **WINDOW_PROPS,
                "min_seconds": {"type": "number", "description": "Minimum distraction episode duration in seconds (default 15)."},
            },
        },
    },
    {
        "name": "telemetry_t3",
        "description": "T3 Code efficiency metrics (for dstack): per-thread human time (composing, reading, reviewing, spinner-waiting), agent concurrency, reply latency, thread switches, and high/low-value split.",
        "inputSchema": {"type": "object", "properties": WINDOW_PROPS},
    },
    {
        "name": "telemetry_mark",
        "description": "Log a timestamped personal marker in the shared XiaServer telemetry DB (e.g., tag='tired', 'walk', 'deep-block').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["tag"],
        },
    },
    {
        "name": "telemetry_tag",
        "description": "Override classification for a domain, repo, or T3 project (e.g., value='high'|'low'|'distraction'|'deep-work'|'comms').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "value": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["target", "value"],
        },
    },
    {
        "name": "telemetry_sql",
        "description": "Run a read-only SQLite SELECT/WITH query against XiaServer's shared telemetry DB (tables: raw_events, t3_threads, t3_runs, t3_prompts, tags, markers).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "description": "Max rows (default 100, max 500)."},
            },
            "required": ["query"],
        },
    },
]


def _append_window(cmd: list[str], args: dict) -> None:
    if args.get("today"):
        cmd.append("--today")
    if args.get("yesterday"):
        cmd.append("--yesterday")
    if args.get("days") is not None:
        cmd += ["--days", str(int(args["days"]))]
    if args.get("hours") is not None:
        cmd += ["--hours", str(float(args["hours"]))]
    if args.get("date"):
        cmd += ["--date", str(args["date"])]
    if args.get("since"):
        cmd += ["--since", str(args["since"])]
    if args.get("until"):
        cmd += ["--until", str(args["until"])]


def call_tool(name: str, args: dict) -> dict:
    if name == "telemetry_health":
        cmd = ["health"]
    elif name == "telemetry_day":
        cmd = ["day", "--json"]
        _append_window(cmd, args)
    elif name == "telemetry_distractions":
        cmd = ["distractions", "--json"]
        _append_window(cmd, args)
        if args.get("min_seconds") is not None:
            cmd += ["--min-seconds", str(float(args["min_seconds"]))]
    elif name == "telemetry_t3":
        cmd = ["t3", "--json"]
        _append_window(cmd, args)
    elif name == "telemetry_mark":
        cmd = ["mark", str(args["tag"])]
        if args.get("note"):
            cmd.append(str(args["note"]))
    elif name == "telemetry_tag":
        cmd = ["tag", str(args["target"]), str(args["value"])]
        if args.get("note"):
            cmd.append(str(args["note"]))
    elif name == "telemetry_sql":
        cmd = ["sql", str(args["query"]), "--limit", str(min(500, max(1, int(args.get("limit") or 100))))]
    else:
        return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}

    proc = subprocess.run([TELEM_BIN, *cmd], capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        return {"isError": True, "content": [{"type": "text", "text": f"dan-telem failed ({proc.returncode}): {proc.stderr or proc.stdout}"}]}
    return {"content": [{"type": "text", "text": proc.stdout}]}


def respond(req_id, result=None, error=None) -> None:
    msg = {"jsonrpc": "2.0", "id": req_id}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def main() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method")
        if method == "initialize":
            respond(req_id, {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "dan-telemetry", "version": "0.1.0"},
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            respond(req_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = req.get("params") or {}
            try:
                respond(req_id, call_tool(params.get("name", ""), params.get("arguments") or {}))
            except Exception as exc:
                respond(req_id, {"isError": True, "content": [{"type": "text", "text": str(exc)}]})
        elif req_id is not None:
            respond(req_id, error={"code": -32601, "message": f"Method not found: {method}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
