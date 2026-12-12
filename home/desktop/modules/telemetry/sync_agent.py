#!/usr/bin/env python3
"""Lightweight laptop enricher + incremental XiaServer sync agent.

1. Enriches local ActivityWatch spool (127.0.0.1:5600) every 5s with:
   - Session lock/sleep state (hyprlock/lockscreen + logind PrepareForSleep + clock jump)
   - Active calls (PipeWire/PulseAudio uncorked mic capture via pactl)
   - Focused terminal foreground process, CWD, and git repo (walks only focused terminal's subtree)
2. Incrementally syncs ActivityWatch events + T3 Code history metadata (no prompt text)
   every 60s to the canonical SQLite DB on XiaServer over Tailscale HTTPS.
   Offline/unreachable XiaServer retries cleanly on the next tick with zero data loss.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


RUNNING = True
TERMINAL_CLASSES = {"foot", "kitty", "alacritty", "ghostty", "wezterm", "org.wezfurlong.wezterm"}
SHELL_NAMES = {"zsh", "bash", "sh", "fish", "dash", "nu", "tmux"}
WRAPPER_NAMES = {"node", "python", "python3", "python3.11", "python3.12", "python3.13", "bun", "deno", "env"}
IGNORE_MIC_APPS = {"cava", "easyeffects", "pavucontrol", "pw-top", "pipewire", "wispr-flow"}


def _handle_stop(_signum, _frame):
    global RUNNING
    RUNNING = False


def iso_utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat().replace("+00:00", "Z")


def parse_iso_ts(val: str | None) -> float | None:
    if not val:
        return None
    s = str(val).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).timestamp()


def sanitize_url(url: str | None) -> tuple[str, str]:
    if not url:
        return "", ""
    try:
        p = urllib.parse.urlsplit(url)
    except Exception:
        return "", ""
    host = (p.hostname or "").lower().removeprefix("www.")
    clean = urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    return host, clean


def browser_family_from_bucket(bucket_id: str) -> str:
    low = bucket_id.lower()
    if any(k in low for k in ("firefox", "librewolf", "zen")):
        return "firefox"
    if any(k in low for k in ("chrome", "chromium", "brave", "vivaldi", "edge")):
        return "chromium"
    return ""


class LocalAW:
    def __init__(self, host: str, port: int, hostname: str):
        self.base = f"http://{host}:{port}/api/0"
        self.hostname = hostname
        self.created: set[str] = set()

    def _req(self, method: str, path: str, body: dict | list | None = None, timeout: float = 4.0):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else None

    def ensure_bucket(self, bucket_id: str, event_type: str) -> bool:
        if bucket_id in self.created:
            return True
        try:
            self._req(
                "POST",
                f"/buckets/{urllib.parse.quote(bucket_id, safe='')}",
                {"client": "dan-telemetry-agent", "type": event_type, "hostname": self.hostname},
            )
            self.created.add(bucket_id)
            return True
        except urllib.error.HTTPError as exc:
            if exc.code in (304, 409):
                self.created.add(bucket_id)
                return True
            return False
        except Exception:
            return False

    def heartbeat(self, bucket_id: str, event_type: str, data: dict, pulsetime: float) -> None:
        if not self.ensure_bucket(bucket_id, event_type):
            return
        try:
            self._req(
                "POST",
                f"/buckets/{urllib.parse.quote(bucket_id, safe='')}/heartbeat?pulsetime={pulsetime}",
                {"timestamp": iso_utc(), "duration": 0, "data": data},
            )
        except Exception:
            self.created.discard(bucket_id)

    def post_event(self, bucket_id: str, event_type: str, start_dt: datetime, dur: float, data: dict) -> None:
        if not self.ensure_bucket(bucket_id, event_type):
            return
        try:
            self._req(
                "POST",
                f"/buckets/{urllib.parse.quote(bucket_id, safe='')}/events",
                [{"timestamp": iso_utc(start_dt), "duration": max(0.0, float(dur)), "data": data}],
            )
        except Exception:
            self.created.discard(bucket_id)

    def buckets(self) -> dict:
        try:
            res = self._req("GET", "/buckets/")
            return res if isinstance(res, dict) else {}
        except Exception:
            return {}

    def events(self, bucket_id: str, start: datetime, end: datetime, limit: int = 20000) -> list[dict]:
        qs = urllib.parse.urlencode({"start": iso_utc(start), "end": iso_utc(end), "limit": str(limit)})
        try:
            res = self._req("GET", f"/buckets/{urllib.parse.quote(bucket_id, safe='')}/events?{qs}", timeout=8.0)
            return res if isinstance(res, list) else []
        except Exception:
            return []


class SleepWatcher:
    def __init__(self, dbus_monitor_bin: str):
        self.dbus_monitor_bin = dbus_monitor_bin
        self.sleeping = False
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def start(self):
        if not self.dbus_monitor_bin:
            return
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        cmd = [
            self.dbus_monitor_bin,
            "--system",
            "type='signal',interface='org.freedesktop.login1.Manager',member='PrepareForSleep'",
        ]
        while RUNNING:
            try:
                self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                assert self._proc.stdout is not None
                for line in self._proc.stdout:
                    if not RUNNING:
                        break
                    if "boolean true" in line:
                        with self._lock:
                            self.sleeping = True
                    elif "boolean false" in line:
                        with self._lock:
                            self.sleeping = False
            except Exception:
                pass
            time.sleep(2)

    def is_sleeping(self) -> bool:
        with self._lock:
            return self.sleeping

    def stop(self):
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass


def is_locked(pgrep_bin: str) -> bool:
    for proc in ("hyprlock", "swaylock"):
        try:
            if subprocess.run([pgrep_bin, "-x", proc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0).returncode == 0:
                return True
        except Exception:
            pass
    return False


def read_call_state(pactl_bin: str) -> dict:
    mic_apps: set[str] = set()
    if pactl_bin:
        try:
            out = subprocess.check_output([pactl_bin, "list", "source-outputs"], text=True, stderr=subprocess.DEVNULL, timeout=2.0)
            cur: dict[str, str] = {}
            blocks: list[dict[str, str]] = []
            for line in out.splitlines():
                if line.startswith("Source Output #"):
                    if cur:
                        blocks.append(cur)
                    cur = {}
                else:
                    s = line.strip()
                    if s.startswith("Corked:"):
                        cur["corked"] = s.split(":", 1)[1].strip().lower()
                    elif s.startswith("application.name ="):
                        cur["app"] = s.split("=", 1)[1].strip().strip('"')
                    elif s.startswith("application.process.binary ="):
                        cur["binary"] = s.split("=", 1)[1].strip().strip('"')
                    elif s.startswith("media.name ="):
                        cur["media"] = s.split("=", 1)[1].strip().strip('"')
            if cur:
                blocks.append(cur)
            for b in blocks:
                if b.get("corked") == "yes":
                    continue
                if "peak detect" in b.get("media", "").lower():
                    continue
                name = (b.get("app") or b.get("binary") or "unknown").strip()
                if name.lower() not in IGNORE_MIC_APPS:
                    mic_apps.add(name)
        except Exception:
            pass
    return {
        "status": "call" if mic_apps else "idle",
        "app": ", ".join(sorted(mic_apps))[:120],
    }


def _child_pids(pid: int) -> list[int]:
    kids: list[int] = []
    task_dir = Path(f"/proc/{pid}/task")
    try:
        for tid_dir in task_dir.iterdir():
            ch_file = tid_dir / "children"
            try:
                for tok in ch_file.read_text(encoding="utf-8").split():
                    if tok.isdigit():
                        kids.append(int(tok))
            except Exception:
                continue
    except Exception:
        pass
    return kids


def _friendly_cmd(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        parts = [p.decode("utf-8", "ignore") for p in raw.split(b"\0") if p]
        if parts:
            arg0 = os.path.basename(parts[0]).lstrip(".").removesuffix("-wrapped")
            if arg0 and arg0 not in WRAPPER_NAMES:
                return arg0[:64]
            for tok in parts[1:4]:
                if not tok.startswith("-"):
                    base = os.path.basename(tok)
                    if base:
                        return base[:64]
    except Exception:
        pass
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()[:64]
    except Exception:
        return ""


def _nearest_git_root(cwd: str) -> tuple[str, str]:
    if not cwd:
        return "", ""
    p = Path(cwd)
    home = Path.home()
    while True:
        if (p / ".git").exists():
            return p.name, str(p)
        if p == p.parent or p == home:
            break
        p = p.parent
    return "", ""


def read_terminal_state(hyprctl_bin: str) -> dict | None:
    """Resolve foreground process + git repo strictly by walking focused terminal's child tree."""
    if not hyprctl_bin:
        return None
    try:
        out = subprocess.check_output([hyprctl_bin, "activewindow", "-j"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
        win = json.loads(out)
    except Exception:
        return None
    if not isinstance(win, dict) or not win.get("pid"):
        return None
    cls = str(win.get("class") or "").strip()
    if cls.lower() not in TERMINAL_CLASSES:
        return None

    term_pid = int(win["pid"])
    desc: list[int] = []
    stack = _child_pids(term_pid)
    seen = {term_pid}
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        desc.append(cur)
        stack.extend(_child_pids(cur))
    if not desc:
        return None

    non_shells = [p for p in desc if _friendly_cmd(p).lower() not in SHELL_NAMES]
    chosen = max(non_shells) if non_shells else max(desc)
    fg_cmd = _friendly_cmd(chosen)
    try:
        fg_cwd = os.readlink(f"/proc/{chosen}/cwd")
    except Exception:
        fg_cwd = ""
    git_repo, _ = _nearest_git_root(fg_cwd)
    return {
        "term_app": cls,
        "fg_cmd": fg_cmd,
        "fg_cwd": fg_cwd[:240],
        "git_repo": git_repo[:80],
    }


def _bucket_source(bucket_id: str) -> str | None:
    if bucket_id.startswith("aw-watcher-window"):
        return "window"
    if bucket_id.startswith("aw-watcher-afk"):
        return "afk"
    if bucket_id.startswith("aw-watcher-web"):
        return "web"
    if bucket_id.startswith("aw-watcher-session"):
        return "session"
    if bucket_id.startswith("aw-watcher-media"):
        return "media"
    if bucket_id.startswith("aw-watcher-terminal"):
        return "terminal"
    if bucket_id.startswith("aw-watcher-t3-activity"):
        return "t3_activity"
    return None


def _event_key(device: str, bucket: str, start_ts: float, extra: str = "") -> str:
    raw = f"{device}|{bucket}|{int(round(start_ts * 1000))}|{extra}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def collect_aw_delta(aw: LocalAW, device: str, since_ts: float, now_dt: datetime) -> list[dict]:
    start_dt = datetime.fromtimestamp(max(0.0, since_ts - 300.0), tz=timezone.utc)
    buckets = aw.buckets()
    out: list[dict] = []
    for bid in sorted(buckets.keys()):
        src = _bucket_source(bid)
        if src is None:
            continue
        bfam = browser_family_from_bucket(bid) if src == "web" else ""
        for ev in aw.events(bid, start_dt, now_dt):
            s_ts = parse_iso_ts(ev.get("timestamp"))
            if s_ts is None:
                continue
            dur = max(0.0, float(ev.get("duration") or 0.0))
            if dur < 0.25:
                continue
            e_ts = s_ts + dur
            d = ev.get("data") or {}
            dom, url_clean = sanitize_url(d.get("url")) if src == "web" else ("", "")
            extra = str(d.get("thread_id") or "") + "|" + str(d.get("state") or "") if src == "t3_activity" else ""
            out.append({
                "event_key": _event_key(device, bid, s_ts, extra),
                "device": device,
                "source": src,
                "bucket": bid,
                "start_ts": round(s_ts, 3),
                "end_ts": round(e_ts, 3),
                "app": str(d.get("app") or d.get("term_app") or ""),
                "title": str(d.get("title") or ""),
                "domain": dom,
                "url_clean": url_clean,
                "browser_family": bfam,
                "fg_cmd": str(d.get("fg_cmd") or ""),
                "cwd": str(d.get("fg_cwd") or ""),
                "git_repo": str(d.get("git_repo") or ""),
                "thread_id": str(d.get("thread_id") or ""),
                "project": str(d.get("project") or ""),
                "t3_state": str(d.get("state") or "") if src == "t3_activity" else "",
                "thread_status": str(d.get("thread_status") or ""),
                "status": str(d.get("status") or ""),
                "meta": {k: d[k] for k in ("keystroke_count", "paste_count", "char_delta", "submitted", "reason") if k in d},
            })
    return out


def collect_t3_delta(t3_db: Path, device: str, since_ts: float) -> tuple[list[dict], list[dict], list[dict]]:
    """Incrementally read T3 thread/run/prompt metadata (zero prompt text) since watermark."""
    if not t3_db.exists():
        return [], [], []
    since_iso = datetime.fromtimestamp(max(0.0, since_ts - 120.0), tz=timezone.utc).isoformat().replace("+00:00", "Z")
    uri = f"file:{urllib.parse.quote(str(t3_db))}?mode=ro"
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON;")
        conn.execute("PRAGMA busy_timeout = 1500;")

        projects = {r["project_id"]: (r["title"] or r["project_id"]) for r in conn.execute("SELECT project_id, title FROM projection_projects")}

        threads = []
        for r in conn.execute(
            """
            SELECT thread_id, project_id, title, created_at, updated_at, archived_at,
                   json_extract(payload_json, '$.branch') AS branch,
                   json_extract(payload_json, '$.lineage.relationshipToParent') AS rel,
                   json_extract(payload_json, '$.lineage.rootThreadId') AS root_tid,
                   json_extract(payload_json, '$.settledAt') AS settled_at
            FROM orchestration_v2_projection_threads
            WHERE updated_at >= ?
            ORDER BY updated_at DESC
            LIMIT 5000
            """,
            (since_iso,),
        ):
            threads.append({
                "thread_id": r["thread_id"],
                "device": device,
                "project": projects.get(r["project_id"], r["project_id"] or ""),
                "title": r["title"] or "",
                "branch": r["branch"] or "",
                "is_subagent": r["rel"] == "subagent",
                "root_thread_id": r["root_tid"] or r["thread_id"],
                "created_ts": parse_iso_ts(r["created_at"]),
                "updated_ts": parse_iso_ts(r["updated_at"]),
                "settled_ts": parse_iso_ts(r["settled_at"]),
                "archived_ts": parse_iso_ts(r["archived_at"]),
            })

        runs = []
        for r in conn.execute(
            """
            SELECT r.run_id, r.thread_id, r.provider, r.status, r.requested_at, r.completed_at,
                   json_extract(r.payload_json, '$.startedAt') AS started_at,
                   json_extract(r.payload_json, '$.modelSelection.model') AS model,
                   json_extract(t.payload_json, '$.lineage.relationshipToParent') AS rel
            FROM orchestration_v2_projection_runs r
            LEFT JOIN orchestration_v2_projection_threads t ON t.thread_id = r.thread_id
            WHERE r.requested_at >= ? OR r.completed_at >= ?
            ORDER BY r.requested_at DESC
            LIMIT 10000
            """,
            (since_iso, since_iso),
        ):
            runs.append({
                "run_id": r["run_id"],
                "device": device,
                "thread_id": r["thread_id"],
                "provider": r["provider"] or "",
                "model": r["model"] or "",
                "status": r["status"] or "",
                "requested_ts": parse_iso_ts(r["requested_at"]),
                "started_ts": parse_iso_ts(r["started_at"] or r["requested_at"]),
                "completed_ts": parse_iso_ts(r["completed_at"]),
                "is_subagent": r["rel"] == "subagent",
            })

        # Prompt metadata ONLY: timestamp + text length, never raw text.
        prompts = []
        for r in conn.execute(
            """
            SELECT message_id, thread_id, created_at,
                   LENGTH(COALESCE(json_extract(payload_json, '$.text'), '')) AS char_len
            FROM orchestration_v2_projection_messages
            WHERE created_at >= ?
              AND role = 'user'
              AND COALESCE(json_extract(payload_json, '$.createdBy'), 'user') = 'user'
            ORDER BY created_at DESC
            LIMIT 10000
            """,
            (since_iso,),
        ):
            cts = parse_iso_ts(r["created_at"])
            if cts is None:
                continue
            prompts.append({
                "prompt_id": r["message_id"],
                "device": device,
                "thread_id": r["thread_id"],
                "created_ts": cts,
                "char_len": int(r["char_len"] or 0),
            })

        return threads, runs, prompts
    except Exception:
        return [], [], []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def post_to_xiaserver(server_url: str, payload: dict, timeout: float = 15.0) -> bool:
    url = server_url.rstrip("/") + "/api/v1/ingest"
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    default_since = (datetime.now(timezone.utc) - timedelta(days=7)).timestamp()
    return {"last_aw_ts": default_since, "last_t3_ts": default_since}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def sync_once(aw: LocalAW, t3_db: Path, server_url: str, state_path: Path, device: str) -> bool:
    state = load_state(state_path)
    now_dt = datetime.now(timezone.utc)
    now_ts = now_dt.timestamp()

    events = collect_aw_delta(aw, device, float(state.get("last_aw_ts") or now_ts - 86400), now_dt)
    threads, runs, prompts = collect_t3_delta(t3_db, device, float(state.get("last_t3_ts") or now_ts - 86400))

    if not events and not threads and not runs and not prompts:
        return True

    # Chunk large initial backfills into 1,500-event batches to stay well below server body cap.
    ok = True
    for i in range(0, max(1, len(events)), 1500):
        batch = {
            "events": events[i:i + 1500],
            "t3_threads": threads if i == 0 else [],
            "t3_runs": runs if i == 0 else [],
            "t3_prompts": prompts if i == 0 else [],
        }
        if not post_to_xiaserver(server_url, batch):
            ok = False
            break

    if ok:
        state["last_aw_ts"] = now_ts
        state["last_t3_ts"] = now_ts
        save_state(state_path, state)
    return ok


def start_t3_cors_proxy(aw_host: str, aw_port: int, proxy_port: int) -> ThreadingHTTPServer | None:
    """Loopback-only CORS forwarder strictly for T3 Code's passive telemetry hook."""
    upstream = f"http://{aw_host}:{aw_port}"
    allowed = re.compile(r"^/api/0/(info|buckets/aw-watcher-t3-activity_[^/?#]+(/(events|heartbeat))?(\?.*)?)$")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt, *_args):
            return

        def _cors(self):
            origin = self.headers.get("Origin") or "*"
            if origin in ("null", "*") or re.match(r"^(https?://(127\.0\.0\.1|localhost)(:\d+)?|file://|app://)", origin):
                self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def _proxy(self, method: str):
            if not allowed.match(self.path):
                self.send_response(403)
                self._cors()
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(min(length, 262144)) if length > 0 else None
            headers = {"Content-Type": self.headers.get("Content-Type") or "application/json"} if body is not None else {}
            req = urllib.request.Request(f"{upstream}{self.path}", data=body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    raw = resp.read()
                    self.send_response(resp.status)
                    self._cors()
                    self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
                    self.end_headers()
                    if raw:
                        self.wfile.write(raw)
            except urllib.error.HTTPError as exc:
                raw = exc.read()
                self.send_response(exc.code)
                self._cors()
                self.end_headers()
                if raw:
                    self.wfile.write(raw)
            except Exception:
                self.send_response(502)
                self._cors()
                self.end_headers()

        def do_GET(self):
            self._proxy("GET")

        def do_POST(self):
            self._proxy("POST")

    try:
        srv = ThreadingHTTPServer(("127.0.0.1", proxy_port), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Laptop telemetry enricher + XiaServer incremental sync")
    ap.add_argument("--aw-host", default="127.0.0.1")
    ap.add_argument("--aw-port", type=int, default=5600)
    ap.add_argument("--proxy-port", type=int, default=5601)
    ap.add_argument("--server-url", default="https://xiaserver.prairiedog-galaxy.ts.net:8458")
    ap.add_argument("--state-file", default=str(Path.home() / ".local/state/dan-telemetry/sync_state.json"))
    ap.add_argument("--t3-db", default=str(Path.home() / ".t3/userdata/statev2.sqlite"))
    ap.add_argument("--enrich-interval", type=float, default=5.0)
    ap.add_argument("--sync-interval", type=float, default=60.0)
    ap.add_argument("--pactl", default="pactl")
    ap.add_argument("--pgrep", default="pgrep")
    ap.add_argument("--hyprctl", default="hyprctl")
    ap.add_argument("--dbus-monitor", default="dbus-monitor")
    ap.add_argument("--once", action="store_true", help="Run a single sync pass and exit")
    args = ap.parse_args()

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    device = socket.gethostname()
    aw = LocalAW(args.aw_host, args.aw_port, device)
    t3_db = Path(args.t3_db)
    state_path = Path(args.state_file)

    if args.once:
        return 0 if sync_once(aw, t3_db, args.server_url, state_path, device) else 1

    proxy_srv = start_t3_cors_proxy(args.aw_host, args.aw_port, args.proxy_port)
    sleep_watcher = SleepWatcher(args.dbus_monitor)
    sleep_watcher.start()

    session_bucket = f"aw-watcher-session_{device}"
    media_bucket = f"aw-watcher-media_{device}"
    term_bucket = f"aw-watcher-terminal_{device}"

    last_wall = time.time()
    last_sync = 0.0

    try:
        while RUNNING:
            now_wall = time.time()
            gap = now_wall - last_wall
            if gap > max(30.0, args.enrich_interval * 5):
                aw.post_event(
                    session_bucket,
                    "session.status",
                    datetime.fromtimestamp(last_wall, tz=timezone.utc),
                    gap,
                    {"status": "sleeping", "source": "clock-jump"},
                )
            last_wall = now_wall

            if sleep_watcher.is_sleeping():
                sess = "sleeping"
            elif is_locked(args.pgrep):
                sess = "locked"
            else:
                sess = "active"
            aw.heartbeat(session_bucket, "session.status", {"status": sess}, pulsetime=args.enrich_interval * 4)

            if sess != "sleeping":
                term = read_terminal_state(args.hyprctl)
                if term is not None:
                    aw.heartbeat(term_bucket, "terminal.context", term, pulsetime=args.enrich_interval * 3)
                media = read_call_state(args.pactl)
                aw.heartbeat(media_bucket, "media.status", media, pulsetime=args.enrich_interval * 4)

            if now_wall - last_sync >= args.sync_interval:
                sync_once(aw, t3_db, args.server_url, state_path, device)
                last_sync = time.time()

            steps = max(1, int(args.enrich_interval * 2))
            for _ in range(steps):
                if not RUNNING:
                    break
                time.sleep(0.5)
    finally:
        sleep_watcher.stop()
        if proxy_srv is not None:
            try:
                proxy_srv.shutdown()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
