{ config, lib, pkgs, ... }:
# T3 Code — desktop GUI for coding agents (Codex, Claude Code) by
# pingdotgg (github:pingdotgg/t3code). Not in nixpkgs; upstream ships an
# Electron AppImage, so wrap it with appimageTools like paseo.nix.
#
# The AppImage URL has no version in it, but the release tag does, so the
# hash stays pinned. The hash was checked against the sha512 in the
# release's latest-linux.yml. To update: bump `version`, set hash to
# lib.fakeHash, rebuild, and paste the hash Nix prints.
let
  pname = "t3code";
  version = "0.1.15-fork.17";

  src = pkgs.fetchurl {
    url = "https://github.com/Daniel-McGeeMarin/t3code/releases/download/v${version}/T3-Code-x86_64.AppImage";
    hash = "sha256-9fnadvfaeW7350F9uQoJztfeEIyKRYnne+eVjBESwis=";
  };

  contents = pkgs.appimageTools.extract { inherit pname version src; };

  t3code = pkgs.appimageTools.wrapType2 {
    inherit pname version src;

    # Upstream Electron AppImages ignore NIXOS_OZONE_WL=1 and default to X11
    # (Xwayland) unless ELECTRON_OZONE_PLATFORM_HINT is set. Set it inside the
    # FHS profile so T3 Code runs native Wayland on Hyprland immediately without
    # requiring a session re-login.
    profile = ''
      export ELECTRON_OZONE_PLATFORM_HINT="''${ELECTRON_OZONE_PLATFORM_HINT:-auto}"
    '';

    extraPkgs = p: with p; [
      libsecret          # keyring access for stored credentials
      libnotify
      at-spi2-core
      git                # the app runs git on your repos
    ];

    # electron-builder names the .desktop file after the executable, which
    # upstream doesn't document, so take whichever one the AppImage has.
    extraInstallCommands = ''
      desktop=$(echo ${contents}/*.desktop)
      install -Dm444 "$desktop" $out/share/applications/${pname}.desktop
      substituteInPlace $out/share/applications/${pname}.desktop \
        --replace-fail 'Exec=AppRun' 'Exec=${pname}'
      if [ -d ${contents}/usr/share/icons ]; then
        cp -r ${contents}/usr/share/icons $out/share/
      fi
    '';

    meta = {
      description = "Minimal web GUI for coding agents";
      homepage = "https://github.com/pingdotgg/t3code";
      platforms = [ "x86_64-linux" ];
      mainProgram = pname;
    };
  };
in
{
  config = {
    home.packages = [ t3code ];
  };
}
