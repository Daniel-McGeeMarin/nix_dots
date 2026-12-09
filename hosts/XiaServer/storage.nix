{ ... }:
{
  boot.supportedFilesystems = [ "zfs" ];
  boot.zfs.extraPools = [ "data" ];
  boot.zfs.requestEncryptionCredentials = true;

  # Prevent Samsung 970 EVO Plus (data ZFS pool NVMe) from entering broken APST
  # power states under sustained write load (caused CSTS=0x3 PCIe dropout on Linux 6.18).
  boot.kernelParams = [ "nvme_core.default_ps_max_latency_us=0" ];

  systemd.tmpfiles.rules = [
    "d /srv/data              0755 root root"
    "d /srv/data/authelia     0750 authelia-main authelia-main"
    "d /srv/data/homarr       0750 root root"
    "d /srv/data/ghost-public 0750 root root"
    "d /srv/data/ghost-private 0750 root root"
    "d /srv/data/site-api     0750 root root"
    "d /srv/www               0755 root root"
  ];
}
