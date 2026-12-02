#!/usr/bin/env python3
"""Assuan pinentry frontend for rbw / Bitwarden overlay.

Supports three modes seamlessly:
1. Inline socket handoff (`PINENTRY_USER_DATA=rofi-vault:<sock>` or
   `graphide-vault:<sock>`): reads a single-attempt secret from a local
   AF_UNIX socket owned by the same UID (verified via SO_PEERCRED).
2. Wayland graphical prompt: when WAYLAND_DISPLAY is set and `rofi` is
   available, shows a masked Rofi password prompt themed with Caelestia's
   live palette (~/.local/state/caelestia/scheme.json).
3. Headless/TTY fallback: execs the configured fallback pinentry
   (typically `pinentry-curses`).
"""

import html
import json
import os
import resource
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

INLINE_PREFIXES = ("rofi-vault:", "graphide-vault:")
MAX_PASSWORD_BYTES = 4096


def same_user(conn: socket.socket) -> bool:
    _, uid, _ = struct.unpack(
        "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    )
    return uid == os.getuid()


def assuan_escape(raw: bytes) -> bytes:
    return (
        raw.replace(b"%", b"%25")
        .replace(b"\n", b"%0A")
        .replace(b"\r", b"%0D")
    )


def assuan_unescape(text: str) -> str:
    return unquote(text)


def load_palette() -> dict[str, str]:
    defaults = {
        "bg": "#131b1a",
        "bg_alt": "#192120",
        "bg_input": "#1d2827",
        "fg": "#dce8e6",
        "muted": "#a2adac",
        "accent": "#9bd0cc",
        "on_accent": "#0d4845",
        "border": "#3f4a49",
        "error": "#fa746f",
    }
    scheme_path = (
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
        / "caelestia/scheme.json"
    )
    try:
        data = json.loads(scheme_path.read_text(encoding="utf-8"))
        c = data.get("colours", {})

        def pick(key: str, fallback: str) -> str:
            val = c.get(key)
            if isinstance(val, str) and len(val) in (6, 8):
                return f"#{val}"
            return fallback

        return {
            "bg": pick("surfaceContainer", defaults["bg"]),
            "bg_alt": pick("surfaceContainerHigh", defaults["bg_alt"]),
            "bg_input": pick("surfaceContainerHighest", defaults["bg_input"]),
            "fg": pick("onSurface", defaults["fg"]),
            "muted": pick("onSurfaceVariant", defaults["muted"]),
            "accent": pick("primary", defaults["accent"]),
            "on_accent": pick("onPrimary", defaults["on_accent"]),
            "border": pick("outlineVariant", defaults["border"]),
            "error": pick("error", defaults["error"]),
        }
    except (OSError, ValueError, TypeError):
        return defaults


def build_pinentry_rasi(palette: dict[str, str], show_list: bool = False) -> str:
    children = '["inputbar", "message", "listview"]' if show_list else '["inputbar", "message"]'
    return f"""
* {{
    bg: {palette["bg"]};
    bg-alt: {palette["bg_alt"]};
    bg-input: {palette["bg_input"]};
    fg: {palette["fg"]};
    muted: {palette["muted"]};
    accent: {palette["accent"]};
    on-accent: {palette["on_accent"]};
    border-col: {palette["border"]};
    err: {palette["error"]};
    font: "JetBrainsMono Nerd Font Mono 12";
    background-color: transparent;
    text-color: @fg;
}}
window {{
    location: center;
    anchor: center;
    width: 520px;
    border: 2px;
    border-color: @accent;
    border-radius: 16px;
    background-color: @bg;
    padding: 18px;
}}
mainbox {{
    spacing: 12px;
    children: {children};
    background-color: transparent;
}}
inputbar {{
    spacing: 10px;
    padding: 10px 14px;
    border-radius: 12px;
    background-color: @bg-input;
    children: ["prompt", "entry"];
}}
prompt {{
    background-color: @accent;
    text-color: @on-accent;
    padding: 4px 10px;
    border-radius: 8px;
    vertical-align: 0.5;
}}
entry {{
    placeholder: "Enter passphrase…";
    placeholder-color: @muted;
    text-color: @fg;
    vertical-align: 0.5;
}}
message {{
    padding: 10px 12px;
    border-radius: 10px;
    background-color: @bg-alt;
}}
textbox {{
    text-color: @fg;
    background-color: transparent;
}}
listview {{
    lines: 2;
    columns: 1;
    spacing: 6px;
    fixed-height: false;
    scrollbar: false;
}}
element {{
    padding: 8px 12px;
    border-radius: 10px;
    background-color: transparent;
    text-color: @fg;
}}
element selected {{
    background-color: @accent;
    text-color: @on-accent;
}}
element-text {{
    background-color: transparent;
    text-color: inherit;
}}
""".strip()


def read_inline_secret(address: str) -> bytes:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(address)
        if not same_user(client):
            raise ValueError("socket owner mismatch")
        secret = bytearray()
        while len(secret) <= MAX_PASSWORD_BYTES:
            chunk = client.recv(1024)
            if not chunk:
                break
            secret.extend(chunk)
    if not secret or len(secret) > MAX_PASSWORD_BYTES:
        raise ValueError("empty or oversized secret")
    return bytes(secret)


def rofi_prompt_pin(prompt: str, desc: str, error_msg: str) -> bytes | None:
    palette = load_palette()
    rasi = build_pinentry_rasi(palette, show_list=False)
    lines = []
    if desc:
        lines.append(html.escape(desc.strip()))
    if error_msg:
        lines.append(
            f'<span color="{palette["error"]}"><b>{html.escape(error_msg.strip())}</b></span>'
        )
    mesg = "\n".join(lines) or "Enter your Bitwarden master password."
    clean_prompt = prompt.rstrip(": ").strip() or "󰌾 Vault"

    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    with tempfile.NamedTemporaryFile(
        mode="w",
        prefix="pinentry-vault-",
        suffix=".rasi",
        dir=runtime,
        delete=True,
        encoding="utf-8",
    ) as theme_file:
        os.chmod(theme_file.name, 0o600)
        theme_file.write(rasi)
        theme_file.flush()

        cmd = [
            "rofi",
            "-dmenu",
            "-password",
            "-no-fixed-num-lines",
            "-p",
            clean_prompt,
            "-mesg",
            mesg,
            "-theme",
            theme_file.name,
        ]
        res = subprocess.run(
            cmd,
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    if res.returncode != 0:
        return None
    return res.stdout.rstrip(b"\r\n")


def rofi_confirm(prompt: str, desc: str) -> bool:
    palette = load_palette()
    rasi = build_pinentry_rasi(palette, show_list=True)
    mesg = html.escape(desc.strip()) if desc else "Confirm action?"
    clean_prompt = prompt.rstrip(": ").strip() or "Confirm"
    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    with tempfile.NamedTemporaryFile(
        mode="w",
        prefix="pinentry-vault-",
        suffix=".rasi",
        dir=runtime,
        delete=True,
        encoding="utf-8",
    ) as theme_file:
        os.chmod(theme_file.name, 0o600)
        theme_file.write(rasi)
        theme_file.flush()
        res = subprocess.run(
            [
                "rofi",
                "-dmenu",
                "-i",
                "-p",
                clean_prompt,
                "-mesg",
                mesg,
                "-theme",
                theme_file.name,
            ],
            input=b"Confirm\nCancel\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    return res.returncode == 0 and res.stdout.strip() == b"Confirm"


def run_inline_assuan(address: str) -> int:
    print("OK Pleased to meet you", flush=True)
    failed = False
    for raw_line in sys.stdin:
        cmd = raw_line.partition(" ")[0].strip().upper()
        if cmd == "SETERROR":
            failed = True
            print("OK", flush=True)
        elif cmd == "GETPIN":
            if failed:
                print("ERR 83886179 Operation cancelled", flush=True)
                return 0
            try:
                secret = read_inline_secret(address)
                encoded = assuan_escape(secret)
                sys.stdout.buffer.write(b"D " + encoded + b"\nOK\n")
                sys.stdout.buffer.flush()
                return 0
            except (OSError, ValueError):
                print("ERR 83886179 Operation cancelled", flush=True)
                return 0
        elif cmd == "BYE":
            print("OK closing connection", flush=True)
            return 0
        else:
            print("OK", flush=True)
    return 0


def run_rofi_assuan() -> int:
    print("OK Pleased to meet you", flush=True)
    desc = ""
    prompt = "󰌾 Vault"
    error_msg = ""

    for raw_line in sys.stdin:
        line = raw_line.rstrip("\r\n")
        cmd, _, arg = line.partition(" ")
        cmd_u = cmd.upper()

        if cmd_u == "SETDESC":
            desc = assuan_unescape(arg)
            print("OK", flush=True)
        elif cmd_u == "SETPROMPT":
            prompt = assuan_unescape(arg)
            print("OK", flush=True)
        elif cmd_u == "SETERROR":
            error_msg = assuan_unescape(arg)
            print("OK", flush=True)
        elif cmd_u == "RESET":
            desc = ""
            prompt = "󰌾 Vault"
            error_msg = ""
            print("OK", flush=True)
        elif cmd_u == "GETINFO":
            if arg.strip() == "pid":
                print(f"D {os.getpid()}\nOK", flush=True)
            elif arg.strip() == "flavor":
                print("D rofi\nOK", flush=True)
            else:
                print("OK", flush=True)
        elif cmd_u == "GETPIN":
            secret = rofi_prompt_pin(prompt, desc, error_msg)
            error_msg = ""
            if secret is None:
                print("ERR 83886179 Operation cancelled", flush=True)
            else:
                encoded = assuan_escape(secret)
                sys.stdout.buffer.write(b"D " + encoded + b"\nOK\n")
                sys.stdout.buffer.flush()
        elif cmd_u == "CONFIRM":
            if rofi_confirm(prompt, desc):
                print("OK", flush=True)
            else:
                print("ERR 83886179 Operation cancelled", flush=True)
        elif cmd_u == "BYE":
            print("OK closing connection", flush=True)
            return 0
        else:
            print("OK", flush=True)
    return 0


def main(argv: list[str]) -> int:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    fallback = os.environ.get("PINENTRY_FALLBACK") or shutil.which("pinentry-curses") or ""

    user_data = os.environ.get("PINENTRY_USER_DATA", "")
    for prefix in INLINE_PREFIXES:
        if user_data.startswith(prefix):
            return run_inline_assuan(user_data[len(prefix) :])

    if (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")) and shutil.which("rofi"):
        return run_rofi_assuan()

    if fallback and os.path.exists(fallback):
        os.execv(fallback, [fallback, *argv[1:]])

    print("ERR 83886179 No pinentry available", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
