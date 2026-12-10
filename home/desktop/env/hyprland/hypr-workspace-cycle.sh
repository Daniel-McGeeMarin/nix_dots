#!/usr/bin/env bash
#===============================================================================
# Hyprland Isolated Workspace Ranges (with Per-Range Memory)
#===============================================================================
#
# Usage: hypr-workspace-cycle (next|prev|toggle|toggle-rotation|rotation-vertical|rotation-landscape)
#
#   next/prev           - Moves within current range; saves position to range-specific cache.
#   toggle              - Toggle Waydroid on/off: when off, rotate to vertical,
#                         switch to workspace 21, and launch Waydroid; when on
#                         (or already in 21–22), restore previous workspace +
#                         landscape rotation and stop the Waydroid session.
#   toggle-rotation     - Toggle display rotation only (for corner gesture; no waydroid).
#   rotation-vertical   - Set display to vertical (for exec-once / scripts).
#   rotation-landscape  - Set display to landscape (for exec-once / scripts).
#
#-------------------------------------------------------------------------------
# CONFIGURATION
#-------------------------------------------------------------------------------
TOGGLE_RANGE="21-22"
WAYDROID_WS="21"

# Rotation when entering/leaving TOGGLE_RANGE (e.g. vertical for 21–22, landscape otherwise)
# Set to 1 to enable; 0 to disable.
ROTATE_WITH_TOGGLE_RANGE="${ROTATE_WITH_TOGGLE_RANGE:-1}"
ROTATE_SCREEN="${ROTATE_SCREEN:-eDP-1}"
# Pin eDP-1 to 0x0 (left) so rotation never reorders monitors relative to external.
ROTATE_LANDSCAPE_MONITOR="${ROTATE_LANDSCAPE_MONITOR:-preferred,0x0,1.5,transform,0}"
ROTATE_VERTICAL_MONITOR="${ROTATE_VERTICAL_MONITOR:-preferred,0x0,2,transform,1}"
ROTATE_LANDSCAPE_INPUT="${ROTATE_LANDSCAPE_INPUT:-0}"
ROTATE_VERTICAL_INPUT="${ROTATE_VERTICAL_INPUT:-1}"
#===============================================================================

set -euo pipefail

HYPRCTL="${HYPRCTL:-hyprctl}"
JQ="${JQ:-jq}"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/hypr-workspace-memory"
mkdir -p "$CACHE_DIR"

# Apply landscape (horizontal) orientation
apply_landscape() {
  [[ "$ROTATE_WITH_TOGGLE_RANGE" != "1" ]] && return 0
  "$HYPRCTL" keyword monitor "${ROTATE_SCREEN},${ROTATE_LANDSCAPE_MONITOR}"
  "$HYPRCTL" keyword input:touchdevice:transform "$ROTATE_LANDSCAPE_INPUT"
  "$HYPRCTL" keyword input:tablet:transform "$ROTATE_LANDSCAPE_INPUT"
}

# Apply vertical orientation
apply_vertical() {
  [[ "$ROTATE_WITH_TOGGLE_RANGE" != "1" ]] && return 0
  "$HYPRCTL" keyword monitor "${ROTATE_SCREEN},${ROTATE_VERTICAL_MONITOR}"
  "$HYPRCTL" keyword input:touchdevice:transform "$ROTATE_VERTICAL_INPUT"
  "$HYPRCTL" keyword input:tablet:transform "$ROTATE_VERTICAL_INPUT"
}

# Toggle rotation (for corner gesture): if currently landscape → vertical, else → landscape
toggle_rotation() {
  local transform
  transform=$("$HYPRCTL" monitors -j | "$JQ" -r --arg n "$ROTATE_SCREEN" '.[] | select(.name == $n) | .transform')
  if [[ "${transform:-0}" == "0" ]]; then
    apply_vertical
  else
    apply_landscape
  fi
}

# Find which range contains the given workspace number
find_range_for_workspace() {
  local ws="$1"
  for range in $RANGES; do
    local start="${range%-*}"
    local end="${range#*-}"
    if (( ws >= start && ws <= end )); then
      echo "$range"
      return
    fi
  done
  echo ""
}

