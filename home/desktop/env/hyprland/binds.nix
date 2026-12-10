{ pkgs, lib, config, secrets, ... }:
let
  playerctl = "${pkgs.playerctl}/bin/playerctl";
  brightnessctl = "${pkgs.brightnessctl}/bin/brightnessctl";
  pactl = "${pkgs.pulseaudio}/bin/pactl";
  hyprWorkspaceCycle = pkgs.writeShellScriptBin "hypr-workspace-cycle" (builtins.readFile ./hypr-workspace-cycle.sh);
  hyprWorkspaceNext = pkgs.writeShellScriptBin "hypr-workspace-next" ''exec "${hyprWorkspaceCycle}/bin/hypr-workspace-cycle" next'';
  hyprWorkspacePrev = pkgs.writeShellScriptBin "hypr-workspace-prev" ''exec "${hyprWorkspaceCycle}/bin/hypr-workspace-cycle" prev'';
  graphideMaster = pkgs.writeShellApplication {
    name = "graphide-master";
    runtimeInputs = with pkgs; [ coreutils gnused git jq libnotify openssh systemd util-linux ];
    bashOptions = [ ];
    text = builtins.readFile ./graphide-master.sh;
  };
  # Explicitly update the running native instance, keeping agent terminals.
  graphideMasterSwitch = pkgs.writeShellApplication {
    name = "graphide-master-switch";
    runtimeInputs = with pkgs; [ coreutils findutils gnused git jq libnotify util-linux ];
    bashOptions = [ ];
    text = ''
      exec "$HOME/.local/bin/gdev" run master --rebuild "$@"
    '';
  };
