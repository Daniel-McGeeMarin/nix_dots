#!/usr/bin/env python3
"""System-wide Bitwarden overlay for Hyprland/Wayland powered by rbw + Rofi.

Provides:
- Inline vault unlock (no external GTK popup; passes secret over private 0600
  AF_UNIX socket verified with SO_PEERCRED).
- Guided first-time setup if rbw is not yet registered/logged in.
- Fuzzy search across logins, cards, and notes with frecency sorting (storing
  only opaque UUIDs on disk).
- Direct auto-typing (username, password, username<Tab>password, TOTP) into
  Wayland (wtype via stdin) and XWayland (clipboard paste fallback) windows.
- Clipboard copy with automatic hash-verified clearing.
- Full vault management without Firefox: add login, generate password, edit
  entry (inline or floating $EDITOR), delete entry, sync, and lock.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import resource
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

INLINE_PREFIX = "rofi-vault:"
MAX_PASSWORD_BYTES = 4096
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
TERMINAL_CLASSES = {
    "kitty",
    "foot",
    "footclient",
    "Alacritty",
    "org.wezfurlong.wezterm",
    "com.mitchellh.ghostty",
}
PASSWORD_CLEAR_SECS = 45
TOTP_CLEAR_SECS = 25
FRECENCY_HALF_LIFE_SECS = 14 * 24 * 3600

# Custom keybindings exposed in the main vault list (rofi exit codes 10..21).
MAIN_KEYBINDS: list[tuple[str, str]] = [
    ("Alt+1", "autotype"),
    ("Alt+2", "type_password"),
    ("Alt+3", "type_username"),
    ("Alt+4", "type_totp"),
    ("Alt+c", "copy_password"),
    ("Alt+u", "copy_username"),
    ("Alt+t", "copy_totp"),
    ("Alt+n", "add_entry"),
    ("Alt+g", "generate"),
    ("Alt+e", "edit_entry"),
    ("Alt+s", "sync"),
    ("Alt+l", "lock"),
]


@dataclass
class VaultRow:
    entry_id: str
    name: str
    username: str
    folder: str


@dataclass
class VaultAction:
    label: str
    detail: str
    kind: str
    value: str = ""
    is_secret: bool = False
    clear_secs: int = PASSWORD_CLEAR_SECS


@dataclass
class Palette:
    bg: str = "#131b1a"
    bg_alt: str = "#192120"
    bg_input: str = "#1d2827"
    fg: str = "#dce8e6"
    muted: str = "#a2adac"
    accent: str = "#9bd0cc"
    on_accent: str = "#0d4845"
    border: str = "#3f4a49"
    error: str = "#fa746f"
    success: str = "#b5ccba"


def load_palette() -> Palette:
    default = Palette()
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

        return Palette(
            bg=pick("surfaceContainer", default.bg),
            bg_alt=pick("surfaceContainerHigh", default.bg_alt),
            bg_input=pick("surfaceContainerHighest", default.bg_input),
            fg=pick("onSurface", default.fg),
            muted=pick("onSurfaceVariant", default.muted),
            accent=pick("primary", default.accent),
            on_accent=pick("onPrimary", default.on_accent),
            border=pick("outlineVariant", default.border),
            error=pick("error", default.error),
            success=pick("success", default.success),
        )
    except (OSError, ValueError, TypeError):
        return default


def build_rofi_theme(
    palette: Palette,
    *,
    width_px: int = 720,
    lines: int = 10,
    placeholder: str = "Search Bitwarden…",
) -> str:
    show_list = lines > 0
    children = (
        '["inputbar", "message", "listview"]'
        if show_list
        else '["inputbar", "message"]'
    )
    escaped_ph = placeholder.replace("\\", "\\\\").replace('"', '\\"')
    return f"""
