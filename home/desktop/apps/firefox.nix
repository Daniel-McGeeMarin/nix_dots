{ config, lib, pkgs, inputs, ... }:
let
  potatofox = pkgs.fetchFromGitea {
    domain = "codeberg.org";
    owner  = "da157";
    repo   = "PotatoFox";
    rev    = "80e926aeb20f61a927ec0be7a73835d5533227eb";
    hash   = "sha256-WkUJytR6zPmq0vMCMlaEf3J8UM9XkY0IJa2Jn5OrO48=";
  };

in
{
  config = {

    programs.firefox = {
      enable = true;

      policies = {
        DisableTelemetry = true;
        DisableFirefoxStudies = true;
        DontCheckDefaultBrowser = true;
        DisablePocket = true;
        DisableFirefoxAccounts = false;
        PasswordManagerEnabled = false;
        ExtensionSettings = with builtins;
          let extension = shortId: uuid: {
            name = uuid;
            value = {
              install_url = "https://addons.mozilla.org/en-US/firefox/downloads/latest/${shortId}/latest.xpi";
              installation_mode = "force_installed";
            };
          };
          in listToAttrs [
            # ==========================================================================
            # WARNING: uBlock Origin BREAKS OnlyOffice inside OCIS (cloud.mcgeedan.com).
            # Symptom: editor UI shell renders in the iframe but no document ever loads,
            # no /doc/{key}/c/ Socket.IO request is ever attempted from the browser, and
            # DevTools console shows "starting iframe protection loop" from content.js.
            # Confirmed 2026-07-14: works in incognito (extensions off), fails in normal
            # session even after full CSP + SSE keepalive fix on the server side. If
            # OnlyOffice ever silently fails to open a document, DISABLE UBLOCK ON
            # cloud.mcgeedan.com AND office.mcgeedan.com FIRST before spending hours in
            # server logs. Trusted-site whitelist in the uBlock dashboard is the fix.
            # ==========================================================================
            (extension "ublock-origin"              "uBlock0@raymondhill.net")
            (extension "bitwarden-password-manager" "{446900e4-71c2-419f-a6a7-df9c091e268b}")
            (extension "video-downloadhelper"       "{b9db16a4-6edc-47ec-a1f4-b86292ed211d}")
            (extension "libredirect"                "7esoorv3@alefvanoon.anonaddy.me")
            (extension "aw-watcher-web"             "{ef87d84c-2127-493f-b952-5b4e744245bc}")
          ] // {
            # Dropped 2026-10-26: CaelestiaFox themed the browser and pages
            # from the shell's colour scheme, through Dark Reader. Blocked, not
            # just left out, so Firefox uninstalls the copies it already has.
            "caelestiafox@caelestia.org".installation_mode = "blocked";
            "addon@darkreader.org".installation_mode = "blocked";
            # Dropped 2026-11-28: blocked so Firefox uninstalls the existing copy.
            "tridactyl.vim@cmcaine.co.uk".installation_mode = "blocked";
          };
      };

      profiles.default = {
        isDefault = true;

        settings = {
          # ── Chrome transparency (sidebar/topbar via PotatoFox) ─────────────────
          "toolkit.legacyUserProfileCustomizations.stylesheets" = true;
          "gfx.webrender.all"                                   = true;
          "layers.acceleration.force-enabled"                   = true;

          # ── Privacy ────────────────────────────────────────────────────────────
          "browser.contentblocking.category"                                      = "strict";
          "network.dns.disablePrefetch"                                           = true;
          "network.http.referer.disallowCrossSiteRelaxingDefault.top_navigation" = true;
          "network.http.speculative-parallel-limit"                               = 0;
          "network.lna.blocking"                                                  = true;

          # ── DNS over HTTPS (Cloudflare) ────────────────────────────────────────
          "doh-rollout.mode"         = 2;
          "doh-rollout.self-enabled" = true;
          "doh-rollout.uri"          = "https://mozilla.cloudflare-dns.com/dns-query";

          # ── Downloads ──────────────────────────────────────────────────────────
          "browser.download.dir"        = "${config.home.homeDirectory}/Downloads/browserDownloads";
          "browser.download.folderList" = 2;

          # ── Tab / session behaviour ────────────────────────────────────────────
          "browser.tabs.loadInBackground" = false;

          # ── UI ────────────────────────────────────────────────────────────────
          "browser.aboutConfig.showWarning" = false;
          "devtools.chrome.enabled"         = true;

          # ── PotatoFox required ─────────────────────────────────────────────────
          "svg.context-properties.content.enabled"    = true;
          "layout.css.has-selector.enabled"           = true;
          "browser.urlbar.suggest.calculator"         = true;
          "browser.urlbar.unitConversion.enabled"     = true;
          "browser.urlbar.trimHttps"                  = true;
          "browser.urlbar.trimURLs"                   = true;
          "widget.gtk.rounded-bottom-corners.enabled" = true;
          "browser.compactmode.show"                  = true;
          "widget.gtk.ignore-bogus-leave-notify"      = 1;
          "browser.uidensity"                         = 1;
          "uc.tweak.translucency"                     = true;
          # Opaque page area: with this on, any page that leaves its own
          # background unset (Google Calendar booking pages, many others)
          # shows the dark window through it, so its dark text goes unreadable.
          "browser.tabs.allow_transparent_browser"    = false;
        };

        search = {
          default = "brave";
          force   = true;
          engines = {
            "brave" = {
              urls = [{ template = "https://search.brave.com/search"; params = [{ name = "q"; value = "{searchTerms}"; }]; }];
              definedAliases = [ "!br" ];
              iconUpdateURL   = "https://brave.com/favicon.ico";
              updateInterval  = 7 * 24 * 60 * 60 * 1000;
            };
          };
        };

        userChrome = ''
          @import url("pf/userChrome.css");

          /*
           * PotatoFox on Linux sets --uc-bg-opaque = ActiveCaption, which is
           * transparent under Hyprland.  Override to use the theme's
           * --lwt-accent-color with an opaque fallback.
           */
          :root {
              --uc-bg-opaque: var(
                  --lwt-accent-color,
                  light-dark(rgb(239, 239, 242), rgb(27, 26, 32))
              ) !important;

              --uc-bg-translucency: color-mix(
                  in oklab,
                  var(--uc-bg-opaque) 80%,
                  transparent
              ) !important;
          }

          .titlebar-buttonbox-container {
              display: none !important;
          }

          .tabbrowser-tab[pending] {
              filter: grayscale(1);
              opacity: 0.5;
          }
        '';

        userContent = ''
          @import url("pf/userContent.css");
        '';
      };
    };

    home.file.".mozilla/firefox/default/chrome/pf" = {
      source = "${potatofox}/chrome";
      recursive = true;
    };

    home.packages = [
      (pkgs.writeShellScriptBin "nixffext" ''
        wl-copy "(extension \"$(printf "$1" | awk -F '/' '{printf $7 }')\" \"$(curl -s "$1" | tr ',' '\n' | grep byGUID | tail -n 1 | awk -F '"' '{printf $4}')\")" && notify-send "ext copied"
      '')
    ];
  };
}
