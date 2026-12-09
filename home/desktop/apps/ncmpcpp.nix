{ config, lib, ... }:
{
  config = {
    services.mpd = {
      enable = true;
      # Don't keep mpd running 24/7 when nothing is playing; activate on demand
      # when ncmpcpp or another client connects to 127.0.0.1:6600.
      network.startWhenNeeded = true;
    };

    # On Linux 6.12, mpd's liburing event loop sleeps in io_uring_enter(), which
    # the kernel accounts as in_iowait -- pinning mpd.service io.pressure at
    # 99.9% while idle and driving system-wide /proc/pressure/io above 30%
    # (triggering T3 Code's disk-overload warning while the NVMe SSDs are <2%
    # busy). Returning EPERM makes mpd fall back cleanly to epoll (0% PSI).
    systemd.user.services.mpd.Service = {
      NoNewPrivileges = true;
      SystemCallFilter = "~io_uring_setup io_uring_enter";
      SystemCallErrorNumber = "EPERM";
    };

    programs.ncmpcpp = {
      enable = true;
      bindings = [
        { key = "h"; command = "previous_column"; }
        { key = "j"; command = "scroll_down"; }
        { key = "k"; command = "scroll_up"; }
        { key = "l"; command = "next_column"; }
        { key = "J"; command = [ "select_item" "scroll_down" ]; }
        { key = "K"; command = [ "select_item" "scroll_up" ]; }
        { key = "."; command = "show_lyrics"; }
        { key = "n"; command = "next_found_item"; }
        { key = "N"; command = "previous_found_item"; }
        { key = "ctrl-u"; command = "page_up"; }
        { key = "ctrl-d"; command = "page_down"; }
      ];
    };
  };
}
