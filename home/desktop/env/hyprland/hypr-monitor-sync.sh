#!/usr/bin/env bash
#===============================================================================
# Hyprland Dual-Monitor Pinned Workspace Sync
#===============================================================================
# Maintains a clean, predictable workspace-to-monitor layout across hotplugs,
# unplugs, different external ports (DP-*, HDMI-*, USB-C), and config reloads:
#
#   Dual-monitor (eDP-1 + any external monitor):
#     - External monitor (right): workspaces 1-5 (persistent, default 1)
#     - Laptop eDP-1 (left):      workspaces 6-10 (persistent, default 6)
#                                 plus tablet workspaces 21-22 (Waydroid/Xournal++)
#
#   Single-monitor (laptop unplugged, or clamshell external-only):
#     - Active monitor:           workspaces 1-10 (persistent, default 1)
#                                 plus 21-22
#
# Usage:
#   hypr-monitor-sync --once   Apply layout once and exit
#   hypr-monitor-sync          Apply layout, then watch Hyprland socket2 events
#===============================================================================

set -euo pipefail

LAPTOP_MON="eDP-1"

find_socket2() {
  local his="${HYPRLAND_INSTANCE_SIGNATURE:-}"
  if [[ -z "$his" ]]; then
    local d
    for d in "${XDG_RUNTIME_DIR}/hypr/"/*/; do
      if [[ -S "${d}.socket2.sock" ]]; then
        his="$(basename "$d")"
        break
      fi
    done
  fi
  if [[ -n "$his" && -S "${XDG_RUNTIME_DIR}/hypr/${his}/.socket2.sock" ]]; then
    printf '%s\n' "${XDG_RUNTIME_DIR}/hypr/${his}/.socket2.sock"
    return 0
  fi
  return 1
}

sync_monitors() {
  local monitors_json workspaces_json
  monitors_json="$(hyprctl monitors -j 2>/dev/null)" || return 0
  workspaces_json="$(hyprctl workspaces -j 2>/dev/null)" || return 0

  local count
  count="$(jq '[.[] | select(.disabled == false)] | length' <<< "$monitors_json")"
  [[ "$count" -eq 0 ]] && return 0

  local focused_mon laptop_present ext_mon only_mon
  focused_mon="$(jq -r '(.[] | select(.focused == true and .disabled == false) | .name) // empty' <<< "$monitors_json" | head -n1)"
  laptop_present="$(jq -r --arg l "$LAPTOP_MON" 'any(.[]; .disabled == false and .name == $l)' <<< "$monitors_json")"
  ext_mon="$(jq -r --arg l "$LAPTOP_MON" '[.[] | select(.disabled == false and .name != $l)] | sort_by(.x) | first | .name // empty' <<< "$monitors_json")"

  local batch=""
  local ws cur_mon

  if [[ "$laptop_present" == "true" && -n "$ext_mon" ]]; then
    # Dual-monitor mode: 1-5 on external, 6-10 (+ 21-22 tablet) on eDP-1.
    batch+="keyword workspace 1, monitor:${ext_mon}, default:true, persistent:true ; "
    for ws in 2 3 4 5; do
      batch+="keyword workspace ${ws}, monitor:${ext_mon}, persistent:true ; "
    done
    batch+="keyword workspace 6, monitor:${LAPTOP_MON}, default:true, persistent:true ; "
    for ws in 7 8 9 10; do
      batch+="keyword workspace ${ws}, monitor:${LAPTOP_MON}, persistent:true ; "
    done
    batch+="keyword workspace 21, monitor:${LAPTOP_MON} ; "
    batch+="keyword workspace 22, monitor:${LAPTOP_MON} ; "

    # Relocate any existing workspaces that belong to the other monitor.
    for ws in 1 2 3 4 5; do
      cur_mon="$(jq -r --argjson id "$ws" '.[] | select(.id == $id) | .monitor' <<< "$workspaces_json" | head -n1)"
      if [[ -n "$cur_mon" && "$cur_mon" != "$ext_mon" ]]; then
        batch+="dispatch moveworkspacetomonitor ${ws} ${ext_mon} ; "
      fi
    done
    for ws in 6 7 8 9 10 21 22; do
      cur_mon="$(jq -r --argjson id "$ws" '.[] | select(.id == $id) | .monitor' <<< "$workspaces_json" | head -n1)"
      if [[ -n "$cur_mon" && "$cur_mon" != "$LAPTOP_MON" ]]; then
        batch+="dispatch moveworkspacetomonitor ${ws} ${LAPTOP_MON} ; "
      fi
    done

    hyprctl --batch "$batch" >/dev/null 2>&1 || true

    # Ensure each monitor displays a workspace from its own range.
    monitors_json="$(hyprctl monitors -j 2>/dev/null)" || return 0
    local ext_active laptop_active fix_batch=""
    ext_active="$(jq -r --arg m "$ext_mon" '.[] | select(.name == $m) | .activeWorkspace.id // 0' <<< "$monitors_json" | head -n1)"
    laptop_active="$(jq -r --arg m "$LAPTOP_MON" '.[] | select(.name == $m) | .activeWorkspace.id // 0' <<< "$monitors_json" | head -n1)"

    if (( ext_active < 1 || ext_active > 5 )); then
      fix_batch+="dispatch focusmonitor ${ext_mon} ; dispatch workspace 1 ; "
    fi
    if (( (laptop_active < 6 || laptop_active > 10) && laptop_active != 21 && laptop_active != 22 )); then
      fix_batch+="dispatch focusmonitor ${LAPTOP_MON} ; dispatch workspace 6 ; "
    fi
    if [[ -n "$fix_batch" ]]; then
      if [[ -n "$focused_mon" ]]; then
        fix_batch+="dispatch focusmonitor ${focused_mon} ; "
      fi
      hyprctl --batch "$fix_batch" >/dev/null 2>&1 || true
    fi
  else
    # Single-monitor mode: collapse 1-10 (+ 21-22) onto the active monitor.
    only_mon="$(jq -r '[.[] | select(.disabled == false)] | first | .name // empty' <<< "$monitors_json")"
    [[ -z "$only_mon" ]] && return 0

    batch+="keyword workspace 1, monitor:${only_mon}, default:true, persistent:true ; "
    for ws in 2 3 4 5 6 7 8 9 10; do
      batch+="keyword workspace ${ws}, monitor:${only_mon}, persistent:true ; "
    done
    batch+="keyword workspace 21, monitor:${only_mon} ; "
    batch+="keyword workspace 22, monitor:${only_mon} ; "

    for ws in 1 2 3 4 5 6 7 8 9 10 21 22; do
      cur_mon="$(jq -r --argjson id "$ws" '.[] | select(.id == $id) | .monitor' <<< "$workspaces_json" | head -n1)"
      if [[ -n "$cur_mon" && "$cur_mon" != "$only_mon" ]]; then
        batch+="dispatch moveworkspacetomonitor ${ws} ${only_mon} ; "
      fi
    done

    hyprctl --batch "$batch" >/dev/null 2>&1 || true
  fi
}

if [[ "${1:-}" == "--once" ]]; then
  sync_monitors
  exit 0
fi

# Wait briefly for Hyprland socket2 on fresh session boot.
sock=""
for _ in $(seq 1 30); do
  if sock="$(find_socket2)"; then
    break
  fi
  sleep 0.5
done

if [[ -z "$sock" ]]; then
  echo "hypr-monitor-sync: Hyprland socket2 not found" >&2
  exit 1
fi

sync_monitors

while true; do
  socat -U - "UNIX-CONNECT:${sock}" 2>/dev/null | while IFS= read -r line; do
    case "$line" in
      monitoradded\>*|monitoraddedv2\>*|monitorremoved\>*|monitorremovedv2\>*|configreloaded\>*)
        sleep 0.3
        sync_monitors
        ;;
    esac
  done
  sleep 1
  sock="$(find_socket2)" || exit 0
done
