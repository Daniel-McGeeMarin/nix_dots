{ ... }:

# Wi-Fi on the Gram's Intel AX211 (iwlwifi). NetworkManager is the brain --
# nmcli, the shells' Wi-Fi items and wlctl (SUPER+N) all talk to it -- with
# NM's default wpa_supplicant underneath. Three things:
#
# 1. A country code. With none set the card runs in the "00" world domain,
#    where 6 GHz is off-limits for starting a connection. Routers that
#    advertise one SSID on 2.4/5/6 GHz then pull wpa_supplicant onto the 6 GHz
#    radio, auth fails (CONN_FAILED at 6455 MHz), and it loops across bands for
#    minutes. That was the "wifi is terrible" in the journal.
#
# 2. wpa_supplicant, not iwd. From 2026-09 to 11-11 this ran on iwd (once
#    thought better at roaming). NM's own docs call its iwd backend
#    experimental, and it was the source of the drops: iwd roamed between the
#    home router's three radios on its own, 7 of 27 roams 11-03..11-10 ended
#    disconnected (auth timeout, status 53 "invalid PMKID", status 1), NM then
#    counted a failed activation and blocked auto-connect for minutes
#    (11-10 21:58 -> 22:05 PT offline). With two deciders it also saved a
#    fresh "<SSID> 1" copy of a profile when an attempt failed, and NM saw
#    made-up BSSIDs, so it could not pin or pick a radio. wpa_supplicant
#    skips a radio that refuses it and tries the next within seconds, like a
#    phone does.
#
# 3. No Wi-Fi power saving & disable 802.11ax (Wi-Fi 6 / 6E):
#    iwlwifi drops and stalls with power saving on (16 "disassociated due to
#    inactivity" drops 2026-09-25..10-01). NM's powersave only covers the link,
#    so iwlmvm power_scheme=1 keeps the firmware awake (CAM) and iwlwifi
#    power_save=0 locks driver power saving off.
#
#    Even with power_scheme=1 active, the AX211 (ma-b0-gf-a0-89.ucode on 6.12)
#    still crashed 36 times in 7 days (2026-11-26..12-01, "Microcode SW error"
#    0x000010BA | ADVANCED_SYSASSERT) plus 31/day "Unhandled alg: 0x707" errors,
#    and wpa_supplicant kept disconnecting from healthy 5 GHz (-66 dBm) to chase
#    the Xfinity gateway's weak 27% 6 GHz radio (84 auth tries, 17 blackouts of
#    10-34s on 2026-12-01 alone). Because 6 GHz requires 802.11ax (HE),
#    `disable_11ax=1` permanently disables 6 GHz across ALL routers everywhere
#    and eliminates the AX211 11ax/WPA3 firmware crashes while keeping 5 GHz on
#    802.11ac (up to 866 Mbps).
#
# The home profile itself (one copy, priority 100, autoconnect-retries 0,
# pinned to 5 GHz via `802-11-wireless.band a` and `bssid 4E:D7:4A:A6:FE:1A`
# to stop 5<->2.4 GHz WNM band-steering and 30s bgscan jitter) lives in NM's
# saved profiles, not here.
{
  boot.extraModprobeConfig = ''
    options cfg80211 ieee80211_regdom=US
    options iwlwifi disable_11ax=1 power_save=0
    options iwlmvm power_scheme=1
  '';
  hardware.wirelessRegulatoryDatabase = true;

  networking.networkmanager.wifi = {
    backend = "wpa_supplicant";
    powersave = false;
  };
}
