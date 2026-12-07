{ config, lib, pkgs, username, ... }: 
let
 standardUser = username;
in
{
  hardware.bluetooth.enable = true;
  hardware.bluetooth.powerOnBoot = true;
  networking.networkmanager.enable = true;
  # network-online.target must mean wifi is actually connected: the NFS
  # automounts and Home Manager activation (which stats ~/Classes on the
  # NFS vault) depend on it. Without wait-online, a switch that restarts
  # NetworkManager deadlocks: NM is stopped, HM activation hangs stat-ing
  # NFS paths, and the switch never reaches NM restart (2026-12-07).
  systemd.services.NetworkManager-wait-online = {
    enable = true;
    # nm-online -s (startup-complete) never returns here: bridge-br0 sits in
    # "connecting" forever, so NM never reports startup-complete and the
    # unit times out (switch exits 4). Plain online check is what
    # network-online.target needs: a real connection (wifi) activated.
    serviceConfig.ExecStart = lib.mkForce [ "" "${pkgs.networkmanager}/bin/nm-online -t 60" ];
  };

  # Order Home Manager activation after real connectivity (NM + tailscale,
  # since the NFS server is reached over the tailnet) so its link checks
  # never run against a dead network during a switch.
  systemd.services."home-manager-${standardUser}" = {
    after = [ "NetworkManager.service" "tailscaled.service" "network-online.target" ];
    wants = [ "NetworkManager.service" "network-online.target" ];
  };

  environment.systemPackages = with pkgs; [
    wireguard-tools
    bluetuith
  ];

  users.users.${standardUser}.extraGroups = [ "networkManager" ];

  # Let this user toggle WireGuard tunnels from the Quickshell bar without a
  # password prompt each time, scoped to only wg-quick up/down (no other root access)
  security.sudo.extraRules = [
    {
      users = [ standardUser ];
      commands = [
        {
          command = "/run/current-system/sw/bin/wg-quick up *";
          options = [ "NOPASSWD" ];
        }
        {
          command = "/run/current-system/sw/bin/wg-quick down *";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
