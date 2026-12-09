#!/usr/bin/env bash
#===============================================================================
# Hyprland Monitor Action Helpers
#===============================================================================
# Port-agnostic multi-monitor commands that work reliably in both directions
# regardless of whether the external display is on DP-1, DP-5, HDMI-A-1, etc.
#
# Usage:
#   hypr-monitor-action focus <l|r|next>
#   hypr-monitor-action send-window <l|r|next> [--silent]
#   hypr-monitor-action move-workspace <l|r|next>
#   hypr-monitor-action swap-workspaces
#===============================================================================

set -euo pipefail

cmd="${1:-}"
dir="${2:-next}"
flag="${3:-}"

monitors_json="$(hyprctl monitors -j)"
enabled_count="$(jq '[.[] | select(.disabled == false)] | length' <<< "$monitors_json")"
if (( enabled_count < 2 )); then
  exit 0
fi

# Resolve target monitor by physical direction (l/r) or cycle (next).
resolve_target_monitor() {
  local mode="$1"
  jq -r --arg mode "$mode" '
    ([.[] | select(.disabled == false)] | sort_by(.x, .y)) as $mons |
    ($mons | map(.focused) | index(true) // 0) as $idx |
    ($mons[$idx]) as $cur |
    if $mode == "l" then
      ([$mons[] | select(.x < $cur.x)] | last | .name) // empty
    elif $mode == "r" then
      ([$mons[] | select(.x > $cur.x)] | first | .name) // empty
    else
      $mons[($idx + 1) % ($mons | length)].name
    end
  ' <<< "$monitors_json"
}

cur_mon="$(jq -r '(.[] | select(.focused == true and .disabled == false) | .name) // empty' <<< "$monitors_json" | head -n1)"

case "$cmd" in
  focus)
    target="$(resolve_target_monitor "$dir")"
    [[ -z "$target" ]] && exit 0
    hyprctl dispatch focusmonitor "$target" >/dev/null
    ;;

  send-window)
    target="$(resolve_target_monitor "$dir")"
    [[ -z "$target" ]] && exit 0
    active_addr="$(hyprctl activewindow -j | jq -r '.address // empty')"
    [[ -z "$active_addr" || "$active_addr" == "null" ]] && exit 0
    target_ws="$(jq -r --arg m "$target" '.[] | select(.name == $m) | .activeWorkspace.id // empty' <<< "$monitors_json" | head -n1)"
    [[ -z "$target_ws" ]] && exit 0
    if [[ "$flag" == "--silent" ]]; then
      hyprctl dispatch movetoworkspacesilent "${target_ws}" >/dev/null
    else
      hyprctl dispatch movetoworkspace "${target_ws}" >/dev/null
    fi
    ;;

  move-workspace)
    target="$(resolve_target_monitor "$dir")"
    [[ -z "$target" ]] && exit 0
    hyprctl dispatch movecurrentworkspacetomonitor "$target" >/dev/null
    ;;

  swap-workspaces)
    target="$(resolve_target_monitor next)"
    [[ -z "$cur_mon" || -z "$target" || "$cur_mon" == "$target" ]] && exit 0
    hyprctl dispatch swapactiveworkspaces "${cur_mon} ${target}" >/dev/null
    ;;

  *)
    echo "usage: hypr-monitor-action <focus|send-window|move-workspace|swap-workspaces> [l|r|next] [--silent]" >&2
    exit 1
    ;;
esac
