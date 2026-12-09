#!/usr/bin/env python3
"""Sync Caelestia's dynamic colour scheme + blurred wallpaper into T3 Code.

Invoked automatically by caelestia-cli via theme.postHook (which passes
SCHEME_COLOURS, SCHEME_MODE, SCHEME_NAME, etc. in the environment), or run
manually to regenerate from ~/.local/state/caelestia/scheme.json.

Keeps T3 Code's window at 100% opacity (so all text/UI stay razor-sharp) while
rendering Caelestia's live wallpaper through T3 Code's native
`--theme-background-image` behind a Kitty-style translucent tinted glass veil.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

THEME_ID = "caelestia"
THEME_NAME = "Caelestia Glass"

XDG_STATE_HOME = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
CAELESTIA_STATE = XDG_STATE_HOME / "caelestia"
SCHEME_PATH = CAELESTIA_STATE / "scheme.json"
WALLPAPER_LINK = CAELESTIA_STATE / "wallpaper/current"

T3_USERDATA = Path.home() / ".t3/userdata"
T3_THEMES_DIR = T3_USERDATA / "themes"
T3_THEME_PATH = T3_THEMES_DIR / f"{THEME_ID}.json"
T3_BG_PATH = T3_THEMES_DIR / f"{THEME_ID}.jpg"
T3_BG_STAMP = T3_THEMES_DIR / f".{THEME_ID}-wall.stamp"
T3_SETTINGS_PATH = T3_USERDATA / "settings.json"


def norm_hex(value: str, fallback: str) -> str:
    raw = (value or "").strip().lstrip("#")
    if len(raw) == 6:
        try:
            int(raw, 16)
            return f"#{raw.lower()}"
        except ValueError:
            pass
    return fallback


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgba(hex_color: str, alpha: float) -> str:
    r, g, b = hex_to_rgb(hex_color)
    return f"rgba({r}, {g}, {b}, {alpha:.3f})"


def mix(hex_a: str, hex_b: str, weight_b: float) -> str:
    ra, ga, ba = hex_to_rgb(hex_a)
    rb, gb, bb = hex_to_rgb(hex_b)
    w = max(0.0, min(1.0, weight_b))
    r = round(ra * (1.0 - w) + rb * w)
    g = round(ga * (1.0 - w) + gb * w)
    b = round(ba * (1.0 - w) + bb * w)
    return f"#{r:02x}{g:02x}{b:02x}"


def find_magick() -> str | None:
    candidates = [
        shutil.which("magick"),
        str(Path.home() / ".nix-profile/bin/magick"),
        "/run/current-system/sw/bin/magick",
    ]
    for path in candidates:
        if path and os.access(path, os.X_OK):
            return path
    return None


def sync_wallpaper() -> tuple[str, bool]:
    """Render Caelestia's current wallpaper with Hyprland-style glass blur into caelestia.jpg."""
    if not WALLPAPER_LINK.exists():
        return "", False

    src = WALLPAPER_LINK.resolve()
    if not src.is_file():
        return "", False

    stat = src.stat()
    stamp_raw = f"{src}:{stat.st_mtime_ns}:{stat.st_size}:blur10"
    wall_hash = hashlib.sha256(stamp_raw.encode("utf-8")).hexdigest()[:12]

    try:
        if T3_BG_PATH.is_file() and T3_BG_STAMP.is_file() and T3_BG_STAMP.read_text(encoding="utf-8").strip() == wall_hash:
            return wall_hash, False
    except OSError:
        pass

    T3_THEMES_DIR.mkdir(parents=True, exist_ok=True)
    for stale_ext in (".png", ".webp"):
        (T3_THEMES_DIR / f"{THEME_ID}{stale_ext}").unlink(missing_ok=True)

    fd, tmp_name = tempfile.mkstemp(dir=T3_THEMES_DIR, prefix=f".{THEME_ID}-bg.", suffix=".jpg")
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        magick = find_magick()
        converted = False
        if magick:
            res = subprocess.run(
                [
                    magick,
                    str(src),
                    "-auto-orient",
                    "-resize",
                    "1920x1920>",
                    "-blur",
                    "0x10",
                    "-quality",
                    "86",
                    f"jpeg:{tmp_path}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            converted = res.returncode == 0 and tmp_path.stat().st_size > 0

        if not converted:
            shutil.copy2(src, tmp_path)

        os.replace(tmp_path, T3_BG_PATH)
        T3_BG_STAMP.write_text(wall_hash + "\n", encoding="utf-8")
        return wall_hash, True
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def load_scheme() -> tuple[dict[str, str], str]:
    env_colours = os.environ.get("SCHEME_COLOURS")
    env_mode = os.environ.get("SCHEME_MODE")
    if env_colours:
        try:
            colours = json.loads(env_colours)
            mode = (env_mode or "dark").strip().lower()
            return colours, ("light" if mode == "light" else "dark")
        except json.JSONDecodeError:
            pass

    if not SCHEME_PATH.is_file():
        raise FileNotFoundError(f"Caelestia scheme file not found: {SCHEME_PATH}")

    data = json.loads(SCHEME_PATH.read_text(encoding="utf-8"))
    colours = data.get("colours", {})
    mode = str(data.get("mode", "dark")).strip().lower()
    return colours, ("light" if mode == "light" else "dark")


def build_theme(raw: dict[str, str], mode: str, wall_hash: str) -> dict[str, Any]:
    is_dark = mode == "dark"

    def col(*keys: str, fallback: str) -> str:
        for key in keys:
            if key in raw and raw[key]:
                return norm_hex(raw[key], fallback)
        return fallback

    default_bg = "#141214" if is_dark else "#f7f5f7"
    default_fg = "#f0e6e6" if is_dark else "#1c1818"

    surface = col("surface", "background", "base", fallback=default_bg)
    on_surface = col("onSurface", "onBackground", "text", fallback=default_fg)
    on_surface_var = col("onSurfaceVariant", "subtext1", fallback=mix(on_surface, surface, 0.25))

    sc_lowest = col("surfaceContainerLowest", "crust", fallback=mix(surface, "#000000" if is_dark else "#ffffff", 0.22))
    sc_low = col("surfaceContainerLow", "mantle", fallback=mix(surface, on_surface, 0.04))
    sc = col("surfaceContainer", "surface0", fallback=mix(surface, on_surface, 0.07))
    sc_high = col("surfaceContainerHigh", "surface1", fallback=mix(surface, on_surface, 0.12))
    sc_highest = col("surfaceContainerHighest", "surface2", fallback=mix(surface, on_surface, 0.17))

    outline = col("outline", "subtext0", fallback=mix(on_surface, surface, 0.45))
    outline_var = col("outlineVariant", "surfaceVariant", "surface2", fallback=mix(on_surface, surface, 0.72))

    primary = col("primary", "mauve", fallback="#d8b4fe" if is_dark else "#6d28d9")
    on_primary = col("onPrimary", fallback="#180c12" if is_dark else "#ffffff")
    primary_container = col("primaryContainer", fallback=mix(primary, surface, 0.65))
    on_primary_container = col("onPrimaryContainer", fallback=on_surface)

    secondary = col("secondary", "lavender", fallback=mix(primary, on_surface, 0.35))
    secondary_container = col("secondaryContainer", fallback=mix(secondary, surface, 0.7))
    on_secondary_container = col("onSecondaryContainer", fallback=on_surface)

    tertiary = col("tertiary", "peach", fallback="#e2c28c" if is_dark else "#8d6b28")
    on_tertiary = col("onTertiary", fallback="#1a1204" if is_dark else "#ffffff")
    tertiary_container = col("tertiaryContainer", fallback=mix(tertiary, surface, 0.65))
    on_tertiary_container = col("onTertiaryContainer", fallback=on_surface)

    error = col("error", "red", "term1", fallback="#ffb4ab" if is_dark else "#ba1a1a")
    on_error = col("onError", fallback="#410002" if is_dark else "#ffffff")
    error_container = col("errorContainer", fallback=mix(error, surface, 0.68))

    success = col("success", "green", "term2", fallback="#b5ccba" if is_dark else "#2d6a4f")
    on_success = col("onSuccess", fallback="#16291c" if is_dark else "#ffffff")
    success_container = col("successContainer", fallback=mix(success, surface, 0.7))

    # Deepen dark backdrops so 100%-opaque text pops effortlessly over bright wallpapers.
    if is_dark:
        veil_surface = mix(surface, "#000000", 0.52)
        veil_lowest = mix(sc_lowest, "#000000", 0.62)
        glass_card = mix(sc_low, "#000000", 0.46)
        glass_popup = mix(sc, "#000000", 0.40)
        bubble_bg = mix(primary_container, "#000000", 0.42)
        crisp_text = mix(on_surface, "#ffffff", 0.72)
        crisp_muted = mix(on_surface_var, "#ffffff", 0.36)
        crisp_outline = mix(outline, "#ffffff", 0.24)
        on_primary_container = mix(on_primary_container, "#ffffff", 0.55)
    else:
        veil_surface = surface
        veil_lowest = sc_lowest
        glass_card = sc_low
        glass_popup = sc
        bubble_bg = primary_container
        crisp_text = on_surface
        crisp_muted = on_surface_var
        crisp_outline = outline

    specular = "#ffffff"
    spec_alpha = 0.09 if is_dark else 0.55
    shadow_alpha = 0.42 if is_dark else 0.12
    scope = ".dark" if is_dark else ":root:not(.dark)"
    has_wall = bool(wall_hash)

    colors = {
        "canvas": veil_surface,
        "chrome": veil_lowest,
        "toolbar": veil_surface,
        "toolbarForeground": crisp_text,
        "toolbarBorder": outline_var,
        "toolbarControl": glass_card,
        "toolbarControlForeground": crisp_text,
        "toolbarControlHover": sc_high,
        "surface": glass_card,
        "surfaceRaised": glass_popup,
        "surfaceOverlay": sc_high,
        "text": crisp_text,
        "textMuted": crisp_muted,
        "border": outline_var,
        "input": glass_card,
        "focus": primary,
        "accent": primary,
        "accentForeground": on_primary,
        "accentSurface": bubble_bg,
        "accentSurfaceForeground": on_primary_container,
        "secondary": secondary_container,
        "secondaryForeground": on_secondary_container,
        "muted": glass_popup,
        "mutedForeground": crisp_muted,
        "placeholder": crisp_outline,
        "secondaryLabel": crisp_muted,
        "iconMuted": crisp_outline,
        "error": error,
        "errorForeground": on_error,
        "errorSurface": error_container,
        "warning": tertiary,
        "warningForeground": on_tertiary,
        "warningSurface": tertiary_container,
        "update": success,
        "updateForeground": on_success,
        "updateSurface": success_container,
        "messageSurface": glass_popup,
        "messageForeground": crisp_text,
        "messageAction": sc_high,
        "messageActionForeground": crisp_text,
        "messageActionHover": sc_highest,
        "codeBackground": veil_lowest,
        "codeForeground": crisp_text,
        "searchMatchBackground": tertiary_container,
        "searchMatchForeground": on_tertiary_container,
        "searchMatchActiveBackground": primary,
        "searchMatchActiveForeground": on_primary,
        "sidebar": veil_lowest,
        "sidebarForeground": crisp_text,
        "sidebarMutedForeground": crisp_muted,
        "sidebarControlSurface": glass_card,
        "sidebarRowHover": glass_popup,
        "sidebarRowActive": sc_high,
        "sidebarRowSelected": bubble_bg,
        "sidebarBorder": outline_var,
        # Exact match to caelestia/utils/theme.py gen_sequences() for Kitty
        "terminalBackground": veil_surface,
        "terminalForeground": crisp_text,
        "terminalCursor": secondary,
        "terminalSelection": bubble_bg,
        "terminalScrollbar": outline_var,
        "terminalScrollbarHover": crisp_outline,
    }

    # Keep the outer backdrop translucent so dark smoked-glass text boxes still
    # clearly reveal the wallpaper behind them without double-darkening to solid.
    conv_veil_a = 0.56 if is_dark else 0.72
    conv_veil_b = 0.64 if is_dark else 0.78
    side_veil_a = 0.70 if is_dark else 0.80
    side_veil_b = 0.66 if is_dark else 0.76
    term_veil = 0.65 if is_dark else 0.78

    if has_wall:
        conv_bg = (
            f"linear-gradient(180deg, {rgba(veil_surface, conv_veil_a)} 0%, {rgba(veil_lowest, conv_veil_b)} 100%), "
            f"var(--theme-background-image) center / cover no-repeat fixed"
        )
        sidebar_bg = (
            f"linear-gradient(180deg, {rgba(veil_lowest, side_veil_a)} 0%, {rgba(veil_surface, side_veil_b)} 100%), "
            f"var(--theme-background-image) center / cover no-repeat fixed"
        )
        term_bg = (
            f"linear-gradient({rgba(veil_surface, term_veil)}, {rgba(veil_surface, term_veil)}), "
            f"var(--theme-background-image) center / cover no-repeat fixed"
        )
    else:
        conv_bg = f"linear-gradient(180deg, {veil_surface} 0%, {veil_lowest} 100%)"
        sidebar_bg = f"linear-gradient(180deg, {veil_lowest} 0%, {veil_surface} 100%)"
        term_bg = veil_surface

    css = f"""\
/* caelestia-wall:{wall_hash or "none"} */
:root {{
  --font-mono: "FiraCodeNerdFont-Regular", "FiraCode Nerd Font", ui-monospace, monospace;
  --radius: 0.625rem;
}}

/* Background-only Kitty-style glass over Caelestia's blurred wallpaper (text stays 100% opaque) */
{scope} [data-workspace-area="conversation"] {{
  background: {conv_bg} !important;
}}

{scope} [data-slot="sidebar-inner"] {{
  background: {sidebar_bg} !important;
  border-color: {rgba(outline_var, 0.42)} !important;
}}

/* Frosted glass header */
{scope} [data-chat-header] {{
  background-color: {rgba(veil_surface, 0.56 if is_dark else 0.72)} !important;
  backdrop-filter: blur(14px) saturate(1.22);
  -webkit-backdrop-filter: blur(14px) saturate(1.22);
  border-bottom: 1px solid {rgba(outline_var, 0.36)} !important;
}}

/* Sidebar thread rows: smooth Hyprland-style 10px glass pills */
{scope} [data-thread-item] {{
  border-radius: 10px;
  border: 1px solid transparent;
  transition: background-color 140ms ease, border-color 140ms ease;
}}

{scope} [data-thread-item]:hover {{
  background-color: {rgba(glass_popup, 0.64)} !important;
  border-color: {rgba(outline_var, 0.34)};
}}

/* Composer card: dark smoked glass surface + Hyprland-inspired primary focus ring */
{scope} [data-slot="composer-host"] {{
  background-color: {rgba(veil_lowest, 0.48 if is_dark else 0.68)} !important;
  backdrop-filter: blur(16px) saturate(1.25);
  -webkit-backdrop-filter: blur(16px) saturate(1.25);
  border: 1px solid {rgba(outline_var, 0.48)} !important;
  border-radius: 12px !important;
  box-shadow:
    inset 0 1px 0 {rgba(specular, spec_alpha)},
    0 8px 24px -10px {rgba("#000000", shadow_alpha)} !important;
  transition: border-color 160ms ease, box-shadow 160ms ease;
}}

{scope} [data-slot="composer-host"]:focus-within {{
  border-color: {rgba(primary, 0.65)} !important;
  box-shadow:
    inset 0 1px 0 {rgba(specular, spec_alpha * 1.3)},
    0 0 0 1px {rgba(primary, 0.24)},
    0 10px 28px -10px {rgba("#000000", shadow_alpha)} !important;
}}

/* User message bubble: primary-tinted dark smoked glass pill */
{scope} [data-user-message-bubble] {{
  background-color: {rgba(bubble_bg, 0.48 if is_dark else 0.56)} !important;
  backdrop-filter: blur(14px) saturate(1.2);
  -webkit-backdrop-filter: blur(14px) saturate(1.2);
  border: 1px solid {rgba(primary, 0.34)} !important;
  box-shadow: inset 0 1px 0 {rgba(specular, spec_alpha)};
}}

/* Assistant message box: dark smoked translucent glass (wallpaper glows through, text stays crisp) */
{scope} [data-message-role="assistant"] .chat-markdown {{
  color: {crisp_text} !important;
  background-color: {rgba(veil_lowest, 0.44 if is_dark else 0.60)} !important;
  backdrop-filter: blur(14px) saturate(1.18);
  -webkit-backdrop-filter: blur(14px) saturate(1.18);
  border: 1px solid {rgba(outline_var, 0.28)} !important;
  border-radius: 14px !important;
  padding: 16px 20px !important;
  box-shadow:
    inset 0 1px 0 {rgba(specular, spec_alpha * 0.7)},
    0 6px 20px -12px {rgba("#000000", shadow_alpha)} !important;
}}

{scope} .chat-markdown p,
{scope} .chat-markdown li,
{scope} .chat-markdown td,
{scope} .chat-markdown th,
{scope} .chat-markdown h1,
{scope} .chat-markdown h2,
{scope} .chat-markdown h3,
{scope} .chat-markdown h4,
{scope} .chat-markdown strong {{
  color: {crisp_text} !important;
}}

{scope} .chat-markdown :not(pre) > code {{
  background-color: {rgba(veil_lowest, 0.62 if is_dark else 0.72)} !important;
  color: {crisp_text} !important;
  border: 1px solid {rgba(outline_var, 0.42)} !important;
  border-radius: 6px;
}}

{scope} .chat-markdown a {{
  color: {primary} !important;
}}

{scope} [data-timeline-row-kind="work"] {{
  text-shadow: 0 1px 3px {rgba("#000000", 0.65 if is_dark else 0.0)};
}}

/* Code blocks: deeper smoked glass Kitty panes */
{scope} .chat-markdown-codeblock {{
  background-color: {rgba(veil_lowest, 0.52 if is_dark else 0.76)} !important;
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  border: 1px solid {rgba(outline_var, 0.42)} !important;
  border-radius: 10px !important;
  box-shadow: inset 0 1px 0 {rgba(specular, spec_alpha * 0.8)};
}}

/* Floating glass overlays: dialogs, popovers, menus, tooltips, thread details */
{scope} [data-thread-details-card],
{scope} [data-slot="dialog-popup"],
{scope} [data-slot="popover-popup"],
{scope} [data-slot="menu-popup"],
{scope} [data-slot="tooltip-popup"] {{
  background-color: {rgba(glass_popup, 0.82 if is_dark else 0.88)} !important;
  backdrop-filter: blur(20px) saturate(1.25);
  -webkit-backdrop-filter: blur(20px) saturate(1.25);
  border: 1px solid {rgba(outline_var, 0.54)} !important;
  box-shadow:
    inset 0 1px 0 {rgba(specular, spec_alpha)},
    0 12px 32px -12px {rgba("#000000", shadow_alpha * 1.25)} !important;
}}

/* Integrated terminal drawer: Kitty's exact 0.65 veil over blurred wallpaper */
{scope} [data-thread-terminal-drawer] {{
  background: {term_bg} !important;
  border-top: 1px solid {rgba(primary, 0.28)} !important;
}}

/* Slim translucent tinted scrollbars */
{scope} [data-slot="scroll-area-thumb"],
{scope} ::-webkit-scrollbar-thumb {{
  background-color: {rgba(outline, 0.38)} !important;
  border-radius: 999px;
}}

{scope} [data-slot="scroll-area-thumb"]:hover,
{scope} ::-webkit-scrollbar-thumb:hover {{
  background-color: {rgba(primary, 0.58)} !important;
}}
"""

    return {
        "version": 1,
        "name": THEME_NAME,
        "appearance": mode,
        "canvas": veil_surface,
        "accent": primary,
        "colors": colors,
        "css": css,
    }


def atomic_write_json(path: Path, payload: dict[str, Any]) -> bool:
    serialized = json.dumps(payload, indent=2) + "\n"
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == serialized:
            return False
    except OSError:
        pass

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return True


def sync_settings_if_active(mode: str, theme_changed: bool, force_select: bool = False) -> None:
    if not T3_SETTINGS_PATH.is_file():
        return
    try:
        settings = json.loads(T3_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return

    active_theme = settings.get("defaultTheme")
    if not force_select and active_theme != THEME_ID:
        return

    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    changed = False

    if active_theme != THEME_ID or theme_changed:
        settings["defaultTheme"] = THEME_ID
        settings["defaultThemeSetAt"] = now
        changed = True

    if settings.get("defaultAppearance") != mode:
        settings["defaultAppearance"] = mode
        settings["defaultAppearanceSetAt"] = now
        changed = True

    if changed:
        atomic_write_json(T3_SETTINGS_PATH, settings)


def main() -> int:
    force_select = "--select" in sys.argv[1:]
    colours, mode = load_scheme()
    wall_hash, wall_changed = sync_wallpaper()
    theme = build_theme(colours, mode, wall_hash)
    theme_changed = atomic_write_json(T3_THEME_PATH, theme)
    sync_settings_if_active(mode, theme_changed=(theme_changed or wall_changed), force_select=force_select)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