# Get the last used workspace for a specific range string (e.g., "1-12")
get_range_last_ws() {
  local range_str="$1"
  local cache_file="$CACHE_DIR/range_${range_str}"
  if [[ -f "$cache_file" ]]; then
    cat "$cache_file"
  else
    echo "${range_str%-*}" # Default to start of range
  fi
}

# Save the current workspace as the "last used" for its range
save_range_last_ws() {
  local ws="$1"
  local range_str
  range_str=$(find_range_for_workspace "$ws")
  if [[ -n "$range_str" ]]; then
    echo "$ws" > "$CACHE_DIR/range_${range_str}"
  fi
}

# Main Logic
DIRECTION="${1:-next}"

# Corner gesture: toggle rotation only (no workspace change)
if [[ "$DIRECTION" == "toggle-rotation" ]]; then
  toggle_rotation
  exit 0
fi
if [[ "$DIRECTION" == "rotation-vertical" ]]; then
  apply_vertical
  exit 0
fi
if [[ "$DIRECTION" == "rotation-landscape" ]]; then
  apply_landscape
  exit 0
fi

# Choose ranges dynamically: in dual-monitor mode, keep swipes/scrolls scoped
# to the focused monitor's pinned range (1-5 external, 6-10 laptop) instead of
# jumping across screens. In single-monitor mode, cycle across all 1-10.
ENABLED_MONITORS=$("$HYPRCTL" monitors -j | "$JQ" '[.[] | select(.disabled == false)] | length')
if (( ENABLED_MONITORS >= 2 )); then
  RANGES="1-5 6-10 ${TOGGLE_RANGE}"
else
  RANGES="1-10 ${TOGGLE_RANGE}"
fi

CURRENT_RAW=$("$HYPRCTL" activeworkspace -j | "$JQ" -r .name)

