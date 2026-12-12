{ config, lib, pkgs, inputs, osConfig, ... }:

{
  # Both halves of the user environment. XiaServer imports only ../../home/term;
  # the desktop tree is not a flag any more, it is this line.
  imports = [
    ../../home/term
    ../../home/desktop
    inputs.graphide-tools.homeManagerModules.accounts
    inputs.graphide-tools.homeManagerModules.transcripts
    inputs.graphide-tools.homeManagerModules.ci-fixer
    inputs.graphide-tools.homeManagerModules.points
    inputs.graphide-tools.homeManagerModules.composal-report
  ];

  programs.home-manager.enable = true;
  home.username = "xia";
  home.homeDirectory = "/home/xia";

  # Root's nix.gc (system/default.nix) only expires system generations; it never
  # touches ~/.local/state/nix/profiles/{home-manager,profile}, where daily
  # ai-cli-autoupdate runs piled up 900+ generations (>100 GiB of dead store).
  # mkDefault lets NixOS's inline home-manager module pass osConfig.nix.package
  # without colliding, while still setting lix for standalone `home-manager switch`.
  nix.package = lib.mkDefault pkgs.lix;
  nix.gc = {
    automatic = true;
    dates = "23:30";
    options = "--delete-older-than 7d";
  };

  programming.enable = true;
  ai.enable = false;
  ai.claudeCode.enable = true;
  ai.cursorCli.enable = true;
  ai.codex.enable = true;
  ai.autoUpdate.enable = true;
  ai.privatellm.enable = true;
  signalTodo.enable = true;

  # Off since 2026-10-05: gdev runs the official release instead
  # (~/.local/share/gdev/release), and this module's Nix-wrapped gr/gred
  # would shadow it. The settings below only matter if it is turned back on.
  graphide.enable = false;
  # The release build on PATH, not gr-dev. Since 2026-09-14 a checkout-channel
  # gr refuses the host daemon socket (monolith grug/daemonclient/channel.go),
  # so a gr-dev `gr claude` launched Claude Code with no Graphide integration
  # and every other daemon command failed the same way.
  graphide.variant = "prod";
  # Auto-update timer turned off 2026-09-17 (Dan): rebuild manually with
  # `graphide-autoupdate` instead of a 30m background timer. See the monolith's
  # nix/home-manager/graphide.nix for why the update script stays on PATH.
  graphide.autoUpdate.enable = false;
  # YC CLI (`yc`) plus local ACP bridges (`yc-acp`, `qm-acp`) merged into
  # T3 Code's ~/.t3/userdata/settings.json. Defaults to `graphide.enable`, so
  # opt in explicitly while `graphide.enable` stays false.
  graphide.yc.enable = true;
  programs.claudeAgents.enable = true;
  # Ben's account system (monolith utilities/scripts/accounts): graphide-claude
  # and graphide-codex wrappers pick an account per new launch, and a watcher
  # keeps the 5h/7d usage the shell's Accounts panel shows. It replaces Orca's
  # and claude-swap's in-place credential swapping. The wrappers exec the real
  # vendor binaries by absolute path so nothing can loop back into them.
  services.graphide-accounts = {
    enable = true;
    claudeCommand = "${config.home.profileDirectory}/bin/claude";
    codexCommand = "${config.home.profileDirectory}/bin/codex";
  };

  # Hourly, copy Claude Code / Codex / Cursor transcripts to XiaServer's
  # never-deleting library (monolith utilities/scripts/transcripts). Offline
  # XiaServer is a quiet no-op; the next run catches up. Every session goes,
  # dot-named ones too: the scan for them re-read 3.8 GB of transcripts on
  # each run (Dan, 2026-10-14).
  services.graphide-transcripts = {
    enable = true;
    interval = "1h";
    dotNames = false;
  };

  # The CI fixer (headless Opus every 6 h when master is red) is off on this
  # laptop: it started its own daemon and took ~7 cores and 11 GB (Dan,
  # 2026-10-15). XiaServer's master-watcher owns a red master.
  services.graphide-ci-fixer.enable = false;

  # Daily at 06:30, score each founder's landed stories for the working day
  # that just ended (one Opus call, about $0.55) and publish POINTS.md plus
  # the xiaserver:8420/points/ pages (graphide-tools utilities/scripts/points).
  services.graphide-points.enable = true;

  # Daily at 06:15, gather the last day's Composal Verify runs, scans and
  # findings and our CI runs, and have Opus publish the comparison as
  # xiaserver:8420/composal-nightly (graphide-tools utilities/scripts/composal-report).
  services.graphide-composal-report.enable = true;

  # The native app's master-build timer left with the app for the
  # graphide-ide repository on 2026-10-28; that repository builds master now.

  desktop = {
    gaming.enable = true;
    telemetry.enable = true;
    workmic.enable = true;
  };

  # Personal zero-knowledge 2 TB Google Drive (~/Cloud, rclone crypt) + daily
  # encrypted restic snapshots of tiny local state (keys, Signal backups,
  # local.nix). Recovery keys live in Bitwarden (`rbw`); zero XiaServer contact.
  personalCloud.enable = true;

  home.packages = [
    pkgs.nix-output-monitor
    (pkgs.calibre.overrideAttrs
      (attrs: {
        preFixup = (
          builtins.replaceStrings
            [
              ''
                --prefix PYTHONPATH : $PYTHONPATH \
              ''
            ]
            [
              ''
                --prefix LD_LIBRARY_PATH : ${pkgs.libressl.out}/lib \
                --prefix PYTHONPATH : $PYTHONPATH \
              ''
            ]
            attrs.preFixup
        );
      }))
  ];

  programs = {
    password-store.enable = true;
    rbw.enable = true;
  };

  # The plain OpenSSH agent: it offers only keys actually loaded, so a locked
  # key is skipped rather than waited on. ~/.ssh/config's AddKeysToAgent loads
  # id_ed25519_server after its passphrase is typed once per login.
  services.ssh-agent.enable = true;
  systemd.user.sessionVariables.SSH_AUTH_SOCK = "/run/user/1000/ssh-agent";
  home.stateVersion = "23.11"; # Do not change
}
