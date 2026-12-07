{ config, pkgs, hosts, username, ... }:
{

  fileSystems."/home/${username}/.vault" = {
    device = "${hosts.server.tailnetName}:/mnt/tank/files/obsidian";
    fsType = "nfs";
    options = [ "rw" "_netdev" "x-systemd.automount" "noauto" "nofail" "vers=4" ];
  };

  fileSystems."/home/${username}/Documents" = {
    device = "${hosts.server.tailnetName}:/mnt/tank/files/Documents";
    fsType = "nfs";
    options = [ "rw" "_netdev" "x-systemd.automount" "noauto" "nofail" "vers=4" ];
  };

  # Top-level mountpoint: nesting this automount inside the Documents NFS mount
  # creates a systemd ordering cycle at boot and systemd kills the automount job.
  # ~/Documents/Torrents is a symlink on the share pointing here.
  fileSystems."/home/${username}/Torrents" = {
    device = "${hosts.server.tailnetName}:/mnt/tank/media/torrents/manual";
    fsType = "nfs";
    options = [ "rw" "_netdev" "x-systemd.automount" "noauto" "nofail" "vers=4" ];
  };

  environment.systemPackages = with pkgs; [
    nfs-utils
  ];

}