in
{
  wayland.windowManager.hyprland = {
    settings = {
      "$mainMod" = "SUPER";

      gesture = [
        "3, left, dispatcher, exec, ${hyprWorkspaceNext}/bin/hypr-workspace-next"
        "3, right, dispatcher, exec, ${hyprWorkspacePrev}/bin/hypr-workspace-prev"
      ];

      bind = [
        "SUPER_SHIFT,C,exec,bash -c 'kill -9 $(hyprctl activewindow -j | jq .pid)'"

        # Bluetooth headset toggle
        ''
        $mainMod,M,exec,bash -c '[ "$(bluetoothctl info ${secrets.hypr.bluetoothHeadsetMac} | grep Connected | awk "{print \$2}")" = "yes" ] && bluetoothctl disconnect ${secrets.hypr.bluetoothHeadsetMac} || bluetoothctl connect ${secrets.hypr.bluetoothHeadsetMac}'
        ''

        # Quick paste helpers (work credentials)
        ''SUPER,bracketleft,exec,bash -c 'printf "${secrets.hypr.workEmail}" | wl-copy --trim-newline && hyprctl dispatch sendshortcut "CTRL,V,"' ''
        ''SUPER,bracketright,exec,bash -c 'printf "${secrets.hypr.workPassword}" | wl-copy --trim-newline && hyprctl dispatch sendshortcut "CTRL,V,"' ''
        ''SUPER,n,exec,bash -c 'printf "${secrets.hypr.workLinkedinUrl}" | wl-copy --trim-newline && hyprctl dispatch sendshortcut "CTRL,V,"' ''

        "$mainMod,Q,exec,kitty"
        # Open native Graphide with Q; rebuild and restart it with W.
        # gdev preserves the instance state and running agent terminals.
        "$mainMod SHIFT,Q,exec,${graphideMaster}/bin/graphide-master"
        "$mainMod SHIFT,W,exec,${graphideMasterSwitch}/bin/graphide-master-switch"
        # Reword the clipboard into Dan's own voice (graphide-tools
        # utilities/reword); the result goes back to the clipboard and a
        # notice shows it. Full path: ~/.local/bin is not on Hyprland's PATH.
        "$mainMod ALT,R,exec,$HOME/.local/bin/reword --notify"
        "$mainMod,C,killactive,"
        "CTRL$mainMod,M,exit,"
        "$mainMod,E,exec,xdg-open '/'"
        "$mainMod,W,exec,firefox"
        # Agent desktop picker: the Xvfb desktops gred visual-verify runs in,
        # plus the Windows test VM. Goes through `rice` so the key means the
        # same thing in both shells -- the Graphide launcher opens on its
        # Desktops tab, caelestia gets the Rofi picker -- and both end up
        # calling `agent-desktops open <id>`.
        #
        # This used to point at a plain path in the agent-config repo. That
        # file is now only a shim in front of `view-agent-desktops-rofi`, which
        # was never installed here, so the bind had been exiting 127.
        # ../shells.nix installs the real package.
        "$mainMod,A,global,graphide:desktops"
        "$mainMod,A,exec,rice key desktops"
        "$mainMod SHIFT,A,exec,pkill aiclip; aiclip"
        "$mainMod,V,togglefloating,"
"$mainMod SHIFT,R,exec,pkill rofi || rofi -show drun"
        # Internal artifact store (agent-made pages on XiaServer); also a tab
        # in the drun launcher above. See ../rofi/default.nix. Not SUPER+I:
        # claude-agents.nix owns that one.
        "$mainMod,Y,exec,pkill rofi || rofi -show artifacts"
        # Wi-Fi manager (wlctl), toggled; see ../../apps/wlctl.nix.
        "$mainMod,N,exec,wifi"
        # Textmoji picker: search by mood, pastes into the focused window. See
        # ../rofi/rofi-textmoji.sh.
        "$mainMod,semicolon,exec,pkill rofi || rofi-textmoji"

        # Desktop-shell surfaces. These do NOT name a shell. Each key has two
        # binds: the Graphide shell registers `graphide:<surface>` global
        # shortcuts and takes the key straight from Hyprland (an `ipc call`
        # started a Qt client on every press, ~0.2 s, and the launcher felt
        # slow); under caelestia nothing is registered, so the global is a
        # no-op and `rice key` goes the `rice ipc` way instead. `rice key`
        # does nothing while the Graphide shell is up. See ../shells.nix.
        "$mainMod,R,global,graphide:launcher"
        "$mainMod,R,exec,rice key launcher"
        "$mainMod SHIFT,A,global,graphide:accounts"
        "$mainMod SHIFT,A,exec,rice key sidebar"

        # Swap the whole desktop shell, live, no rebuild.
        "CTRL$mainMod,R,exec,rice toggle"

        # Bitwarden overlay (Caelestia-styled Quickshell drawer, see ../../modules/bitwarden/).
        # Uses Hyprland GlobalShortcut for 0ms wakeup when bitwarden-overlay.service
        # is running; kept off SUPER+U because claude-agents.nix owns SUPER+U.
        "$mainMod SHIFT,P,global,bitwarden-overlay:toggle"
        "$mainMod ALT,P,global,bitwarden-overlay:add"
        "$mainMod CTRL,P,global,bitwarden-overlay:generate"

        # Graphide-shell surfaces with no caelestia equivalent. Under
        # caelestia they pop a "no such surface" notification rather than
        # doing nothing silently.
        "$mainMod,U,global,graphide:vault"
        "$mainMod SHIFT,U,global,graphide:accounts"
        "$mainMod SHIFT,U,exec,rice key accounts"
        "$mainMod,B,global,graphide:bar"
        "$mainMod,B,exec,rice key bar"
        "$mainMod SHIFT,B,global,graphide:widgets"
        "$mainMod SHIFT,B,exec,rice key widgets"

        "$mainMod SHIFT, V, exec, mullvad reconnect"

        # Focus
        "$mainMod,H,movefocus,l"
        "$mainMod,L,movefocus,r"
        "$mainMod,K,movefocus,u"
        "$mainMod,J,movefocus,d"

        # Move window
        "$mainMod SHIFT,H,movewindoworgroup,l"
        "$mainMod SHIFT,L,movewindoworgroup,r"
        "$mainMod SHIFT,K,movewindoworgroup,u"
        "$mainMod SHIFT,J,movewindoworgroup,d"

        # Special workspaces
        "$mainMod,S,togglespecialworkspace,magic"
        "$mainMod SHIFT,S,movetoworkspace,special:magic"
        "$mainMod,D,togglespecialworkspace,scratch"
        "$mainMod SHIFT,D,movetoworkspace,special:scratch"
        "$mainMod,T,togglespecialworkspace,todo"
        "$mainMod SHIFT,T,movetoworkspace,special:todo"

        # Toggle Waydroid on/off (workspace 21 + portrait rotation); Shift+X for workspace 22
        "$mainMod,X,exec,${hyprWorkspaceCycle}/bin/hypr-workspace-cycle toggle"
        "$mainMod SHIFT,X,workspace, 22"
        "$mainMod,mouse_down,exec,${hyprWorkspaceNext}/bin/hypr-workspace-next"
        "$mainMod,mouse_up,exec,${hyprWorkspacePrev}/bin/hypr-workspace-prev"

        "$mainMod,Z,exec,qshot"
        "$mainMod,F,fullscreen,0"
        "CTRL$mainMod,F,fullscreen,1"
        "CTRL$mainMod,F11,fullscreenstate,2"
        "$mainMod,p,pin,"
        "$mainMod SHIFT ,Z,exec,grimblast copy area"
        "$mainMod,G,togglegroup"
        "$mainMod,f1,exec,hyprperf"
        "$mainMod,f2,exec,swapcaps"

        # Workspace numbers
        "$mainMod,1,workspace,1"
        "$mainMod,2,workspace,2"
        "$mainMod,3,workspace,3"
        "$mainMod,4,workspace,4"
        "$mainMod,5,workspace,5"
        "$mainMod,6,workspace,6"
        "$mainMod,7,workspace,7"
        "$mainMod,8,workspace,8"
        "$mainMod,9,workspace,9"
        "$mainMod,0,workspace,10"
        "$mainMod SHIFT,1,movetoworkspace,1"
        "$mainMod SHIFT,2,movetoworkspace,2"
        "$mainMod SHIFT,3,movetoworkspace,3"
        "$mainMod SHIFT,4,movetoworkspace,4"
        "$mainMod SHIFT,5,movetoworkspace,5"
        "$mainMod SHIFT,6,movetoworkspace,6"
        "$mainMod SHIFT,7,movetoworkspace,7"
        "$mainMod SHIFT,8,movetoworkspace,8"
        "$mainMod SHIFT,9,movetoworkspace,9"
        "$mainMod SHIFT,0,movetoworkspace,10"

        # Monitors (laptop eDP-1 on left = 6-10, external on right = 1-5)
        # Focus monitor: left / right / toggle other
        "$mainMod, comma,       exec, hypr-monitor-action focus l"
        "$mainMod, period,      exec, hypr-monitor-action focus r"
        "$mainMod, slash,       exec, hypr-monitor-action focus next"

        # Send active window to monitor's active workspace (focus follows)
        "$mainMod SHIFT, comma,  exec, hypr-monitor-action send-window l"
        "$mainMod SHIFT, period, exec, hypr-monitor-action send-window r"
        "$mainMod SHIFT, slash,  exec, hypr-monitor-action send-window next"

        # Send active window silently (keep focus on current monitor)
        "$mainMod ALT, comma,   exec, hypr-monitor-action send-window l --silent"
        "$mainMod ALT, period,  exec, hypr-monitor-action send-window r --silent"

        # Move whole workspace to monitor / swap the two monitors' workspaces
        "$mainMod CTRL, comma,  exec, hypr-monitor-action move-workspace l"
        "$mainMod CTRL, period, exec, hypr-monitor-action move-workspace r"
        "$mainMod CTRL, slash,  exec, hypr-monitor-action swap-workspaces"

        # Re-snap workspaces back to the default 1-5 / 6-10 split
        "$mainMod ALT, slash,   exec, hypr-monitor-sync --once"

        # Dylan's Law
        "$mainMod CTRL SHIFT, P, exec, brave --incognito https://pornhub.com"
      ];

      bindle = [
        ",XF86MonBrightnessUp,   exec, ${brightnessctl} set +5%; devbright"
        ",XF86MonBrightnessDown, exec, ${brightnessctl} set  5%-; devbright"
        ",XF86AudioRaiseVolume,  exec, ${pactl} set-sink-volume @DEFAULT_SINK@ +5%"
        ",XF86AudioLowerVolume,  exec, ${pactl} set-sink-volume @DEFAULT_SINK@ -5%"
        "CTRL $mainMod,H,resizeactive,-16 0"
        "CTRL $mainMod,L,resizeactive,16 0"
        "CTRL $mainMod,K,resizeactive,0 -16"
        "CTRL $mainMod,J,resizeactive,0 16"
        "SHIFT$mainMod,J,moveactive,0 16"
        "SHIFT$mainMod,K,moveactive,0 -16"
        "SHIFT$mainMod,H,moveactive,-16 0"
        "SHIFT$mainMod,L,moveactive,16 0"
      ];

      bindl = [
        ",XF86AudioPlay,    exec, ${playerctl} play-pause"
        ",XF86AudioStop,    exec, ${playerctl} pause"
        ",XF86AudioPause,   exec, ${playerctl} pause"
        ",XF86AudioPrev,    exec, ${playerctl} previous"
        ",XF86AudioNext,    exec, ${playerctl} next"
        ",XF86AudioMicMute, exec, ${pactl} set-source-mute @DEFAULT_SOURCE@ toggle"
      ];

      bindm = [
        "$mainMod,mouse:272,movewindow"
        "$mainMod,mouse:273,resizewindow"
      ];
    };

    extraConfig = ''
      # Corner gesture: toggle rotation
      $rotate = ${hyprWorkspaceCycle}/bin/hypr-workspace-cycle toggle-rotation

      plugin {
        touch_gestures {
          sensitivity = 20.0
          long_press_delay = 400

          hyprgrass-bind = , edge:ru:ld, exec, $rotate
          hyprgrass-bind = , edge:rd:lu, exec, $rotate

          # Swipe: isolated cycle (1-12 only; no cross into magic workspaces)
          hyprgrass-bind = , edge:r:l, exec, ${hyprWorkspaceNext}/bin/hypr-workspace-next
          hyprgrass-bind = , edge:l:r, exec, ${hyprWorkspacePrev}/bin/hypr-workspace-prev

          hyprgrass-bind = , edge:r:lu, exec, ${hyprWorkspaceNext}/bin/hypr-workspace-next
          hyprgrass-bind = , edge:l:ru, exec, ${hyprWorkspacePrev}/bin/hypr-workspace-prev

          hyprgrass-bind = , edge:r:ld, exec, ${hyprWorkspaceNext}/bin/hypr-workspace-next
          hyprgrass-bind = , edge:l:rd, exec, ${hyprWorkspacePrev}/bin/hypr-workspace-prev

          hyprgrass-bindm = , longpress:2, movewindow
          hyprgrass-bindm = , longpress:3, resizewindow
          hyprgrass-bind = , tap:3, exec, ${hyprWorkspaceCycle}/bin/hypr-workspace-cycle toggle

          # 4-finger tap toggles squeekboard
          hyprgrass-bind = , tap:4, exec, sh -c 'pgrep squeekboard >/dev/null || squeekboard & sleep 0.2; busctl --user get-property sm.puri.OSK0 /sm/puri/OSK0 sm.puri.OSK0 Visible 2>/dev/null | grep -q true && busctl --user call sm.puri.OSK0 /sm/puri/OSK0 sm.puri.OSK0 SetVisible b false || busctl --user call sm.puri.OSK0 /sm/puri/OSK0 sm.puri.OSK0 SetVisible b true'
        }
      }
    '';
  };
}
