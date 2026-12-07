{ pkgs, config, lib, inputs, username, ... }:

{
  imports = [
    ./programs.nix
  ];

  programs.hyprland.enable = true;

  # ydotool: uinput-based synthetic input for the autoclicker
  # (scripts/autoclick). Runs ydotoold as a system service with its
  # socket group-owned by "ydotool"; the user must be in that group.
  programs.ydotool.enable = true;
  users.users.${username}.extraGroups = [ "ydotool" ];

  services.greetd = {
    enable = true;
    settings.default_session = {
      command = "${config.programs.hyprland.package}/bin/start-hyprland";
      user = username;
    };
  };

  environment.sessionVariables = {
    HYPRSHOT_DIR  = "$HOME/Pictures/Screenshots";
    QT_QPA_PLATFORMTHEME = "qt6ct";
  } // lib.optionalAttrs (lib.elem "nvidia" config.services.xserver.videoDrivers) {
    # Hyprland (wlroots) needs these for Xwayland GLX/glamor + GBM buffer
    # sharing to work with the proprietary NVIDIA driver. Without them,
    # Xwayland clients (e.g. Steam) fail GLX visual selection or crash in
    # Vulkan WSI/present code, and DMA-BUF sharing falls back to slow SHM.
    GBM_BACKEND = "nvidia-drm";
    __GLX_VENDOR_LIBRARY_NAME = "nvidia";
    __NV_DISABLE_EXPLICIT_SYNC = "1";
    WLR_NO_HARDWARE_CURSORS = "1";
  };

  fonts.packages = with pkgs; [
    nerd-fonts.noto
    nerd-fonts.jetbrains-mono
  ];

  environment.systemPackages = with pkgs; [

    (pkgs.runCommand "random-wallpaper" { } ''
      install -Dm755 ${../../scripts/random-wallpaper} $out/bin/random-wallpaper
    '')

    (pkgs.runCommand "set-wallpaper" { } ''
      install -Dm755 ${../../scripts/set-wallpaper} $out/bin/set-wallpaper
    '')

    (pkgs.runCommand "restore-wallpaper" { } ''
      install -Dm755 ${../../scripts/restore-wallpaper} $out/bin/restore-wallpaper
    '')

    (pkgs.runCommand "theme-set" { } ''
      install -Dm755 ${../../scripts/theme-set} $out/bin/theme-set
    '')

    (pkgs.runCommand "theme-auto" { } ''
      install -Dm755 ${../../scripts/theme-auto} $out/bin/theme-auto
    '')

    (pkgs.runCommand "restore-theme" { } ''
      install -Dm755 ${../../scripts/restore-theme} $out/bin/restore-theme
    '')

    (pkgs.runCommand "wallpaper-recolor" { } ''
      install -Dm755 ${../../scripts/wallpaper-recolor} $out/bin/wallpaper-recolor
    '')

    (pkgs.runCommand "ha-lights" { } ''
      install -Dm755 ${../../scripts/ha-lights} $out/bin/ha-lights
    '')

    (pkgs.runCommand "todoist-tasks" { } ''
      install -Dm755 ${../../scripts/todoist-tasks} $out/bin/todoist-tasks
    '')

    (pkgs.runCommand "calendar-events" { } ''
      install -Dm755 ${../../scripts/calendar-events} $out/bin/calendar-events
    '')

    (pkgs.runCommand "nextcloud-tasks" { } ''
      install -Dm755 ${../../scripts/nextcloud-tasks} $out/bin/nextcloud-tasks
    '')

    (pkgs.runCommand "corners-toggle" { } ''
      install -Dm755 ${../../scripts/corners-toggle} $out/bin/corners-toggle
    '')

    (pkgs.runCommand "animations-toggle" { } ''
      install -Dm755 ${../../scripts/animations-toggle} $out/bin/animations-toggle
    '')

    (pkgs.runCommand "kdeconnect-sms-dbus" { } ''
      install -Dm755 ${../../scripts/kdeconnect-sms-dbus} $out/bin/kdeconnect-sms-dbus
    '')

    (pkgs.runCommand "autoclick" { } ''
      install -Dm755 ${../../scripts/autoclick} $out/bin/autoclick
    '')

    (pkgs.makeDesktopItem {
      name = "vm-cyber-defence";
      desktopName = "cyber-defence (VM)";
      comment = "Connect to the cyber-defence VM hosted on server";
      exec = "/home/${username}/.platform/dotfiles/scripts/boner vm cyber-defence";
      icon = "virt-viewer";
      terminal = false;
      categories = [ "System" ];
    })

    hyprpwcenter
    hyprlauncher
    awww
    hyprshot
    hyprpolkitagent

    papirus-icon-theme
    quickshell
    qt6Packages.qt6ct
    kdePackages.qt5compat
    qt5.qtgraphicaleffects

    libnotify
    mako
    brightnessctl
    swayosd
    gcalcli
    gtk3
    kitty
    swaybg
    wl-clipboard
    pyprland
    pywal16
    imagemagick
    pywalfox-native
    inputs.rose-pine-hyprcursor.packages.${pkgs.stdenv.hostPlatform.system}.default

    #waybar

  ];

  environment.shellInit = ''
    [ -t 1 ] && (cat ~/.cache/wal/sequences &)
  '';
}
