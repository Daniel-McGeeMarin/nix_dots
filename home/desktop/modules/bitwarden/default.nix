{ config, lib, pkgs, secrets, ... }:
# System-wide Bitwarden overlay styled to match Caelestia Quickshell.
#
# Architecture:
# - `bitwarden-overlay.service`: lightweight Quickshell daemon (`shell.qml`)
#   watching ~/.local/state/caelestia/scheme.json live, rendering a bottom-docked
#   Material You drawer with Rubik typography, pill search bar, gliding
#   highlight pill, inline unlock, full add/edit/generate forms, and Hyprland
#   GlobalShortcut + Quickshell IPC bindings (~0ms toggle).
# - `vault-backend`: Python 3 backend handling rbw, secure AF_UNIX socket
#   pinentry handoff, stdin-only wtype / XWayland auto-typing, hash-verified
#   clipboard auto-clear, and Rofi fallback (`--rofi`).
# - `pinentry-vault`: Assuan pinentry supporting `rofi-vault:`, `graphide-vault:`,
#   Wayland Rofi masked prompt, and `pinentry-curses` headless fallback.
let
  rbwSecrets = secrets.rbw or { };
  rbwEmail = rbwSecrets.email or "amidnight4127@gmail.com";
  rbwBaseUrl = rbwSecrets.baseUrl or null;
  rbwIdentityUrl = rbwSecrets.identityUrl or null;

  quickshell = pkgs.unstable.quickshell;

  pinentryVault = pkgs.writeShellApplication {
    name = "pinentry-vault";
    runtimeInputs = [ pkgs.python3 pkgs.rofi pkgs.pinentry-curses ];
    text = ''
      export PINENTRY_FALLBACK="${pkgs.pinentry-curses}/bin/pinentry-curses"
      exec ${lib.getExe pkgs.python3} ${./pinentry_vault.py} "$@"
    '';
  };

  bitwardenSetup = pkgs.writeShellApplication {
    name = "bitwarden-setup";
    runtimeInputs = [ pkgs.rbw pkgs.coreutils ];
    text = builtins.readFile ./bitwarden-setup.sh;
  };

  vaultBackend = pkgs.writeShellApplication {
    name = "vault-backend";
    runtimeInputs = with pkgs; [
      python3
      rofi
      rbw
      wtype
      wl-clipboard
      hyprland
      kitty
      libnotify
      xdg-utils
      bitwardenSetup
    ];
    text = ''
      exec ${lib.getExe pkgs.python3} ${./vault_overlay.py} "$@"
    '';
  };

  overlayQmlDir = pkgs.writeTextDir "shell.qml" (builtins.readFile ./shell.qml);

  # Primary CLI entrypoint: talks to the running Caelestia-styled Quickshell
  # overlay via IPC for instant toggle, falling back to the Rofi overlay when
  # `--rofi` is passed or the Quickshell daemon is not running.
  bitwardenOverlay = pkgs.writeShellApplication {
    name = "bitwarden-overlay";
    runtimeInputs = [ quickshell vaultBackend ];
    text = ''
      if [ "''${1:-}" = "--rofi" ]; then
        shift
        exec vault-backend "$@"
      fi
      cmd="toggle"
      case "''${1:-}" in
        ""|--toggle)   cmd="toggle" ;;
        --open)        cmd="open" ;;
        --add)         cmd="add" ;;
        --generate)    cmd="generate" ;;
        --sync)        cmd="sync" ;;
        --lock)        cmd="lock" ;;
        --setup)       cmd="setup" ;;
        --close)       cmd="close" ;;
        --help|-h|--api|--clear-clipboard)
          exec vault-backend "$@"
          ;;
        *)
          exec vault-backend "$@"
          ;;
      esac
      if quickshell -p "${overlayQmlDir}" ipc call vault "$cmd" >/dev/null 2>&1; then
        exit 0
      fi
      exec vault-backend "$@"
    '';
  };

  # Keep `rofi-vault` on PATH (used by `rice ipc vault` and CLI muscle memory).
  rofiVault = pkgs.writeShellScriptBin "rofi-vault" ''
    exec ${bitwardenOverlay}/bin/bitwarden-overlay "$@"
  '';
in
{
  config = lib.mkIf config.programs.rbw.enable {
    programs.rbw.settings = {
      email = lib.mkDefault rbwEmail;
      lock_timeout = lib.mkDefault 3600;
      sync_interval = lib.mkDefault 3600;
      pinentry = lib.mkDefault pinentryVault;
    }
    // lib.optionalAttrs (rbwBaseUrl != null) { base_url = lib.mkDefault rbwBaseUrl; }
    // lib.optionalAttrs (rbwIdentityUrl != null) { identity_url = lib.mkDefault rbwIdentityUrl; };

    home.packages = [
      pinentryVault
      bitwardenSetup
      vaultBackend
      bitwardenOverlay
      rofiVault
    ];

    systemd.user.services.bitwarden-overlay = {
      Unit = {
        Description = "Caelestia-styled Quickshell Bitwarden overlay";
        After = [ "graphical-session.target" ];
        PartOf = [ "graphical-session.target" ];
        ConditionEnvironment = "WAYLAND_DISPLAY";
      };
      Service = {
        Type = "simple";
        Environment = [
          "BITWARDEN_BACKEND=${vaultBackend}/bin/vault-backend"
        ];
        ExecStart = "${quickshell}/bin/quickshell -p ${overlayQmlDir}";
        KillMode = "process";
        Restart = "on-failure";
        RestartSec = "2s";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };

    xdg.desktopEntries."bitwarden-vault" = {
      name = "Bitwarden Vault";
      genericName = "Password Manager Overlay";
      comment = "Search, auto-type, copy, generate, and save Bitwarden passwords";
      exec = "${bitwardenOverlay}/bin/bitwarden-overlay";
      icon = "dialog-password";
      categories = [ "Utility" "Security" ];
      terminal = false;
    };

    wayland.windowManager.hyprland.settings = {
      windowrule = [
        # Centered floating terminals for first-time rbw login/register and $EDITOR edits.
        "float, class:^(bitwarden-setup|bitwarden-edit)$"
        "size 860 520, class:^(bitwarden-setup|bitwarden-edit)$"
        "center, class:^(bitwarden-setup|bitwarden-edit)$"
      ];
      layerrule = [
        # Quickshell animates its own Caelestia slide-up + fade; avoid Hyprland double-animating it.
        "noanim, ^(caelestia-bitwarden)$"
      ];
    };
  };
}
