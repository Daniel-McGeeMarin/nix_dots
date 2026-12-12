{ config, lib, pkgs, ... }:
let
  cfg = config.desktop.telemetry;
  python = pkgs.python3;
  awDbPath = "${config.home.homeDirectory}/.local/share/activitywatch/aw-server-rust/sqlite.db";

  danTelemPkg = pkgs.writeShellScriptBin "dan-telem" ''
    export DAN_TELEM_URL="''${DAN_TELEM_URL:-${cfg.serverUrl}}"
    exec ${lib.getExe python} ${./dan_telem.py} "$@"
  '';

  danTelemMcpPkg = pkgs.writeShellScriptBin "dan-telem-mcp" ''
    export DAN_TELEM_BIN="${danTelemPkg}/bin/dan-telem"
    exec ${lib.getExe python} ${./mcp_server.py} "$@"
  '';

  syncAgentBin = pkgs.writeShellScript "dan-telemetry-agent" ''
    exec ${lib.getExe python} ${./sync_agent.py} \
      --aw-host 127.0.0.1 \
      --aw-port ${toString cfg.localPort} \
      --server-url ${lib.escapeShellArg cfg.serverUrl} \
      --t3-db ${lib.escapeShellArg cfg.t3StateDb} \
      --enrich-interval 5 \
      --sync-interval 60 \
      --pactl ${pkgs.pulseaudio}/bin/pactl \
      --pgrep ${pkgs.procps}/bin/pgrep \
      --hyprctl ${pkgs.hyprland}/bin/hyprctl \
      --dbus-monitor ${pkgs.dbus}/bin/dbus-monitor
  '';
in
{
  options.desktop.telemetry = {
    enable = lib.mkEnableOption "lightweight laptop telemetry spool + XiaServer DB sync + dan-telem CLI/MCP";

    localPort = lib.mkOption {
      type = lib.types.port;
      default = 5600;
      description = "Loopback port for the local ActivityWatch collector spool.";
    };

    serverUrl = lib.mkOption {
      type = lib.types.str;
      default = "https://xiaserver.prairiedog-galaxy.ts.net:8458";
      description = "Canonical XiaServer telemetry DB endpoint over Tailscale HTTPS.";
    };

    idleTimeoutSeconds = lib.mkOption {
      type = lib.types.ints.positive;
      default = 180;
      description = "Seconds of inactivity before awatcher marks AFK.";
    };

    t3StateDb = lib.mkOption {
      type = lib.types.str;
      default = "${config.home.homeDirectory}/.t3/userdata/statev2.sqlite";
      description = "Path to local T3 Code SQLite DB (read-only incremental metadata sync).";
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [
      pkgs.aw-server-rust
      pkgs.awatcher
      danTelemPkg
      danTelemMcpPkg
    ];

    systemd.user.services.aw-server = {
      Unit = {
        Description = "ActivityWatch Rust local collector spool";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p ${config.home.homeDirectory}/.local/share/activitywatch/aw-server-rust";
        ExecStart = "${pkgs.aw-server-rust}/bin/aw-server --host 127.0.0.1 --port ${toString cfg.localPort} --dbpath ${awDbPath} --no-legacy-import";
        Restart = "on-failure";
        RestartSec = 3;
      };
      Install = {
        WantedBy = [ "graphical-session.target" ];
      };
    };

    systemd.user.services.awatcher = {
      Unit = {
        Description = "ActivityWatch Hyprland/Wayland active window and idle watcher";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" "aw-server.service" ];
        Wants = [ "aw-server.service" ];
      };
      Service = {
        ExecStart = "${pkgs.awatcher}/bin/awatcher --host 127.0.0.1 --port ${toString cfg.localPort} --idle-timeout ${toString cfg.idleTimeoutSeconds} --poll-time-window 1 --poll-time-idle 5";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install = {
        WantedBy = [ "graphical-session.target" ];
      };
    };

    systemd.user.services.dan-telemetry-agent = {
      Unit = {
        Description = "Personal telemetry enricher and incremental sync to XiaServer DB";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" "aw-server.service" ];
        Wants = [ "aw-server.service" ];
      };
      Service = {
        ExecStart = "${syncAgentBin}";
        Restart = "on-failure";
        RestartSec = 5;
      };
      Install = {
        WantedBy = [ "graphical-session.target" ];
      };
    };
  };
}
