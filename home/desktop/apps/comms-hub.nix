{ pkgs, ... }:
# Graphide Comms Hub — native Electron/Wayland desktop client (Workspace 4).
# Pins pkgs.unstable.electron + launcher + desktop entry + icon in Home Manager
# so `nix-collect-garbage` never removes the app again.
let
  electron = pkgs.unstable.electron;
  desktopDir = "/home/xia/Documents/startup/Graphide/comms-hub/packages/desktop";

  iconSvg = pkgs.writeText "comms-hub.svg" ''
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
      <rect width="512" height="512" rx="96" fill="#10151a" />
      <circle cx="152" cy="256" r="42" fill="#f0606e" />
      <circle cx="256" cy="256" r="42" fill="#f2b95a" />
      <circle cx="360" cy="256" r="42" fill="#45d6a0" />
    </svg>
  '';

  commsHubLauncher = pkgs.writeShellScriptBin "comms-hub" ''
    export ELECTRON_OZONE_PLATFORM_HINT=auto
    exec ${electron}/bin/electron \
      --ozone-platform-hint=auto \
      --enable-features=UseOzonePlatform,WaylandWindowDecorations \
      --class=comms-hub \
      --name=comms-hub \
      "${desktopDir}" "$@"
  '';

  desktopEntry = pkgs.makeDesktopItem {
    name = "comms-hub";
    desktopName = "Comms Hub";
    genericName = "Unified Messaging & Calendar";
    comment = "Graphide Comms Hub desktop client with native alarm ringing";
    exec = "${commsHubLauncher}/bin/comms-hub %U";
    icon = "comms-hub";
    terminal = false;
    categories = [ "Network" "Chat" "Email" ];
    startupWMClass = "comms-hub";
  };

  iconPkg = pkgs.runCommand "comms-hub-icon" { } ''
    install -Dm444 ${iconSvg} $out/share/icons/hicolor/scalable/apps/comms-hub.svg
  '';
in
{
  home.packages = [
    commsHubLauncher
    desktopEntry
    iconPkg
  ];
}
