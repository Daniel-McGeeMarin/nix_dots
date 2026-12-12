{
  description = "Nixos config flake";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-25.11";
    home-manager = {
      url = "github:nix-community/home-manager/release-25.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nixpkgs-unstable.url = "github:nixos/nixpkgs/nixos-unstable";
    nix-flatpak = {
      url = "github:gmodena/nix-flatpak";
    };
    caelestia-shell = {
      # Pinned to a release tag, and deliberately NOT following
      # nixpkgs-unstable. It used to follow, and ai-cli-autoupdate re-pins
      # nixpkgs-unstable daily (to keep claude-code/codex current), so every
      # tick changed caelestia's inputs and nix recompiled quickshell and the
      # shell (C++/Qt, ~10+ min at full CPU) for no benefit. With its own
      # nixpkgs it rebuilds only when this tag is bumped by hand.
      # Releases land roughly every 3 weeks; bump with
      #   nix flake lock --override-input caelestia-shell github:caelestia-dots/shell/vX.Y.Z
      url = "github:caelestia-dots/shell/v2.5.0";
    };

    nixvim = {
      url = "github:nix-community/nixvim/nixos-25.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    agenix = {
      url = "github:ryantm/agenix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # Hello, electron was pinned manually because there was no build when you
    # used it before, remember to unpin eventually if things are not working there.
    # nixpkgs@03c7292 (2026-06-24) has a Hydra cache miss for electron-41.7.2.
    # This commit (2026-06-09) has electron-41.7.1 which IS cached.
    # To unpin: remove this input, remove overlay-electron-pin, run nix flake lock.
    nixpkgs-electron-pin.url = "github:NixOS/nixpkgs/8a6fd288ce1b6f52fa0038397f36608f64743d5a";

    graphide = {
      # git+ssh, not `github:`: the repo is private and the GitHub *API*
      # fetcher `github:` uses needs an access token in nix.conf, which this
      # machine deliberately does not have. SSH reuses the key git already
      # authenticates with. Still a GitHub-hosted, revision-locked input --
      # NOT the local ~/Documents/startup/Graphide/monolith checkout, whose
      # branch state changes constantly and isn't what should end up
      # installed system-wide.
      url = "git+ssh://git@github.com/graphideHQ/monolith";
      # Deliberately NO inputs.nixpkgs.follows. graphide keeps its own tested
      # nixpkgs pin independent of this flake's, so the installed gr/grat/gred
      # is exactly what graphide's own dev shell and CI built and tested.
    };

    # The founders' home-manager modules (graphide, points, composal-report,
    # quickshell, ...) and the internal tools they run. They left the monolith
    # for GraphideHQ/graphide-tools on 2026-10-29. Update it on its own:
    # nix flake update graphide-tools.
    graphide-tools.url = "git+ssh://git@github.com/GraphideHQ/graphide-tools";

    # Wispr Flow for Linux (unofficial port) -- see home/desktop/apps/wispr-flow.nix.
    # Deliberately NO inputs.nixpkgs.follows: it builds against its own
    # nixpkgs-unstable pin (Electron 42), and following ours would put it on
    # the daily nixpkgs-unstable re-pin and rebuild it every day.
    wispr-flow.url = "github:wispr-flow-linux/wispr-flow-linux";
  };

  outputs = { self, nixpkgs, home-manager, nixpkgs-unstable, caelestia-shell, nixvim, ... }@inputs:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      secrets = import (builtins.getEnv "HOME" + "/nixos/local.nix");

      overlay-unstable = final: prev: {
        unstable = nixpkgs-unstable.legacyPackages.${system};
      };
      overlay-unfree = final: prev: {
        unfree = import nixpkgs {
          inherit system;
          config.allowUnfree = true;
        };
      };
      # nixpkgs lags Claude Code's own releases by days (2026-11-09: nixpkgs
      # had 2.1.318, Fable 5.2 needs 2.1.321). claude-code.manifest.json pins
      # a release straight from Anthropic's download server; whichever of it
      # and nixpkgs-unstable is newer wins, so ai-cli-autoupdate takes over
      # again once nixpkgs catches up. Bump it with
      #   v=$(curl -fsSL https://downloads.claude.ai/claude-code-releases/latest)
      #   curl -fsSL https://downloads.claude.ai/claude-code-releases/$v/manifest.zst.json \
      #     -o home/term/modules/claude-code.manifest.json
      claudeCodeManifest = nixpkgs.lib.importJSON ./home/term/modules/claude-code.manifest.json;
      newestClaudeCode = pkg:
        if nixpkgs.lib.versionOlder pkg.version claudeCodeManifest.version
        then pkg.override { manifest = claudeCodeManifest; }
        else pkg;
      # nixpkgs also lags Codex CLI releases by days (2026-12-11: nixpkgs had
      # 0.174.0, GPT-6.3 Astra landed in 0.177.3). Use OpenAI's official static
      # musl binaries whenever this pin is newer than nixpkgs-unstable, so
      # ai-cli-autoupdate takes over again once nixpkgs catches up.
      codexPinVersion = "0.177.3";
      codexPrebuilt = pkgs.stdenvNoCC.mkDerivation {
        pname = "codex";
        version = codexPinVersion;
        src = pkgs.fetchurl {
          url = "https://github.com/openai/codex/releases/download/rust-v${codexPinVersion}/codex-x86_64-unknown-linux-musl.tar.gz";
          hash = "sha256-vZg/KgUlzvc2KH6G7Mx0G1GGclLuqJHswpZ61sg+GRo=";
        };
        codeModeHostSrc = pkgs.fetchurl {
          url = "https://github.com/openai/codex/releases/download/rust-v${codexPinVersion}/codex-code-mode-host-x86_64-unknown-linux-musl.tar.gz";
          hash = "sha256-86BtbLsJN5anuwXk/Vv0mDD09PfBrRNwvz1qGRMlEs4=";
        };
        dontUnpack = true;
        installPhase = ''
          mkdir -p $out/bin
          tar -xzf $src -C $out/bin
          mv $out/bin/codex-x86_64-unknown-linux-musl $out/bin/codex
          tar -xzf $codeModeHostSrc -C $out/bin
          mv $out/bin/codex-code-mode-host-x86_64-unknown-linux-musl $out/bin/codex-code-mode-host
          chmod +x $out/bin/codex $out/bin/codex-code-mode-host
        '';
        meta.mainProgram = "codex";
      };
      newestCodex = pkg:
        if nixpkgs.lib.versionOlder pkg.version codexPinVersion
        then codexPrebuilt
        else pkg;
      overlay-unstable-unfree = final: prev: {
        unstable = prev.unstable // {
          codex = newestCodex prev.unstable.codex;
          unfree =
            let
              unfree = import nixpkgs-unstable {
                inherit system;
                config.allowUnfree = true;
              };
            in
            unfree // { claude-code = newestClaudeCode unfree.claude-code; };
        };
      };
      # See nixpkgs-electron-pin input above for explanation.
      overlay-electron-pin = final: prev: {
        electron_41 = inputs.nixpkgs-electron-pin.legacyPackages.${system}.electron_41;
      };
      # The hackerboard: `nix run .#dashboard` from anywhere in this repo.
      # `pkgs.lix` to match `nix.package` on both hosts -- see dashboard.nix.
      dashboard = import ./dashboard.nix { inherit pkgs; nix = pkgs.lix; };
    in
    rec {
      packages.${system}.dashboard = dashboard;
      apps.${system}.dashboard = { type = "app"; program = "${dashboard}/bin/dashboard"; };

      nixosConfigurations.XiaNix = nixpkgs.lib.nixosSystem rec {
        specialArgs = { inherit inputs secrets; };
        modules = [
          ({ config, pkgs, ... }: {
            # added just for illogical dots
            nixpkgs.config.allowUnfree = true;


            nixpkgs.overlays = [
              overlay-unfree
              overlay-unstable
              overlay-unstable-unfree
              overlay-electron-pin
            ];
          })
          inputs.agenix.nixosModules.default
          ./hosts/XiaNix/configuration.nix
        ];
      };
      homeConfigurations.XiaNix = home-manager.lib.homeManagerConfiguration {
        extraSpecialArgs = { inherit inputs secrets; flakeAttr = "XiaNix"; };
        inherit pkgs;
        modules = [
          ({ config, pkgs, ... }: {
            nixpkgs.config.allowUnfree = true;
            nixpkgs.overlays = [ overlay-unfree overlay-unstable overlay-unstable-unfree overlay-electron-pin ];
          })
          ./hosts/XiaNix/home.nix
        ];
      };
      nixosConfigurations.XiaServer = nixpkgs.lib.nixosSystem rec {
        specialArgs = { inherit inputs secrets; };
        modules = [
          ({ config, pkgs, ... }: { nixpkgs.overlays = [ overlay-unfree overlay-unstable overlay-unstable-unfree overlay-electron-pin ]; })
          inputs.agenix.nixosModules.default
          ./hosts/XiaServer/configuration.nix
        ];
      };
      homeConfigurations.XiaServer = home-manager.lib.homeManagerConfiguration {
        extraSpecialArgs = { inherit inputs secrets; flakeAttr = "XiaServer"; };
        inherit pkgs;
        modules = [
          ({ config, pkgs, ... }: {
            nixpkgs.config.allowUnfree = true;
            nixpkgs.overlays = [ overlay-unfree overlay-unstable overlay-unstable-unfree overlay-electron-pin ];
          })
          ./hosts/XiaServer/home.nix
        ];
      };
    };
}
