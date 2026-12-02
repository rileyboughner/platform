# Weave now-playing notifications -- workstation-only (desktop + laptop).
# Runs scripts/weave-notify, which polls Vivaldi over MPRIS (playerctl)
# and sends a desktop notification whenever the Weave song switches.
# Weave is the only thing played in Vivaldi, so the Vivaldi MPRIS
# session IS Weave in practice; the script only fires on an actual
# track change while playing.
{ pkgs, ... }:
let
  watch = pkgs.runCommand "weave-notify" { } ''
    install -Dm755 ${../../scripts/weave-notify} $out/bin/weave-notify
  '';
in
{
  systemd.user.services.weave-notify = {
    description = "Weave now-playing notifications";
    after = [ "graphical-session.target" "network-online.target" ];
    wantedBy = [ "default.target" ];
    serviceConfig = {
      # systemd user services start with a minimal PATH that lacks even
      # bash, so run through a shell that sources /etc/profile first to
      # get the login PATH (where playerctl and notify-send live) -- the
      # same pattern as theme-sync-watch. DBUS_SESSION_BUS_ADDRESS is
      # already in the user manager environment, so notify-send reaches
      # mako.
      ExecStart = "${pkgs.bash}/bin/bash -c 'source /etc/profile; exec ${watch}/bin/weave-notify'";
      Restart = "always";
      RestartSec = 5;
    };
  };
}
