{ pkgs, lib, ... }:
let
  hyprWorkspaceCycle = pkgs.writeShellScriptBin "hypr-workspace-cycle" (builtins.readFile ./hypr-workspace-cycle.sh);
  hyprWorkspaceNext = pkgs.writeShellScriptBin "hypr-workspace-next" ''exec "${hyprWorkspaceCycle}/bin/hypr-workspace-cycle" next'';
  hyprWorkspacePrev = pkgs.writeShellScriptBin "hypr-workspace-prev" ''exec "${hyprWorkspaceCycle}/bin/hypr-workspace-cycle" prev'';
in
{
  wayland.windowManager.hyprland.settings = {

    ### Monitors and devices ###
    monitor = [
      # Laptop panel on the left (logical 1920x1200 at 1.5x scale).
      "eDP-1,preferred,0x0,1.5"
      # Desk monitor (Sceptre Y27) on the right at its native 120Hz mode.
      "desc:Sceptre Tech Inc Sceptre Y27 MXX275BIG0001,2560x1440@120,auto-right,1"
      # JVC TV: use its widescreen mode instead of the 4:3 high-refresh mode.
      "desc:Shenzhen MTC Co. Ltd JVC TV,1920x1080@60,auto-right,1"
      # Any other external monitor plugged into any port: right of eDP-1, highest refresh.
      ",highrr,auto-right,auto"
    ];

    device = [
      { name = "elan-touchscreen"; output = "eDP-1"; }
      { name = "elan-touchscreen-stylus"; output = "eDP-1"; }
    ];

    exec-once = [
      "systemctl --user restart xdg-desktop-portal.service"
      "nmcli radio wifi off && nmcli radio wifi on &"
      "bwfloat &"
      "squeekboard &"
      "comms-hub &"
      "signal-desktop &"
      "kitty --class StartupTerm &"

      "${pkgs.kdePackages.kdeconnect-kde}/bin/kdeconnect-indicator &"

      "sleep 4"
      "[workspace 22 silent; fullscreen] flatpak run com.github.xournalpp.xournalpp"
      "firefox"

      "${hyprWorkspaceCycle}/bin/hypr-workspace-cycle rotation-vertical"
      "waydroid show-full-ui &"
      "flatpak run com.github.xournalpp.xournalpp &"
      "sleep 12 && ${hyprWorkspaceCycle}/bin/hypr-workspace-cycle rotation-landscape &"
    ];

    ### Input hardware ###
    input = {
      kb_layout = "us";
      kb_options = "caps:swapescape";
      follow_mouse = 1;
      accel_profile = "flat";
      force_no_accel = 1;
      sensitivity = 0.8;
      scroll_factor = 0.6;
      touchpad = {
        natural_scroll = true;
        disable_while_typing = false;
        drag_lock = 2;
        scroll_factor = 0.5;
      };
    };

    cursor = {
      no_hardware_cursors = 1;
      # Keep cursor on the target monitor when jumping workspaces by keyboard,
      # so follow_mouse=1 doesn't yank focus back to the previous screen.
      warp_on_change_workspace = 1;
    };

    ### Appearance ###
    general = {
      gaps_in = 6;
      gaps_out = 10;
      border_size = 2;
      "col.active_border" = "rgba(f5f5f5ee) rgba(c8c8c8cc) 45deg";
      "col.inactive_border" = "rgba(44444488)";
      layout = "master";
      allow_tearing = false;
    };

    decoration = {
      rounding = 10;
      dim_inactive = true;
      dim_strength = 0.12;
      blur = {
        enabled = true;
        size = 3;
        passes = 2;
        new_optimizations = true;
        noise = 0.02;
      };
      shadow = {
        enabled = true;
        range = 4;
        render_power = 3;
        color = "rgba(1a1a1aee)";
      };
    };

    animations = {
      enabled = lib.mkDefault true;
      bezier = "myBezier,0.05,0.9,0.1,1.05";
      animation = [
        "windows,1,7,myBezier"
        "windowsOut,1,7,default,popin 80%"
        "border,1,10,default"
        "borderangle,1,8,default"
        "fade,1,7,default"
        "workspaces,1,6,default"
      ];
    };

    ### Layout ###
    master.new_on_top = false;
    dwindle = {
      pseudotile = true;
      preserve_split = true;
    };

    misc = {
      force_default_wallpaper = -1;
      enable_swallow = false;
      swallow_regex = "^(Alacritty|kitty|footclient|foot)$";
    };

    debug.disable_scale_checks = true;
    xwayland.force_zero_scaling = true;
  };
}