* {{
    bg: {palette.bg};
    bg-alt: {palette.bg_alt};
    bg-input: {palette.bg_input};
    fg: {palette.fg};
    muted: {palette.muted};
    accent: {palette.accent};
    on-accent: {palette.on_accent};
    border-col: {palette.border};
    err: {palette.error};
    ok: {palette.success};
    font: "JetBrainsMono Nerd Font Mono 11";
    background-color: transparent;
    text-color: @fg;
}}
window {{
    location: center;
    anchor: center;
    width: {width_px}px;
    border: 2px;
    border-color: @border-col;
    border-radius: 18px;
    background-color: @bg;
    padding: 16px;
}}
mainbox {{
    spacing: 10px;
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
    placeholder: "{escaped_ph}";
    placeholder-color: @muted;
    text-color: @fg;
    vertical-align: 0.5;
}}
message {{
    padding: 8px 12px;
    border-radius: 10px;
    background-color: @bg-alt;
    border: 0px;
}}
textbox {{
    text-color: @muted;
    background-color: transparent;
    vertical-align: 0.5;
}}
listview {{
    lines: {max(lines, 1)};
    columns: 1;
    spacing: 4px;
    dynamic: true;
    fixed-height: false;
    scrollbar: true;
    border: 0px;
    background-color: transparent;
}}
scrollbar {{
    width: 4px;
    border: 0px;
    handle-color: @border-col;
    handle-width: 4px;
    padding: 0px 0px 0px 6px;
}}
element {{
    padding: 9px 12px;
    border-radius: 10px;
    background-color: transparent;
    text-color: @fg;
}}
element normal.normal,
element alternate.normal {{
    background-color: transparent;
    text-color: @fg;
}}
element selected.normal {{
    background-color: @accent;
    text-color: @on-accent;
}}
element-text {{
    background-color: transparent;
    text-color: inherit;
    vertical-align: 0.5;
}}
""".strip()


def notify(title: str, body: str, urgency: str = "low") -> None:
    if not shutil.which("notify-send"):
        return
    subprocess.run(
        ["notify-send", "-a", "Bitwarden", "-u", urgency, "-t", "3000", title, body],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def runtime_dir() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    return base


def state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rofi-vault"
    base.mkdir(parents=True, exist_ok=True)
    return base


def toggle_existing_instance() -> bool:
    """If another rofi-vault instance is open, kill it cleanly and return True."""
    pid_file = runtime_dir() / "rofi-vault.pid"
    if not pid_file.exists():
        return False
    try:
        old_pid = int(pid_file.read_text(encoding="utf-8").strip())
        if old_pid == os.getpid():
            return False
        cmdline = Path(f"/proc/{old_pid}/cmdline").read_bytes()
        if b"vault_overlay" in cmdline or b"rofi-vault" in cmdline:
            os.kill(old_pid, signal.SIGTERM)
            return True
    except (OSError, ValueError):
        pass
    return False


def write_pid_file() -> Path:
    pid_file = runtime_dir() / "rofi-vault.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    return pid_file


def run_rofi(
    rows: list[str],
    *,
    palette: Palette,
    prompt: str = "󰌋 Vault",
    placeholder: str = "Search Bitwarden…",
    mesg: str = "",
    password: bool = False,
    markup_rows: bool = True,
    format_index: bool = False,
    keybinds: list[tuple[str, str]] | None = None,
    width_px: int = 720,
    lines: int = 10,
) -> tuple[int, str]:
    rasi = build_rofi_theme(
        palette,
        width_px=width_px,
        lines=0 if password and not rows else lines,
        placeholder=placeholder,
    )
    with tempfile.NamedTemporaryFile(
        mode="w",
        prefix="rofi-vault-",
        suffix=".rasi",
        dir=str(runtime_dir()),
        delete=True,
        encoding="utf-8",
    ) as theme_file:
        os.chmod(theme_file.name, 0o600)
        theme_file.write(rasi)
        theme_file.flush()

        cmd = ["rofi", "-dmenu", "-i", "-p", prompt, "-theme", theme_file.name]
        if password:
            cmd.extend(["-password", "-no-fixed-num-lines"])
        if markup_rows:
            cmd.append("-markup-rows")
        if format_index:
            cmd.extend(["-format", "i"])
        if mesg:
            cmd.extend(["-mesg", mesg])
        if keybinds:
            for idx, (shortcut, _) in enumerate(keybinds, start=1):
                cmd.extend([f"-kb-custom-{idx}", shortcut])

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )

        def forward_term(signum: int, _frame: Any) -> None:
            try:
                proc.terminate()
            except OSError:
                pass
            sys.exit(0)

        prev_handler = signal.signal(signal.SIGTERM, forward_term)
        try:
            stdout, _ = proc.communicate("\n".join(rows))
        finally:
            signal.signal(signal.SIGTERM, prev_handler)

    return proc.returncode, stdout.rstrip("\r\n")


def load_frecency() -> dict[str, dict[str, float]]:
    path = state_dir() / "recent.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_frecency_hit(entry_id: str) -> None:
    if not UUID_RE.fullmatch(entry_id):
        return
    now = time.time()
    data = load_frecency()
    prev = data.get(entry_id, {})
    prev_weight = float(prev.get("weight", 0.0))
    prev_last = float(prev.get("last", now))
    decayed = prev_weight * math.pow(0.5, max(0.0, now - prev_last) / FRECENCY_HALF_LIFE_SECS)
    data[entry_id] = {"weight": decayed + 1.0, "last": now}
    # Keep recent map compact.
    if len(data) > 500:
        ranked = sorted(data.items(), key=lambda kv: kv[1].get("last", 0), reverse=True)
        data = dict(ranked[:400])
    path = state_dir() / "recent.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def sort_rows_by_frecency(rows: list[VaultRow], frecency: dict[str, dict[str, float]]) -> list[VaultRow]:
    now = time.time()

    def score(row: VaultRow) -> tuple[float, str, str]:
        rec = frecency.get(row.entry_id)
        if not rec:
            return (0.0, row.name.lower(), row.username.lower())
        weight = float(rec.get("weight", 0.0))
        last = float(rec.get("last", now))
        decayed = weight * math.pow(0.5, max(0.0, now - last) / FRECENCY_HALF_LIFE_SECS)
        return (-decayed, row.name.lower(), row.username.lower())

    return sorted(rows, key=score)


def rbw_run(*args: str, capture: bool = True, env: dict[str, str] | None = None, timeout: int = 45) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["rbw", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
        text=True,
        env=env,
        timeout=timeout,
    )


def is_rbw_registered() -> bool:
    """Check whether rbw has a config AND has been registered/logged in."""
    cfg_check = rbw_run("config", "show")
    if cfg_check.returncode != 0:
        return False
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "rbw"
    cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rbw"
    has_data = data_home.is_dir() and any(data_home.iterdir())
    has_cache = cache_home.is_dir() and any(cache_home.iterdir())
    return has_data or has_cache


def same_user(conn: socket.socket) -> bool:
    _, uid, _ = struct.unpack(
        "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    )
    return uid == os.getuid()


def inline_unlock(password: str) -> tuple[bool, str]:
    """Unlock rbw using a private AF_UNIX socket read once by pinentry-vault."""
    if not password or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return False, "Empty or invalid password."
    rdir = runtime_dir()
    info = os.stat(rdir)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        return False, "Runtime directory permissions are unsafe."

    with tempfile.TemporaryDirectory(prefix="rofi-vault-unlock-", dir=str(rdir)) as tmp:
        addr = f"{tmp}/pinentry"
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(addr)
            os.chmod(addr, 0o600)
            server.listen(1)
            server.settimeout(0.1)

            env = dict(os.environ, PINENTRY_USER_DATA=INLINE_PREFIX + addr)
            child = subprocess.Popen(
                ["rbw", "unlock"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            deadline = time.monotonic() + 35
            sent = False
            try:
                while child.poll() is None and time.monotonic() < deadline:
                    try:
                        conn, _ = server.accept()
                    except TimeoutError:
                        continue
                    with conn:
                        conn.settimeout(2)
                        if same_user(conn) and not sent:
                            conn.sendall(password.encode("utf-8"))
                            sent = True
                            password = ""
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                    return False, "Unlock timed out."
                stderr = (child.stderr.read() if child.stderr else "").strip()
                return child.returncode == 0, stderr
            finally:
                password = ""


def parse_rbw_list(stdout: str) -> list[VaultRow]:
    rows: list[VaultRow] = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2 or not UUID_RE.fullmatch(parts[0]):
            continue
        entry_id = parts[0]
        name = parts[1]
        username = parts[2] if len(parts) > 2 else ""
        folder = parts[3] if len(parts) > 3 else ""
        rows.append(VaultRow(entry_id=entry_id, name=name, username=username, folder=folder))
    return rows


def fetch_entry_raw(entry_id: str) -> dict[str, Any] | None:
    if not UUID_RE.fullmatch(entry_id):
        return None
    res = rbw_run("get", "--raw", entry_id)
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        return json.loads(res.stdout)
    except ValueError:
        return None


def fetch_totp(entry_id: str) -> str | None:
    if not UUID_RE.fullmatch(entry_id):
        return None
    res = rbw_run("code", entry_id)
    if res.returncode != 0:
        return None
    code = res.stdout.strip()
    return code or None


def build_entry_actions(raw: dict[str, Any], entry_id: str) -> list[VaultAction]:
    """Build ordered list of actions for a login, card, or secure note entry."""
    actions: list[VaultAction] = []
    data = raw.get("data") or {}
    notes = raw.get("notes") or ""
    fields = raw.get("fields") or []

    # Login entry
    if "password" in data or "username" in data:
        username = data.get("username") or ""
        password = data.get("password") or ""
        has_totp = bool(data.get("totp"))
        uris = [u.get("uri", "") for u in (data.get("uris") or []) if isinstance(u, dict) and u.get("uri")]

        if password:
            actions.append(VaultAction("󰌌  Type password", "Type directly into active window", "type_password", password, is_secret=True))
        if username and password:
            actions.append(VaultAction("󰌌  Auto-type  username ⇥ password", f"{username} ⇥ ••••••••", "autotype", "", is_secret=True))
        if username:
            actions.append(VaultAction("󰌌  Type username", username, "type_text", username))
        if has_totp:
            actions.append(VaultAction("󰔟  Type TOTP (2FA code)", "Generate & type live 6-digit code", "type_totp", entry_id, is_secret=True))

        if password:
            actions.append(VaultAction("󰆏  Copy password", f"Clipboard (auto-clears in {PASSWORD_CLEAR_SECS}s)", "copy_secret", password, is_secret=True, clear_secs=PASSWORD_CLEAR_SECS))
        if username:
            actions.append(VaultAction("󰆏  Copy username", username, "copy_plain", username))
        if has_totp:
            actions.append(VaultAction("󰔟  Copy TOTP (2FA code)", f"Clipboard (auto-clears in {TOTP_CLEAR_SECS}s)", "copy_totp", entry_id, is_secret=True, clear_secs=TOTP_CLEAR_SECS))

        for uri in uris:
            actions.append(VaultAction("󰖟  Open URL", uri, "open_url", uri))
            actions.append(VaultAction("󰆏  Copy URL", uri, "copy_plain", uri))

    # Payment Card entry
    elif "number" in data:
        card_fields = [
            ("Card number", data.get("number") or "", True),
            ("Cardholder", data.get("cardholder_name") or "", False),
            ("Expiry", f"{data.get('exp_month') or ''}/{data.get('exp_year') or ''}".strip("/"), False),
            ("Security code (CVV)", data.get("code") or "", True),
        ]
        for label, val, secret in card_fields:
            if not val:
                continue
            preview = "••••" if secret else val
            actions.append(VaultAction(f"󰌌  Type {label}", preview, "type_text", val, is_secret=secret))
            actions.append(
                VaultAction(
                    f"󰆏  Copy {label}",
                    f"Clipboard (clears in {PASSWORD_CLEAR_SECS}s)" if secret else val,
                    "copy_secret" if secret else "copy_plain",
                    val,
                    is_secret=secret,
                )
            )

    # Custom fields (applies to logins, cards, notes, identities)
    for item in fields:
        if not isinstance(item, dict):
            continue
        fname = item.get("name") or "Field"
        fval = item.get("value") or ""
        if not fval:
            continue
        is_hidden = item.get("type") == "hidden" or item.get("type") == 1
        preview = "••••••" if is_hidden else fval[:48]
        actions.append(VaultAction(f"󰆏  Copy field: {fname}", preview, "copy_secret" if is_hidden else "copy_plain", fval, is_secret=is_hidden))
        actions.append(VaultAction(f"󰌌  Type field: {fname}", preview, "type_text", fval, is_secret=is_hidden))

    if notes:
        first_line = notes.splitlines()[0][:56]
        actions.append(VaultAction("󰆏  Copy notes", first_line, "copy_secret", notes, is_secret=True))

    actions.append(VaultAction("󰏫  Edit entry", "Update password or open in $EDITOR", "edit", entry_id))
    actions.append(VaultAction("󰆴  Delete entry", "Remove permanently from Bitwarden", "delete", entry_id))
    return actions


def copy_to_clipboard(text: str, *, clear_after: int = 0) -> None:
    subprocess.run(["wl-copy", "--"], input=text.encode("utf-8"), check=True)
    if clear_after > 0:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        subprocess.Popen(
            [sys.executable, __file__, "--clear-clipboard", digest, str(clear_after)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def clear_clipboard_if_matching(expected_sha256: str, delay_secs: int) -> None:
    time.sleep(max(1, delay_secs))
    res = subprocess.run(
        ["wl-paste", "--no-newline"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if res.returncode != 0:
        return
    if hashlib.sha256(res.stdout).hexdigest() == expected_sha256:
        subprocess.run(
            ["wl-copy", "--clear"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def active_window_info() -> dict[str, Any]:
    if not shutil.which("hyprctl"):
        return {}
    res = subprocess.run(
        ["hyprctl", "activewindow", "-j"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    if res.returncode != 0:
        return {}
    try:
        return json.loads(res.stdout)
    except ValueError:
        return {}


def paste_via_hyprland(text: str, win_class: str) -> None:
    subprocess.run(["wl-copy", "--"], input=text.encode("utf-8"), check=True)
    time.sleep(0.05)
    shortcut = "CTRL SHIFT,V," if win_class in TERMINAL_CLASSES else "CTRL,V,"
    subprocess.run(
        ["hyprctl", "dispatch", "sendshortcut", shortcut],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.2)
    subprocess.run(
        ["wl-copy", "--clear"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def type_text_into_window(text: str, *, settle_secs: float = 0.14) -> None:
    """Type text into the focused Wayland/XWayland window reliably."""
    if settle_secs > 0:
        time.sleep(settle_secs)
    win = active_window_info()
    is_xwayland = bool(win.get("xwayland"))
    win_class = str(win.get("class") or "")

    # wtype reads from stdin with `-` so secrets never appear in argv/ps.
    if not is_xwayland and shutil.which("wtype") and text.isascii():
        res = subprocess.run(
            ["wtype", "-d", "8", "-"],
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if res.returncode == 0:
            return

    paste_via_hyprland(text, win_class)


def press_tab(*, settle_secs: float = 0.05) -> None:
    """Send a real Tab keypress to the focused Wayland/XWayland window.

    Prefer Hyprland's native `sendshortcut` dispatcher over `wtype -k Tab`:
    - `hyprctl dispatch sendshortcut ",Tab,"` clears modifiers and dispatches
      the real seat KEY_TAB (evdev 15 / XKB 23) press+release directly to both
      native Wayland and XWayland windows without replacing the seat keymap.
    - `wtype -k Tab` uploads a transient 1-key virtual keyboard mapping evdev
      keycode 1 (KEY_ESC) to Tab and destroys it ~4ms later, which XWayland
      ignores (while still exiting 0) and Wayland browsers/Electron frequently
      drop right after typing.
    """
    if settle_secs > 0:
        time.sleep(settle_secs)
    if shutil.which("hyprctl"):
        res = subprocess.run(
            ["hyprctl", "dispatch", "sendshortcut", ",Tab,"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        if res.returncode == 0 and res.stdout.strip() == "ok":
            return
    win = active_window_info()
    if not bool(win.get("xwayland")) and shutil.which("wtype"):
        subprocess.run(
            ["wtype", "-s", "20", "-k", "Tab"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def autotype_credentials(username: str, password: str, *, settle_secs: float = 0.14) -> None:
    """Type username, Tab, then password into the focused window."""
    if username:
        type_text_into_window(username, settle_secs=settle_secs)
    if username and password:
        press_tab()
        type_text_into_window(password, settle_secs=0.08)
    elif password:
        type_text_into_window(password, settle_secs=settle_secs)


def maybe_copy_totp_after_password(raw: dict[str, Any], entry_id: str) -> None:
    data = raw.get("data") or {}
    if not data.get("totp"):
        return
    code = fetch_totp(entry_id)
    if code:
        copy_to_clipboard(code, clear_after=TOTP_CLEAR_SECS)
        notify("Bitwarden 2FA", f"TOTP copied to clipboard (clears in {TOTP_CLEAR_SECS}s)")


def launch_setup_terminal() -> None:
    setup_bin = shutil.which("bitwarden-setup")
    if not setup_bin:
        notify("Bitwarden", "bitwarden-setup not found on PATH", urgency="critical")
        return
    subprocess.Popen(
        [
            "kitty",
            "--class",
            "bitwarden-setup",
            "--title",
            "Bitwarden Setup",
            "-e",
            setup_bin,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def launch_edit_terminal(entry_id: str) -> None:
    subprocess.Popen(
        [
            "kitty",
            "--class",
            "bitwarden-edit",
            "--title",
            "Edit Bitwarden Entry",
            "-e",
            "rbw",
            "edit",
            entry_id,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def run_rbw_with_editor_content(rbw_args: list[str], content: str) -> tuple[bool, str]:
    """Run `rbw add` or `rbw edit` non-interactively via a RAM-only tmpfs editor."""
    with tempfile.TemporaryDirectory(prefix="rofi-vault-ed-", dir=str(runtime_dir())) as tmp:
        payload_path = Path(tmp) / "payload"
        editor_path = Path(tmp) / "editor.sh"
        payload_path.write_text(content, encoding="utf-8")
        os.chmod(payload_path, 0o600)
        editor_path.write_text(
            f'#!/bin/sh\ncp "{payload_path}" "$1"\n',
            encoding="utf-8",
        )
        os.chmod(editor_path, 0o700)
        env = dict(os.environ, EDITOR=str(editor_path), VISUAL=str(editor_path))
        res = rbw_run(*rbw_args, env=env, timeout=60)
        return res.returncode == 0, res.stderr.strip()


def generate_password_value(style: str) -> str | None:
    style_args = {
        "strong24": ["generate", "24"],
        "strong32": ["generate", "32"],
        "alnum20": ["generate", "--no-symbols", "20"],
        "dice4": ["generate", "--diceware", "4"],
        "dice5": ["generate", "--diceware", "5"],
        "dice6": ["generate", "--diceware", "6"],
    }
    args = style_args.get(style, ["generate", "24"])
    res = rbw_run(*args)
    if res.returncode != 0:
        return None
    return res.stdout.strip() or None


def prompt_generate_flow(palette: Palette, *, allow_save: bool = True) -> None:
    choices = [
        ("strong24", "󰢁  Strong password (24 chars)", "Letters, numbers & symbols"),
        ("strong32", "󰢁  Extra-strong password (32 chars)", "Letters, numbers & symbols"),
        ("alnum20", "󰢁  Alphanumeric (20 chars)", "No special symbols"),
        ("dice4", "󰢁  Diceware passphrase (4 words)", "Memorable EFF word list"),
        ("dice6", "󰢁  Diceware passphrase (6 words)", "High-entropy EFF word list"),
    ]
    rows = [
        f'<b>{html.escape(label)}</b>  <span color="{palette.muted}">{html.escape(desc)}</span>'
        for _, label, desc in choices
    ]
    rc, out = run_rofi(
        rows,
        palette=palette,
        prompt="󰢁 Generate",
        placeholder="Choose password style…",
        format_index=True,
        width_px=560,
        lines=len(choices),
    )
    if rc != 0 or not out.isdigit():
        return
    style = choices[int(out)][0]
    pw = generate_password_value(style)
    if not pw:
        notify("Bitwarden", "Could not generate password", urgency="critical")
        return

    post_choices = [
        ("copy", f"󰆏  Copy to clipboard (clears in {PASSWORD_CLEAR_SECS}s)"),
        ("type", "󰌌  Type directly into active window"),
    ]
    if allow_save:
        post_choices.append(("save", "＋  Save as new Bitwarden login"))

    rc2, out2 = run_rofi(
        [f"<b>{html.escape(label)}</b>" for _, label in post_choices],
        palette=palette,
        prompt="󰢁 Generated",
        mesg=f'Generated <b>{len(pw)}</b>-character password (hidden). Choose what to do:',
        format_index=True,
        width_px=540,
        lines=len(post_choices),
    )
    if rc2 != 0 or not out2.isdigit():
        return
    action = post_choices[int(out2)][0]
    if action == "copy":
        copy_to_clipboard(pw, clear_after=PASSWORD_CLEAR_SECS)
        notify("Bitwarden", f"Generated password copied (clears in {PASSWORD_CLEAR_SECS}s)")
    elif action == "type":
        type_text_into_window(pw)
    elif action == "save":
        prompt_add_entry_flow(palette, existing_folders=[], prefilled_password=pw)


def prompt_add_entry_flow(
    palette: Palette,
    *,
    existing_folders: list[str],
    prefilled_password: str | None = None,
) -> None:
    rc, name = run_rofi(
        [],
        palette=palette,
        prompt="＋ Name",
        placeholder="e.g. GitHub, AWS, OpenRouter…",
        mesg="Step 1/5 — Entry name (required). Press Esc to cancel.",
        markup_rows=False,
        width_px=560,
        lines=0,
    )
    if rc != 0 or not name.strip():
        return
    name = name.strip()

    rc, username = run_rofi(
        [],
        palette=palette,
        prompt="＋ User",
        placeholder="Username or email (Enter to skip)…",
        mesg=f"Step 2/5 — Username for <b>{html.escape(name)}</b> (optional).",
        markup_rows=False,
        width_px=560,
        lines=0,
    )
    if rc != 0:
        return
    username = username.strip()

    password = prefilled_password
    if password is None:
        pw_options = [
            ("strong24", "󰢁  Generate strong password (24 chars, symbols)"),
            ("alnum20", "󰢁  Generate alphanumeric password (20 chars)"),
            ("dice5", "󰢁  Generate diceware passphrase (5 words)"),
            ("manual", "󰌾  Enter my own password (masked)"),
        ]
        rc, pw_idx = run_rofi(
            [f"<b>{html.escape(label)}</b>" for _, label in pw_options],
            palette=palette,
            prompt="＋ Pass",
            placeholder="Generate or enter password…",
            mesg=f"Step 3/5 — Password for <b>{html.escape(name)}</b>.",
            format_index=True,
            width_px=560,
            lines=len(pw_options),
        )
        if rc != 0 or not pw_idx.isdigit():
            return
        choice = pw_options[int(pw_idx)][0]
        if choice == "manual":
            rc, entered = run_rofi(
                [],
                palette=palette,
                prompt="󰌾 Pass",
                placeholder="Type or paste password…",
                mesg=f"Enter password for <b>{html.escape(name)}</b>:",
                password=True,
                width_px=560,
                lines=0,
            )
            if rc != 0:
                return
            password = entered
        else:
            password = generate_password_value(choice)
            if not password:
                notify("Bitwarden", "Failed to generate password", urgency="critical")
                return

    rc, uri = run_rofi(
        [],
        palette=palette,
        prompt="＋ URL",
        placeholder="https://example.com (Enter to skip)…",
        mesg=f"Step 4/5 — Website URL for <b>{html.escape(name)}</b> (optional).",
        markup_rows=False,
        width_px=560,
        lines=0,
    )
    if rc != 0:
        return
    uri = uri.strip()

    folder_choices = ["(No folder)"] + sorted({f for f in existing_folders if f})
    rc, folder_out = run_rofi(
        folder_choices,
        palette=palette,
        prompt="＋ Folder",
        placeholder="Pick existing folder or type a new one…",
        mesg=f"Step 5/5 — Folder for <b>{html.escape(name)}</b> (optional).",
        markup_rows=False,
        width_px=560,
        lines=min(max(len(folder_choices), 1), 8),
    )
    if rc != 0:
        return
    folder = "" if folder_out.strip() in ("", "(No folder)") else folder_out.strip()

    cmd = ["add"]
    if uri:
        cmd.extend(["--uri", uri])
    if folder:
        cmd.extend(["--folder", folder])
    cmd.append(name)
    if username:
        cmd.append(username)

    ok, err = run_rbw_with_editor_content(cmd, f"{password}\n")
    if not ok:
        notify("Bitwarden", f"Failed to save '{name}': {err or 'rbw add failed'}", urgency="critical")
        return

    notify("Bitwarden", f"Saved '{name}' to vault")

    post = [
        ("type_pw", "󰌌  Type password now"),
        ("copy_pw", f"󰆏  Copy password (clears in {PASSWORD_CLEAR_SECS}s)"),
    ]
    if username:
        post.insert(1, ("autotype", "󰌌  Auto-type  username ⇥ password"))
    post.append(("done", "󰄬  Done"))

    rc, idx = run_rofi(
        [f"<b>{html.escape(lbl)}</b>" for _, lbl in post],
        palette=palette,
        prompt="󰄬 Saved",
        mesg=f"<b>{html.escape(name)}</b> saved to Bitwarden.",
        format_index=True,
        width_px=520,
        lines=len(post),
    )
    if rc != 0 or not idx.isdigit():
        return
    act = post[int(idx)][0]
    if act == "type_pw":
        type_text_into_window(password)
    elif act == "autotype":
        autotype_credentials(username, password)
    elif act == "copy_pw":
        copy_to_clipboard(password, clear_after=PASSWORD_CLEAR_SECS)
        notify("Bitwarden", f"Password copied (clears in {PASSWORD_CLEAR_SECS}s)")


def prompt_edit_entry_flow(palette: Palette, row: VaultRow, raw: dict[str, Any]) -> None:
    options = [
        ("change_pw", "󰌾  Change password (masked input)"),
        ("regen_pw", "󰢁  Generate & replace password (24 chars)"),
        ("terminal", "󰏫  Edit full entry in terminal ($EDITOR)"),
    ]
    rc, idx = run_rofi(
        [f"<b>{html.escape(lbl)}</b>" for _, lbl in options],
        palette=palette,
        prompt="󰏫 Edit",
        mesg=f"Edit <b>{html.escape(row.name)}</b>"
        + (f" ({html.escape(row.username)})" if row.username else ""),
        format_index=True,
        width_px=540,
        lines=len(options),
    )
    if rc != 0 or not idx.isdigit():
        return
    choice = options[int(idx)][0]
    if choice == "terminal":
        launch_edit_terminal(row.entry_id)
        return

    notes = raw.get("notes") or ""
    if choice == "change_pw":
        rc2, new_pw = run_rofi(
            [],
            palette=palette,
            prompt="󰌾 New Pass",
            placeholder="Enter new password…",
            mesg=f"Replace password for <b>{html.escape(row.name)}</b>:",
            password=True,
            width_px=540,
            lines=0,
        )
        if rc2 != 0 or not new_pw:
            return
    else:
        new_pw = generate_password_value("strong24")
        if not new_pw:
            notify("Bitwarden", "Failed to generate replacement password", urgency="critical")
            return

    content = f"{new_pw}\n{notes}" if notes else f"{new_pw}\n"
    ok, err = run_rbw_with_editor_content(["edit", row.entry_id], content)
    if not ok:
        notify("Bitwarden", f"Failed to update '{row.name}': {err or 'rbw edit failed'}", urgency="critical")
        return

    copy_to_clipboard(new_pw, clear_after=PASSWORD_CLEAR_SECS)
    notify("Bitwarden", f"Updated '{row.name}' — new password copied ({PASSWORD_CLEAR_SECS}s)")


def prompt_delete_entry_flow(palette: Palette, row: VaultRow) -> bool:
    rc, idx = run_rofi(
        [
            "<b>Cancel</b>",
            f'<span color="{palette.error}"><b>󰆴  Yes, permanently delete</b></span>',
        ],
        palette=palette,
        prompt="󰆴 Delete",
        mesg=f"Permanently delete <b>{html.escape(row.name)}</b>"
        + (f" ({html.escape(row.username)})" if row.username else "")
        + " from Bitwarden?",
        format_index=True,
        width_px=540,
        lines=2,
    )
    if rc == 0 and idx == "1":
        res = rbw_run("remove", row.entry_id)
        if res.returncode == 0:
            notify("Bitwarden", f"Deleted '{row.name}'")
            return True
        notify("Bitwarden", f"Could not delete '{row.name}': {res.stderr.strip()}", urgency="critical")
    return False


def execute_direct_action(palette: Palette, row: VaultRow, action_name: str) -> bool:
    """Run a direct shortcut action on `row`. Returns True if overlay should exit."""
    raw = fetch_entry_raw(row.entry_id)
    if raw is None:
        notify("Bitwarden", f"Could not fetch '{row.name}'", urgency="critical")
        return True
    data = raw.get("data") or {}
    username = data.get("username") or row.username or ""
    password = data.get("password") or ""

    if action_name == "autotype":
        if not username and not password:
            notify("Bitwarden", f"'{row.name}' has no username or password", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        autotype_credentials(username, password)
        maybe_copy_totp_after_password(raw, row.entry_id)
        return True

    if action_name == "type_password":
        if not password:
            notify("Bitwarden", f"'{row.name}' has no password", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        type_text_into_window(password)
        maybe_copy_totp_after_password(raw, row.entry_id)
        return True

    if action_name == "type_username":
        if not username:
            notify("Bitwarden", f"'{row.name}' has no username", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        type_text_into_window(username)
        return True

    if action_name == "type_totp":
        code = fetch_totp(row.entry_id)
        if not code:
            notify("Bitwarden", f"'{row.name}' has no TOTP code", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        type_text_into_window(code)
        return True

    if action_name == "copy_password":
        if not password:
            notify("Bitwarden", f"'{row.name}' has no password", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        copy_to_clipboard(password, clear_after=PASSWORD_CLEAR_SECS)
        notify("Bitwarden", f"Password for '{row.name}' copied ({PASSWORD_CLEAR_SECS}s)")
        return True

    if action_name == "copy_username":
        if not username:
            notify("Bitwarden", f"'{row.name}' has no username", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        copy_to_clipboard(username)
        notify("Bitwarden", f"Username for '{row.name}' copied")
        return True

    if action_name == "copy_totp":
        code = fetch_totp(row.entry_id)
        if not code:
            notify("Bitwarden", f"'{row.name}' has no TOTP code", urgency="normal")
            return True
        save_frecency_hit(row.entry_id)
        copy_to_clipboard(code, clear_after=TOTP_CLEAR_SECS)
        notify("Bitwarden 2FA", f"TOTP for '{row.name}' copied ({TOTP_CLEAR_SECS}s)")
        return True

    if action_name == "edit_entry":
        prompt_edit_entry_flow(palette, row, raw)
        return True

    return False


def show_entry_action_menu(palette: Palette, row: VaultRow) -> bool:
    """Show action menu for a single vault entry. Returns True if done, False to go back."""
    raw = fetch_entry_raw(row.entry_id)
    if raw is None:
        notify("Bitwarden", f"Could not load '{row.name}'", urgency="critical")
        return True

    actions = build_entry_actions(raw, row.entry_id)
    formatted = [
        f'<b>{html.escape(a.label)}</b>'
        + (f'  <span color="{palette.muted}">{html.escape(a.detail)}</span>' if a.detail else "")
        for a in actions
    ]
    subtitle = " · ".join(p for p in [row.username, f"[{row.folder}]" if row.folder else ""] if p)
    mesg = f"<b>{html.escape(row.name)}</b>" + (f"  —  {html.escape(subtitle)}" if subtitle else "")
    mesg += "  ·  <b>Esc</b> back"

    rc, out = run_rofi(
        formatted,
        palette=palette,
        prompt="󰌋 Action",
        placeholder="Choose action…",
        mesg=mesg,
        format_index=True,
        width_px=640,
        lines=min(len(actions), 12),
    )
    if rc != 0 or not out.isdigit():
        return False

    chosen = actions[int(out)]
    if chosen.kind == "type_password":
        save_frecency_hit(row.entry_id)
        type_text_into_window(chosen.value)
        maybe_copy_totp_after_password(raw, row.entry_id)
        return True
    if chosen.kind == "autotype":
        return execute_direct_action(palette, row, "autotype")
    if chosen.kind == "type_text":
        save_frecency_hit(row.entry_id)
        type_text_into_window(chosen.value)
        return True
    if chosen.kind == "type_totp":
        return execute_direct_action(palette, row, "type_totp")
    if chosen.kind == "copy_secret":
        save_frecency_hit(row.entry_id)
        copy_to_clipboard(chosen.value, clear_after=chosen.clear_secs)
        notify("Bitwarden", f"Copied from '{row.name}' (clears in {chosen.clear_secs}s)")
        return True
    if chosen.kind == "copy_plain":
        save_frecency_hit(row.entry_id)
        copy_to_clipboard(chosen.value)
        notify("Bitwarden", f"Copied from '{row.name}'")
        return True
    if chosen.kind == "copy_totp":
        return execute_direct_action(palette, row, "copy_totp")
    if chosen.kind == "open_url":
        subprocess.Popen(
            ["xdg-open", chosen.value],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    if chosen.kind == "edit":
        prompt_edit_entry_flow(palette, row, raw)
        return True
    if chosen.kind == "delete":
        prompt_delete_entry_flow(palette, row)
        return False

    return True


def prompt_setup_menu(palette: Palette, reason: str = "") -> None:
    mesg = (
        f'<span color="{palette.error}"><b>Bitwarden is not set up in rbw yet.</b></span>\n'
        + (f"{html.escape(reason)}\n" if reason else "")
        + "Run first-time registration + login once, then SUPER+U unlocks your full vault."
    )
    choices = [
        ("setup", "󰌾  Log in & Register Bitwarden  (opens setup terminal)"),
        ("gen", "󰢁  Generate a random password  (works offline)"),
    ]
    rc, idx = run_rofi(
        [f"<b>{html.escape(label)}</b>" for _, label in choices],
        palette=palette,
        prompt="󰌋 Setup",
        placeholder="Choose an option…",
        mesg=mesg,
        format_index=True,
        width_px=620,
        lines=len(choices),
    )
    if rc != 0 or not idx.isdigit():
        return
    if choices[int(idx)][0] == "setup":
        launch_setup_terminal()
    else:
        prompt_generate_flow(palette, allow_save=False)


def ensure_unlocked(palette: Palette) -> bool:
    if rbw_run("unlocked").returncode == 0:
        return True

    if not is_rbw_registered():
        prompt_setup_menu(palette)
        return False

    error_banner = ""
    while True:
        mesg = "Vault is locked. Enter your Bitwarden master password to unlock."
        if error_banner:
            mesg = f'<span color="{palette.error}"><b>{html.escape(error_banner)}</b></span>\n{mesg}'
        rc, pw = run_rofi(
            [],
            palette=palette,
            prompt="󰌾 Unlock",
            placeholder="Master password…",
            mesg=mesg,
            password=True,
            width_px=520,
            lines=0,
        )
        if rc != 0:
            return False
        if not pw:
            error_banner = "Password cannot be empty."
            continue

        ok, err = inline_unlock(pw)
        pw = ""
        if ok:
            return True

        lower = err.lower()
        if any(tok in lower for tok in ("register", "not logged in", "api key", "failed to load config", "email")):
            prompt_setup_menu(palette, reason=err)
            return False
        error_banner = "Could not unlock — check your master password and try again."


def format_vault_row(row: VaultRow, palette: Palette) -> str:
    parts = [f"<b>{html.escape(row.name)}</b>"]
    if row.username:
        parts.append(f'<span color="{palette.muted}">{html.escape(row.username)}</span>')
    if row.folder:
        parts.append(f'<span color="{palette.accent}" size="small">[{html.escape(row.folder)}]</span>')
    return "   ".join(parts)


def main_vault_loop(palette: Palette) -> None:
    status_note = ""
    while True:
        res = rbw_run("list", "--fields", "id,name,user,folder")
        if res.returncode != 0:
            if not ensure_unlocked(palette):
                return
            res = rbw_run("list", "--fields", "id,name,user,folder")
            if res.returncode != 0:
                prompt_setup_menu(palette, reason=res.stderr.strip())
                return

        entries = sort_rows_by_frecency(parse_rbw_list(res.stdout), load_frecency())
        folders = sorted({e.folder for e in entries if e.folder})

        special_rows = [
            ("add_entry", f'<span color="{palette.accent}"><b>＋  Add new login</b></span>   <span color="{palette.muted}">Save a new password to Bitwarden (Alt+n)</span>'),
            ("generate", f'<span color="{palette.accent}"><b>󰢁  Generate password</b></span>   <span color="{palette.muted}">Strong random or diceware passphrase (Alt+g)</span>'),
            ("sync", f'<span color="{palette.accent}"><b>󰑓  Sync vault</b></span>   <span color="{palette.muted}">Pull latest entries from Bitwarden (Alt+s)</span>'),
            ("lock", f'<span color="{palette.accent}"><b>󰌾  Lock vault</b></span>   <span color="{palette.muted}">Lock rbw agent now (Alt+l)</span>'),
        ]

        display_rows = [format_vault_row(e, palette) for e in entries] + [lbl for _, lbl in special_rows]
        hint = (
            "<b>↵</b> Actions  ·  <b>Alt+1</b> User⇥Pass  ·  <b>Alt+2</b> Type Pass  ·  "
            "<b>Alt+c</b> Copy Pass  ·  <b>Alt+u</b> User  ·  <b>Alt+t</b> TOTP  ·  "
            "<b>Alt+n</b> New  ·  <b>Alt+g</b> Gen  ·  <b>Alt+e</b> Edit  ·  <b>Alt+s</b> Sync  ·  <b>Alt+l</b> Lock"
        )
        mesg = f'<span color="{palette.success}"><b>{html.escape(status_note)}</b></span>\n{hint}' if status_note else hint
        status_note = ""

        rc, out = run_rofi(
            display_rows,
            palette=palette,
            prompt=f"󰌋 Vault ({len(entries)})",
            placeholder="Search logins, usernames, folders, or actions…",
            mesg=mesg,
            format_index=True,
            keybinds=MAIN_KEYBINDS,
            width_px=780,
            lines=11,
        )

        if rc == 1:
            return

        # Global actions triggered via Alt+n / Alt+g / Alt+s / Alt+l regardless of selection
        action_name = ""
        if rc >= 10:
            kb_idx = rc - 10
            if 0 <= kb_idx < len(MAIN_KEYBINDS):
                action_name = MAIN_KEYBINDS[kb_idx][1]

        if action_name == "add_entry":
            prompt_add_entry_flow(palette, existing_folders=folders)
            return
        if action_name == "generate":
            prompt_generate_flow(palette)
            return
        if action_name == "sync":
            sync_res = rbw_run("sync")
            if sync_res.returncode == 0:
                status_note = "Vault synced."
            else:
                notify("Bitwarden", f"Sync failed: {sync_res.stderr.strip()}", urgency="critical")
            continue
        if action_name == "lock":
            rbw_run("lock")
            notify("Bitwarden", "Vault locked")
            return

        if not out.isdigit():
            return
        idx = int(out)

        # Selected one of the special action rows at the bottom
        if idx >= len(entries):
            sp_idx = idx - len(entries)
            if 0 <= sp_idx < len(special_rows):
                sp_action = special_rows[sp_idx][0]
                if sp_action == "add_entry":
                    prompt_add_entry_flow(palette, existing_folders=folders)
                    return
                if sp_action == "generate":
                    prompt_generate_flow(palette)
                    return
                if sp_action == "sync":
                    sync_res = rbw_run("sync")
                    status_note = "Vault synced." if sync_res.returncode == 0 else ""
                    if sync_res.returncode != 0:
                        notify("Bitwarden", f"Sync failed: {sync_res.stderr.strip()}", urgency="critical")
                    continue
                if sp_action == "lock":
                    rbw_run("lock")
                    notify("Bitwarden", "Vault locked")
                    return
            return

        selected = entries[idx]
        if action_name:
            if execute_direct_action(palette, selected, action_name):
                return
            continue

        # Default Enter -> entry action menu (Esc returns to main search)
        if show_entry_action_menu(palette, selected):
            return


def list_vault_entries_payload() -> dict[str, Any]:
    res = rbw_run("list", "--fields", "id,name,user,folder")
    if res.returncode != 0:
        return {"ok": False, "state": "locked", "entries": [], "folders": [], "error": res.stderr.strip()}
    rows = sort_rows_by_frecency(parse_rbw_list(res.stdout), load_frecency())
    folders = sorted({r.folder for r in rows if r.folder})
    entries = [
        {"id": r.entry_id, "name": r.name, "username": r.username, "folder": r.folder}
        for r in rows
    ]
    return {"ok": True, "state": "unlocked", "entries": entries, "folders": folders}


def sanitize_actions_for_ui(actions: list[VaultAction]) -> list[dict[str, Any]]:
    """Return UI-safe action descriptors — never expose secret values to QML."""
    out: list[dict[str, Any]] = []
    for idx, act in enumerate(actions):
        out.append(
            {
                "index": idx,
                "label": act.label,
                "detail": act.detail,
                "kind": act.kind,
                "isSecret": act.is_secret,
                "clearSecs": act.clear_secs,
            }
        )
    return out


def execute_entry_action_by_index(entry_id: str, action_index: int, *, settle_secs: float = 0.18) -> dict[str, Any]:
    raw = fetch_entry_raw(entry_id)
    if raw is None:
        return {"ok": False, "error": "Could not load entry"}
    name = str(raw.get("name") or "Entry")
    actions = build_entry_actions(raw, entry_id)
    if action_index < 0 or action_index >= len(actions):
        return {"ok": False, "error": "Invalid action index"}
    chosen = actions[action_index]
    data = raw.get("data") or {}
    username = data.get("username") or ""
    password = data.get("password") or ""

    if chosen.kind == "type_password":
        save_frecency_hit(entry_id)
        type_text_into_window(chosen.value, settle_secs=settle_secs)
        maybe_copy_totp_after_password(raw, entry_id)
        return {"ok": True, "message": f"Typed password for {name}"}
    if chosen.kind == "autotype":
        save_frecency_hit(entry_id)
        autotype_credentials(username, password, settle_secs=settle_secs)
        maybe_copy_totp_after_password(raw, entry_id)
        return {"ok": True, "message": f"Auto-typed {name}"}
    if chosen.kind == "type_text":
        save_frecency_hit(entry_id)
        type_text_into_window(chosen.value, settle_secs=settle_secs)
        return {"ok": True, "message": f"Typed field for {name}"}
    if chosen.kind == "type_totp":
        code = fetch_totp(entry_id)
        if not code:
            notify("Bitwarden", f"'{name}' has no TOTP code", urgency="normal")
            return {"ok": False, "error": "No TOTP code"}
        save_frecency_hit(entry_id)
        type_text_into_window(code, settle_secs=settle_secs)
        return {"ok": True, "message": f"Typed TOTP for {name}"}
    if chosen.kind == "copy_secret":
        save_frecency_hit(entry_id)
        copy_to_clipboard(chosen.value, clear_after=chosen.clear_secs)
        notify("Bitwarden", f"Copied from '{name}' (clears in {chosen.clear_secs}s)")
        return {"ok": True, "message": f"Copied (clears in {chosen.clear_secs}s)"}
    if chosen.kind == "copy_plain":
        save_frecency_hit(entry_id)
        copy_to_clipboard(chosen.value)
        notify("Bitwarden", f"Copied from '{name}'")
        return {"ok": True, "message": "Copied to clipboard"}
    if chosen.kind == "copy_totp":
        code = fetch_totp(entry_id)
        if not code:
            notify("Bitwarden", f"'{name}' has no TOTP code", urgency="normal")
            return {"ok": False, "error": "No TOTP code"}
        save_frecency_hit(entry_id)
        copy_to_clipboard(code, clear_after=TOTP_CLEAR_SECS)
        notify("Bitwarden 2FA", f"TOTP for '{name}' copied ({TOTP_CLEAR_SECS}s)")
        return {"ok": True, "message": f"TOTP copied ({TOTP_CLEAR_SECS}s)"}
    if chosen.kind == "open_url":
        subprocess.Popen(
            ["xdg-open", chosen.value],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "message": "Opened URL"}
    if chosen.kind == "edit":
        launch_edit_terminal(entry_id)
        return {"ok": True, "message": "Opened editor"}
    return {"ok": False, "error": f"Unsupported action kind: {chosen.kind}"}


def handle_api(api_args: list[str]) -> dict[str, Any]:
    """JSON RPC backend invoked by the Quickshell Caelestia-styled overlay."""
    if not api_args:
        return {"ok": False, "error": "Missing API command"}
    cmd = api_args[0]

    if cmd == "state":
        if rbw_run("unlocked").returncode == 0:
            return list_vault_entries_payload()
        if not is_rbw_registered():
            return {"ok": True, "state": "unregistered", "entries": [], "folders": []}
        return {"ok": True, "state": "locked", "entries": [], "folders": []}

    if cmd == "unlock":
        raw_in = sys.stdin.readline(MAX_PASSWORD_BYTES * 6 + 2)
        try:
            payload = json.loads(raw_in)
            pw = str(payload.get("password") or "")
        except (ValueError, AttributeError):
            return {"ok": False, "state": "locked", "error": "Invalid unlock request"}
        ok, err = inline_unlock(pw)
        pw = ""
        if ok:
            return list_vault_entries_payload()
        lower = err.lower()
        if any(tok in lower for tok in ("register", "not logged in", "api key", "failed to load config", "email")):
            return {"ok": False, "state": "unregistered", "error": err or "Bitwarden is not registered yet."}
        return {"ok": False, "state": "locked", "error": "Wrong master password — try again."}

    if cmd == "entry" and len(api_args) >= 2:
        entry_id = api_args[1]
        raw = fetch_entry_raw(entry_id)
        if raw is None:
            return {"ok": False, "error": "Could not load vault entry."}
        data = raw.get("data") or {}
        actions = build_entry_actions(raw, entry_id)
        return {
            "ok": True,
            "id": entry_id,
            "name": raw.get("name") or "",
            "username": data.get("username") or "",
            "folder": raw.get("folder") or "",
            "hasTotp": bool(data.get("totp")),
            "actions": sanitize_actions_for_ui(actions),
        }

    if cmd == "exec" and len(api_args) >= 3:
        entry_id = api_args[1]
        action_name = api_args[2]
        if action_name == "index" and len(api_args) >= 4 and api_args[3].isdigit():
            return execute_entry_action_by_index(entry_id, int(api_args[3]))
        raw = fetch_entry_raw(entry_id)
        if raw is None:
            return {"ok": False, "error": "Could not load entry"}
        row = VaultRow(
            entry_id=entry_id,
            name=str(raw.get("name") or ""),
            username=str((raw.get("data") or {}).get("username") or ""),
            folder=str(raw.get("folder") or ""),
        )
        # Allow Quickshell drawer close animation to hand focus back cleanly.
        if action_name in ("autotype", "type_password", "type_username", "type_totp"):
            time.sleep(0.06)
        execute_direct_action(Palette(), row, action_name)
        return {"ok": True}

    if cmd == "add":
        raw_in = sys.stdin.readline(65536)
        try:
            payload = json.loads(raw_in)
        except ValueError:
            return {"ok": False, "error": "Invalid JSON payload"}
        name = str(payload.get("name") or "").strip()
        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        uri = str(payload.get("uri") or "").strip()
        folder = str(payload.get("folder") or "").strip()
        notes = str(payload.get("notes") or "")
        if not name:
            return {"ok": False, "error": "Entry name is required."}
        if not password:
            return {"ok": False, "error": "Password is required."}
        rbw_cmd = ["add"]
        if uri:
            rbw_cmd.extend(["--uri", uri])
        if folder:
            rbw_cmd.extend(["--folder", folder])
        rbw_cmd.append(name)
        if username:
            rbw_cmd.append(username)
        content = f"{password}\n{notes}" if notes else f"{password}\n"
        ok, err = run_rbw_with_editor_content(rbw_cmd, content)
        if not ok:
            return {"ok": False, "error": err or "Could not save entry to Bitwarden."}
        notify("Bitwarden", f"Saved '{name}' to vault")
        state = list_vault_entries_payload()
        state["message"] = f"Saved '{name}'"
        return state

    if cmd == "update-password" and len(api_args) >= 2:
        entry_id = api_args[1]
        if not UUID_RE.fullmatch(entry_id):
            return {"ok": False, "error": "Invalid entry ID"}
        raw_in = sys.stdin.readline(MAX_PASSWORD_BYTES * 6 + 2)
        try:
            payload = json.loads(raw_in)
            new_pw = str(payload.get("password") or "")
        except (ValueError, AttributeError):
            return {"ok": False, "error": "Invalid payload"}
        if not new_pw:
            return {"ok": False, "error": "Password cannot be empty."}
        raw = fetch_entry_raw(entry_id)
        notes = (raw or {}).get("notes") or ""
        name = (raw or {}).get("name") or "entry"
        content = f"{new_pw}\n{notes}" if notes else f"{new_pw}\n"
        ok, err = run_rbw_with_editor_content(["edit", entry_id], content)
        if not ok:
            return {"ok": False, "error": err or "Could not update entry."}
        copy_to_clipboard(new_pw, clear_after=PASSWORD_CLEAR_SECS)
        notify("Bitwarden", f"Updated '{name}' — new password copied ({PASSWORD_CLEAR_SECS}s)")
        return {"ok": True, "message": f"Updated '{name}' (password copied)"}

    if cmd == "delete" and len(api_args) >= 2:
        entry_id = api_args[1]
        if not UUID_RE.fullmatch(entry_id):
            return {"ok": False, "error": "Invalid entry ID"}
        res = rbw_run("remove", entry_id)
        if res.returncode != 0:
            return {"ok": False, "error": res.stderr.strip() or "Could not delete entry."}
        notify("Bitwarden", "Entry deleted")
        state = list_vault_entries_payload()
        state["message"] = "Entry deleted"
        return state

    if cmd == "generate":
        style = api_args[1] if len(api_args) >= 2 else "strong24"
        pw = generate_password_value(style)
        if not pw:
            return {"ok": False, "error": "Failed to generate password."}
        return {"ok": True, "password": pw}

    if cmd == "type-literal":
        raw_in = sys.stdin.readline(65536)
        try:
            payload = json.loads(raw_in)
            text = str(payload.get("text") or "")
        except ValueError:
            return {"ok": False, "error": "Invalid payload"}
        if text:
            type_text_into_window(text, settle_secs=0.18)
        return {"ok": True}

    if cmd == "copy-literal":
        raw_in = sys.stdin.readline(65536)
        try:
            payload = json.loads(raw_in)
            text = str(payload.get("text") or "")
            clear_after = int(payload.get("clear_after", PASSWORD_CLEAR_SECS))
        except (ValueError, TypeError):
            return {"ok": False, "error": "Invalid payload"}
        if text:
            copy_to_clipboard(text, clear_after=clear_after)
            notify("Bitwarden", f"Copied to clipboard (clears in {clear_after}s)" if clear_after > 0 else "Copied to clipboard")
        return {"ok": True}

    if cmd == "sync":
        res = rbw_run("sync")
        if res.returncode != 0:
            return {"ok": False, "error": res.stderr.strip() or "Sync failed."}
        state = list_vault_entries_payload()
        state["message"] = "Vault synced"
        return state

    if cmd == "lock":
        rbw_run("lock")
        notify("Bitwarden", "Vault locked")
        return {"ok": True, "state": "locked", "entries": [], "folders": [], "message": "Vault locked"}

    if cmd == "setup":
        launch_setup_terminal()
        return {"ok": True}

    if cmd == "edit-terminal" and len(api_args) >= 2:
        entry_id = api_args[1]
        if not UUID_RE.fullmatch(entry_id):
            return {"ok": False, "error": "Invalid entry ID"}
        launch_edit_terminal(entry_id)
        return {"ok": True}

    return {"ok": False, "error": f"Unknown API command: {cmd}"}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="rofi-vault",
        description="Bitwarden overlay powered by rbw + rofi",
    )
    parser.add_argument("--add", action="store_true", help="Jump straight to adding a new login")
    parser.add_argument("--generate", action="store_true", help="Jump straight to password generator")
    parser.add_argument("--sync", action="store_true", help="Sync vault and notify")
    parser.add_argument("--lock", action="store_true", help="Lock vault and notify")
    parser.add_argument("--setup", action="store_true", help="Open guided Bitwarden setup terminal")
    parser.add_argument(
        "--api",
        nargs="+",
        metavar="CMD",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--clear-clipboard",
        nargs=2,
        metavar=("SHA256", "SECONDS"),
        help=argparse.SUPPRESS,
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    args = parse_args(argv)

    if args.api:
        result = handle_api(args.api)
        print(json.dumps(result), flush=True)
        return 0

    if args.clear_clipboard:
        digest, secs = args.clear_clipboard
        clear_clipboard_if_matching(digest, int(secs))
        return 0

    if args.lock:
        rbw_run("lock")
        notify("Bitwarden", "Vault locked")
        return 0

    if args.sync:
        res = rbw_run("sync")
        if res.returncode == 0:
            notify("Bitwarden", "Vault synced")
            return 0
        notify("Bitwarden", f"Sync failed: {res.stderr.strip()}", urgency="critical")
        return 1

    if args.setup:
        launch_setup_terminal()
        return 0

    if toggle_existing_instance():
        return 0

    pid_file = write_pid_file()
    palette = load_palette()
    try:
        if args.generate:
            prompt_generate_flow(palette, allow_save=is_rbw_registered())
            return 0

        if not ensure_unlocked(palette):
            return 0

        if args.add:
            res = rbw_run("list", "--fields", "id,name,user,folder")
            folders = sorted({e.folder for e in parse_rbw_list(res.stdout) if e.folder}) if res.returncode == 0 else []
            prompt_add_entry_flow(palette, existing_folders=folders)
            return 0

        main_vault_loop(palette)
        return 0
    finally:
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
