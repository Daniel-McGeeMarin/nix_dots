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
# 3. No Wi-Fi power saving: iwlwifi drops and stalls with it on (16
#    "disassociated due to inactivity" drops 2026-09-25..10-01). NM's
#    powersave only covers the link; the card's own firmware still ran its
#    "balanced" scheme (iwlmvm power_scheme=2), and the firmware crashed or
#    hung under it: "Microcode SW error" 11-14 08:21 and 13:32 PT, "Queue 1
#    is stuck" 11-15 17:04 PT, "Tx queue alloc failed" 11-11 and 11-15.
#    power_scheme=1 keeps the card always awake (CAM): a little battery for
#    a card that stays up. If the firmware still crashes, the next step is
#    `options iwlwifi disable_11ax=1` (stable but slower).
#
# The home profile itself (one copy, priority 100, autoconnect-retries 0 so
# NM never stops retrying) lives in NM's saved profiles, not here.
{
  boot.extraModprobeConfig = ''
    options cfg80211 ieee80211_regdom=US
    options iwlmvm power_scheme=1
  '';
  hardware.wirelessRegulatoryDatabase = true;

  networking.networkmanager.wifi = {
    backend = "wpa_supplicant";
    powersave = false;
  };
}