# Sanitize workspace name
CURRENT_NUM=1
[[ "$CURRENT_RAW" =~ ^[0-9]+$ ]] && CURRENT_NUM=$((10#$CURRENT_RAW))

# Always update memory for the current range before moving
save_range_last_ws "$CURRENT_NUM"
if (( CURRENT_NUM >= 1 && CURRENT_NUM <= 10 )); then
  echo "$CURRENT_NUM" > "$CACHE_DIR/last_normal"
fi

# Waydroid lifecycle helpers
WAYDROID_PIDFILE="$CACHE_DIR/waydroid.pid"

waydroid_pid_alive() {
  [[ -f "$WAYDROID_PIDFILE" ]] || return 1
  local pid
  pid=$(cat "$WAYDROID_PIDFILE" 2>/dev/null || true)
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  [[ -r "/proc/$pid/cmdline" ]] || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q 'waydroid'
}

waydroid_is_running() {
  if waydroid status 2>/dev/null | grep -q 'Session:[[:space:]]*RUNNING'; then
    return 0
  fi
  if waydroid_pid_alive; then
    return 0
  fi
  if "$HYPRCTL" clients -j 2>/dev/null | "$JQ" -e 'any(.[]; .class == "Waydroid" or (.class | startswith("waydroid.")))' >/dev/null 2>&1; then
    return 0
  fi
  return 1
}

start_waydroid() {
  # Detach in its own session and close lock fd 9 so the long-lived waydroid
  # process never holds toggle.lock.
  setsid waydroid show-full-ui </dev/null >/dev/null 2>&1 9>&- &
  echo $! > "$WAYDROID_PIDFILE"
  disown 2>/dev/null || true
}

stop_waydroid() {
  waydroid session stop >/dev/null 2>&1 || true
  # Clean up a still-booting show-full-ui process if it hadn't registered on DBus yet.
  if waydroid_pid_alive; then
    local pid
    pid=$(cat "$WAYDROID_PIDFILE" 2>/dev/null || true)
    kill "$pid" 2>/dev/null || true
  fi
  rm -f "$WAYDROID_PIDFILE"
}

laptop_active_ws() {
  "$HYPRCTL" monitors -j 2>/dev/null \
    | "$JQ" -r --arg n "$ROTATE_SCREEN" '.[] | select(.name == $n and .disabled == false) | .activeWorkspace.id // empty' \
    | head -n1
}

notify() {
  command -v notify-send >/dev/null 2>&1 && notify-send -t 2000 -a Waydroid "Waydroid" "$1" || true
}

#--- TOGGLE LOGIC (Open/close Waydroid on workspace 21 + rotate screen) ---
if [[ "$DIRECTION" == "toggle" ]]; then
  exec 9>"$CACHE_DIR/toggle.lock"
  flock -w 10 9 || exit 1

  CURRENT_RANGE=$(find_range_for_workspace "$CURRENT_NUM")

  if waydroid_is_running || [[ "$CURRENT_RANGE" == "$TOGGLE_RANGE" ]]; then
    if [[ "$CURRENT_RANGE" == "$TOGGLE_RANGE" ]]; then
      if [[ -f "$CACHE_DIR/last_normal" ]]; then
        TARGET=$(cat "$CACHE_DIR/last_normal")
      else
        TARGET=1
      fi
      # In dual-monitor mode, if last_normal is on the external monitor,
      # also restore eDP-1 off workspace 21/22 onto its previous laptop workspace.
      if (( ENABLED_MONITORS >= 2 )); then
        LAPTOP_TARGET=6
        [[ -f "$CACHE_DIR/last_laptop" ]] && LAPTOP_TARGET=$(cat "$CACHE_DIR/last_laptop")
        if [[ "$LAPTOP_TARGET" != "$TARGET" ]]; then
          "$HYPRCTL" dispatch workspace "$LAPTOP_TARGET" >/dev/null 2>&1 || true
        fi
      fi
      apply_landscape
      "$HYPRCTL" dispatch workspace "$TARGET"
    else
      # Waydroid was running on workspace 21 while user was focused on another workspace.
      # Keep the current workspace focused, restore eDP-1 if it is still on 21, and rotate back.
      LAPTOP_WS=$(laptop_active_ws)
      if (( ENABLED_MONITORS >= 2 )) && [[ "$LAPTOP_WS" == "$WAYDROID_WS" ]]; then
        LAPTOP_TARGET=6
        [[ -f "$CACHE_DIR/last_laptop" ]] && LAPTOP_TARGET=$(cat "$CACHE_DIR/last_laptop")
        "$HYPRCTL" dispatch workspace "$LAPTOP_TARGET" >/dev/null 2>&1 || true
        "$HYPRCTL" dispatch workspace "$CURRENT_NUM" >/dev/null 2>&1 || true
      fi
      apply_landscape
    fi

    if waydroid_is_running; then
      notify "Closing Waydroid..."
      stop_waydroid
    fi
  else
    LAPTOP_WS=$(laptop_active_ws)
    if [[ "$LAPTOP_WS" =~ ^[0-9]+$ ]] && (( LAPTOP_WS >= 1 && LAPTOP_WS <= 10 )); then
      echo "$LAPTOP_WS" > "$CACHE_DIR/last_laptop"
    fi

    apply_vertical
    "$HYPRCTL" dispatch workspace "$WAYDROID_WS"
    notify "Starting Waydroid..."
    start_waydroid
  fi

  exit 0
fi

#--- NEXT/PREV LOGIC (Within Range) ---
RANGE=$(find_range_for_workspace "$CURRENT_NUM")
[[ -z "$RANGE" ]] && RANGE="${RANGES%% *}"

START="${RANGE%-*}"
END="${RANGE#*-}"

case "$DIRECTION" in
  next)
    (( CURRENT_NUM < END )) && TARGET=$(( CURRENT_NUM + 1 )) || TARGET=$CURRENT_NUM
    ;;
  prev)
    (( CURRENT_NUM > START )) && TARGET=$(( CURRENT_NUM - 1 )) || TARGET=$CURRENT_NUM
    ;;
  *) exit 1 ;;
esac

# Update memory for the NEW workspace in this range
save_range_last_ws "$TARGET"
"$HYPRCTL" dispatch workspace "$TARGET"
