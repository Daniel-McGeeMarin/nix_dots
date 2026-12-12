{ config, lib, pkgs, ... }:
# Declarative personal zero-knowledge cloud drive + tiny daily backup.
#
# - Never touches XiaServer (corporate). Everything encrypts/decrypts locally.
# - Heavy/cold files live natively on encrypted Google Drive (`gdrive:vault`)
#   and mount on demand at `~/Cloud` via `rclone mount` (0 bytes local until
#   opened; local streaming cache capped at `vfsCacheMaxSize`).
# - Small critical local state (`backupPaths`: SSH/GPG keys, Signal backups,
#   nixos/local.nix) is backed up daily via `restic` to `rclone:gdrive:backups/personal`.
# - Keys (`rclone.conf` + `restic` password + plain S3Drive crypt password/salt)
#   live in one Bitwarden entry (`rbw`), so a brand-new NixOS machine restores
#   everything with `personal-cloud-restore`.
let
  cfg = config.personalCloud;

  configJson = builtins.toJSON {
    inherit (cfg)
      accountEmail
      mountPoint
      remoteName
      cryptRemoteName
      vaultSubdir
      backupSubdir
      bitwardenEntry
      backupPaths
      backupExcludes
      ;
  };

  personalCloudBin = pkgs.writeShellApplication {
    name = "personal-cloud";
    runtimeInputs = with pkgs; [
      python3
      rclone
      restic
      rbw
      copyparty
      fuse3
      coreutils
      xdg-utils
    ];
    text = ''
      export PATH="/run/wrappers/bin:$PATH"
      export PERSONAL_CLOUD_CONFIG_JSON=${lib.escapeShellArg configJson}
      exec ${lib.getExe pkgs.python3} ${./personal_cloud.py} "$@"
    '';
  };

  mkShortcut = name: subcmd: pkgs.writeShellScriptBin name ''
    exec ${personalCloudBin}/bin/personal-cloud ${subcmd} "$@"
  '';

  mountScript = pkgs.writeShellScript "personal-cloud-mount" ''
    set -euo pipefail
    export PATH="/run/wrappers/bin:${lib.makeBinPath [ pkgs.rclone pkgs.fuse3 pkgs.coreutils ]}"
    mkdir -p ${lib.escapeShellArg cfg.mountPoint}
    # Clear any stale FUSE mount left after an unclean shutdown.
    fusermount3 -uz ${lib.escapeShellArg cfg.mountPoint} 2>/dev/null || true
    exec rclone mount ${lib.escapeShellArg "${cfg.cryptRemoteName}:"} ${lib.escapeShellArg cfg.mountPoint} \
      --vfs-cache-mode full \
      --vfs-cache-max-size ${lib.escapeShellArg cfg.vfsCacheMaxSize} \
      --vfs-cache-max-age 72h \
      --vfs-read-chunk-size 32M \
      --vfs-read-ahead 64M \
      --dir-cache-time 72h \
      --poll-interval 30s \
      --umask 077 \
      --cache-dir "''${XDG_CACHE_HOME:-$HOME/.cache}/rclone"
  '';
in
{
  options.personalCloud = {
    enable = lib.mkEnableOption "declarative encrypted personal Google Drive mount + daily restic backup";

    accountEmail = lib.mkOption {
      type = lib.types.str;
      default = "xiafox4127@gmail.com";
      description = "Personal Google account backing the encrypted 2 TB Drive.";
    };

    mountPoint = lib.mkOption {
      type = lib.types.str;
      default = "${config.home.homeDirectory}/Cloud";
      description = "Local on-demand mount path for the encrypted Google Drive.";
    };

    remoteName = lib.mkOption {
      type = lib.types.str;
      default = "gdrive";
      description = "Base rclone remote name for Google Drive.";
    };

    cryptRemoteName = lib.mkOption {
      type = lib.types.str;
      default = "gdrive-crypt";
      description = "Encrypted rclone crypt wrapper remote name.";
    };

    vaultSubdir = lib.mkOption {
      type = lib.types.str;
      default = "vault";
      description = "Top-level directory on Google Drive holding encrypted vault blobs.";
    };

    backupSubdir = lib.mkOption {
      type = lib.types.str;
      default = "backups/personal";
      description = "Top-level directory on Google Drive holding encrypted restic snapshots.";
    };

    vfsCacheMaxSize = lib.mkOption {
      type = lib.types.str;
      default = "15G";
      description = "Maximum local streaming cache size for ~/Cloud (LRU evicted automatically).";
    };

    bitwardenEntry = lib.mkOption {
      type = lib.types.str;
      default = "Personal Cloud (rclone + restic)";
      description = "Bitwarden entry name storing the recovery bundle for instant machine swaps.";
    };

    backupPaths = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        ".ssh"
        ".gnupg"
        "Documents/backups"
        "nixos/local.nix"
      ];
      description = "Small critical local paths (relative to $HOME) included in daily restic snapshots.";
    };

    backupExcludes = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        "**/*.sock"
        "**/*.lock"
        "**/S.gpg-agent*"
        "**/S.dirmngr*"
        "**/S.scdaemon*"
        "**/random_seed"
        "**/.#*"
        "**/known_hosts.old"
      ];
      description = "Glob patterns excluded from daily restic snapshots (live sockets/locks).";
    };

    backupCalendar = lib.mkOption {
      type = lib.types.str;
      default = "daily";
      description = "systemd OnCalendar schedule for encrypted local-state snapshots.";
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [
      pkgs.rclone
      pkgs.restic
      personalCloudBin
      (mkShortcut "personal-cloud-setup" "setup")
      (mkShortcut "personal-cloud-restore" "restore")
      (mkShortcut "personal-cloud-backup" "backup")
      (mkShortcut "personal-cloud-status" "status")
      (mkShortcut "personal-cloud-web" "web")
    ];

    systemd.user.services.personal-cloud-mount = {
      Unit = {
        Description = "On-demand encrypted personal Google Drive (~/Cloud)";
        After = [ "network-online.target" ];
        ConditionPathExists = [
          "%h/.config/personal-cloud/enabled"
          "%h/.config/rclone/rclone.conf"
        ];
      };
      Service = {
        Type = "simple";
        ExecStart = "${mountScript}";
        ExecStop = "-/run/wrappers/bin/fusermount3 -uz ${cfg.mountPoint}";
        Restart = "on-failure";
        RestartSec = "10s";
      };
      Install.WantedBy = [ "default.target" ];
    };

    systemd.user.services.personal-cloud-backup = {
      Unit = {
        Description = "Encrypted daily restic backup of small personal local state";
        After = [ "network-online.target" ];
        ConditionPathExists = [
          "%h/.config/personal-cloud/enabled"
          "%h/.config/rclone/rclone.conf"
          "%h/.config/personal-cloud/restic-password"
        ];
      };
      Service = {
        Type = "oneshot";
        ExecStart = "${personalCloudBin}/bin/personal-cloud backup run";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    systemd.user.timers.personal-cloud-backup = {
      Unit.Description = "Daily encrypted backup of small personal local state";
      Timer = {
        OnCalendar = cfg.backupCalendar;
        Persistent = true;
        RandomizedDelaySec = "30m";
        Unit = "personal-cloud-backup.service";
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
