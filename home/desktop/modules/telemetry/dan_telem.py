#!/usr/bin/env python3
"""CLI client for Dan's shared telemetry DB on XiaServer."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_URL = os.environ.get("DAN_TELEM_URL", "https://xiaserver.prairiedog-galaxy.ts.net:8458")


def _req(base: str, method: str, path: str, body: dict | None = None, timeout: float = 15.0) -> dict:
    url = base.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"XiaServer telemetry HTTP {exc.code}: {raw}")
    except Exception as exc:
        raise SystemExit(f"XiaServer telemetry unreachable ({url}): {exc}")


def _window_qs(args) -> str:
    params: dict[str, str] = {}
    if getattr(args, "yesterday", False):
        params["yesterday"] = "true"
    if getattr(args, "days", None) is not None:
        params["days"] = str(args.days)
    if getattr(args, "hours", None) is not None:
        params["hours"] = str(args.hours)
    if getattr(args, "date", None):
        params["date"] = args.date
    if getattr(args, "since", None):
        params["since"] = args.since
    if getattr(args, "until", None):
        params["until"] = args.until
    if getattr(args, "min_seconds", None) is not None:
        params["min_seconds"] = str(args.min_seconds)
    return ("?" + urllib.parse.urlencode(params)) if params else ""


def _fmt_day(d: dict) -> str:
    t = d["totals"]
    lines = [
        f"# Daily Work Map ({d['window']})",
        f"- Span: **{d['first_active'] or '-'}** -> **{d['last_active'] or '-'}**",
        f"- Work: **{t['work_hours']}h** ({t['work_minutes']}m) | High-value: {t['high_value_work_minutes']}m | Low-value: {t['low_value_work_minutes']}m | Calls: {t['call_minutes']}m",
        f"- Active screen: {t['active_hours']}h | Distraction: **{t['distraction_minutes']}m** | AFK: {t['afk_minutes']}m | Locked/Sleep: {t['locked_sleep_minutes']}m",
    ]
    if d["by_category"]:
        cats = ", ".join(f"{c['category']} {c['minutes']}m ({c['pct']}%)" for c in d["by_category"])
        lines.append(f"- Categories: {cats}")
    if d["active_sessions"]:
        lines.append("\n## Active Blocks")
        for b in d["active_sessions"]:
            lines.append(f"- {b['start']} - {b['end']} ({b['minutes']}m)")
    if d["off_computer_gaps_10m_plus"]:
        lines.append("\n## Off-Computer Gaps (>=10m)")
        for g in d["off_computer_gaps_10m_plus"]:
            lines.append(f"- {g['start']} - {g['end']} ({g['minutes']}m)")
    return "\n".join(lines)


def _fmt_distractions(d: dict) -> str:
    lines = [
        f"# Distraction Report ({d['window']})",
        f"- Total: **{d['total_distraction_minutes']}m** across {d['episode_count']} episodes | Tab-outs while T3 agent spinning: **{d['tabouts_while_t3_agent_running']}** | Switches/hr: {d['context_switches_per_active_hour']}",
    ]
    if d["top_distractors"]:
        lines.append("\n## Top Distractors")
        for x in d["top_distractors"]:
            lines.append(f"- `{x['destination']}`: **{x['minutes']}m** ({x['episodes']} episodes)")
    if d["top_trigger_patterns"]:
        lines.append("\n## Top Triggers (What Preceded Tab-Out)")
        for x in d["top_trigger_patterns"]:
            lines.append(f"- {x['pattern']}: {x['count']}x")
    if d["by_hour_of_day"]:
        hrs = ", ".join(f"{h['hour']}={h['minutes']}m" for h in d["by_hour_of_day"])
        lines.append(f"\n## By Hour (PT)\n- {hrs}")
    return "\n".join(lines)


def _fmt_t3(d: dict) -> str:
    h = d["human_time"]
    a = d["agent_leverage"]
    lines = [
        f"# T3 Code Efficiency ({d['window']})",
        f"- Human in-app time ({'exact hook' if d['has_hook_data'] else 'no hook events yet'}): **{h['total_minutes']}m** (composing {h['composing_minutes']}m | reading {h['reading_minutes']}m | reviewing {h['reviewing_minutes']}m | spinner-waiting **{h['waiting_spinner_minutes']}m**)",
        f"- High-value vs low-value: **{h['high_value_minutes']}m** high / {h['low_value_minutes']}m low | Thread switches: {h['thread_switches']}",
        f"- Agent output: {a['prompts_sent']} prompts (med {a['median_prompt_chars']} chars), {a['total_agent_minutes']}m agent-time in {a['wall_clock_agent_minutes']}m wall (**{a['concurrency_multiplier']}x** avg, peak {a['peak_concurrent_agents']})",
    ]
    if a["median_reply_latency_min"] is not None:
        lines.append(f"- Reply latency: median **{a['median_reply_latency_min']}m** (p90 {a['p90_reply_latency_min']}m)")
    if d["top_threads"]:
        lines.append("\n## Top Threads")
        for th in d["top_threads"][:12]:
            lines.append(
                f"- `[{th['value_tier']}]` **{th['project'] or '(none)'}** / {th['title']}: "
                f"human **{th['human_minutes']}m** (c:{th['composing_minutes']} r:{th['reading_minutes']} rev:{th['reviewing_minutes']} wait:{th['waiting_minutes']}), "
                f"agent {th['agent_minutes']}m, {th['prompts']} prompts"
            )
    return "\n".join(lines)


def _add_window_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--today", action="store_true")
    p.add_argument("--yesterday", action="store_true")
    p.add_argument("--days", type=int)
    p.add_argument("--hours", type=float)
    p.add_argument("--date")
    p.add_argument("--since")
    p.add_argument("--until")
    p.add_argument("--json", action="store_true")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dan-telem", description="Query Dan's shared telemetry DB on XiaServer")
    ap.add_argument("--url", default=DEFAULT_URL)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_h = sub.add_parser("health")
    p_h.add_argument("--json", action="store_true")

    p_d = sub.add_parser("day", help="Work hours map, active blocks, off-computer gaps")
    _add_window_flags(p_d)

    p_di = sub.add_parser("distractions", help="Distractors, triggers, and time-of-day patterns")
    _add_window_flags(p_di)
    p_di.add_argument("--min-seconds", type=float, default=15.0)

    p_t3 = sub.add_parser("t3", help="T3 Code human attention & efficiency metrics")
    _add_window_flags(p_t3)

    p_m = sub.add_parser("mark", help="Log a timestamped personal marker")
    p_m.add_argument("tag")
    p_m.add_argument("note", nargs="?", default="")

    p_t = sub.add_parser("tag", help="Tag a domain, repo, or project (e.g. high, low, distraction, deep-work)")
    p_t.add_argument("target")
    p_t.add_argument("value")
    p_t.add_argument("note", nargs="?", default="")

    p_s = sub.add_parser("sql", help="Run a read-only SELECT/WITH SQL query on XiaServer telemetry DB")
    p_s.add_argument("query")
    p_s.add_argument("--limit", type=int, default=100)

    args = ap.parse_args(argv)
    base = args.url

    if args.cmd == "health":
        res = _req(base, "GET", "/api/v1/health")
        print(json.dumps(res, indent=2))
    elif args.cmd == "day":
        res = _req(base, "GET", "/api/v1/day" + _window_qs(args))
        print(json.dumps(res, indent=2) if args.json else _fmt_day(res))
    elif args.cmd == "distractions":
        res = _req(base, "GET", "/api/v1/distractions" + _window_qs(args))
        print(json.dumps(res, indent=2) if args.json else _fmt_distractions(res))
    elif args.cmd == "t3":
        res = _req(base, "GET", "/api/v1/t3" + _window_qs(args))
        print(json.dumps(res, indent=2) if args.json else _fmt_t3(res))
    elif args.cmd == "mark":
        res = _req(base, "POST", "/api/v1/mark", {"tag": args.tag, "note": args.note})
        print(json.dumps(res, indent=2))
    elif args.cmd == "tag":
        res = _req(base, "POST", "/api/v1/tag", {"target": args.target, "value": args.value, "note": args.note})
        print(json.dumps(res, indent=2))
    elif args.cmd == "sql":
        res = _req(base, "POST", "/api/v1/sql", {"query": args.query, "limit": args.limit})
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
