{ pkgs, ... }:

{
  security.sudo.extraRules = [
    {
      users = [ "xia" ];
      commands = [
        {
          command = "/run/current-system/sw/bin/waydroid shell wm size *";
          options = [ "NOPASSWD" ];
        }
        {
          command = "/run/current-system/sw/bin/waydroid shell wm density reset";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];

  systemd.services.lg-gram-audio = {
    description = "LG Gram internal speaker amp init";
    wantedBy = [ "multi-user.target" ];
    after = [ "sound.target" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.bash}/bin/bash ${./lg-gram-audio.sh}";
      RemainAfterExit = true;
    };
  };

  # Don't load ucsi_acpi, the driver that asks the firmware about USB-C ports
  # (2026-11-04).
  #
  # On this Gram (16T90SP, BIOS 16T90SPF08) the firmware stops answering it:
  # from 2026-11-03 the kernel logged GET_CONNECTOR_STATUS failed (-110/-95),
  # UCSI_GET_PDOS failed and "failed to register partner alt modes" every
  # 5-40 s on con2 (the PD charger), about 1,200 times over three boots, with
  # none on 11-01 and 11-02. The port's kworker sat in D state for over an
  # hour, with the EC query and i915 flip workers stuck beside it: IO
  # pressure sat at ~20% with no disk IO, and the desktop froze and stuttered.
  # The kernel's LG Gram UCSI quirk only matches the "LG gram PC" family; this
  # machine reports "gram360", and the driver has no module option for it.
  #
  # What it costs: /sys/class/typec and the two ucsi-source-psy power-supply
  # entries go away, so the OS no longer sees the charger's PD wattage or
  # what is plugged into the USB-C ports. Charging (AC0/BAT0 come from ACPI,
  # not UCSI), USB data and Thunderbolt keep working. The OS does not drive
  # the Type-C mux here (intel_pmc_mux is not loaded), so DisplayPort over
  # USB-C should keep working too; check it the next time a USB-C monitor is
  # plugged in.
  #
  # Undo: delete this line and rebuild, or for one boot only run
  # `sudo modprobe ucsi_acpi`. Worth retrying after a BIOS update from LG.
  boot.blacklistedKernelModules = [ "ucsi_acpi" ];

  # Keep Meteor Lake Thunderbolt 4 / USB4 host controllers and their PCIe root
  # ports out of D3cold runtime suspend (2026-12-03).
  #
  # With ucsi_acpi blacklisted (above), the two USB-C ports' controllers
  # (00:0d.0 xHCI, 00:0d.2/00:0d.3 TB4 NHI #0/#1, 00:07.0/00:07.2 TB4 PCIe
  # root ports) drop into D3cold when idle and can fail to wake on hotplug,
  # leaving a port dead. Keeping them in D0 costs minimal idle power and avoids
  # D3cold wakeup wedges.
  services.udev.extraRules = ''
    ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x7ec0", ATTR{power/control}="on"
    ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x7ec2", ATTR{power/control}="on"
    ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x7ec3", ATTR{power/control}="on"
    ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x7ec4", ATTR{power/control}="on"
    ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x7ec6", ATTR{power/control}="on"
  '';

  hardware.firmware = [ pkgs.sof-firmware ];

  environment.systemPackages = with pkgs; [
    alsa-tools
    input-remapper
    wvkbd
    squeekboard
    iio-hyprland
  ];

  hardware.sensor.iio.enable = true;

  services.input-remapper = {
    enable = true;
    enableUdevRules = true;
  };

  security.polkit.enable = true;

  i18n.inputMethod = {
    enable = true;
    type = "fcitx5";
    fcitx5.addons = with pkgs; [
      fcitx5-gtk
      fcitx5-lua
    ];
  };

  environment.sessionVariables = {
    QT_IM_MODULE = "fcitx";
    GTK_IM_MODULE = "fcitx";
    XMODIFIERS = "@im=fcitx";
    SDL_IM_MODULE = "fcitx";
    GLFW_IM_MODULE = "ibus";
    NIXOS_OZONE_WL = "1";
    ELECTRON_OZONE_PLATFORM_HINT = "auto";
  };
}
