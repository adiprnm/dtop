# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/).

## [0.4.1] - 2026-12-15

### Changed
- Default container view is now running-only. The `a`/`Space` toggle
  persists `show_all=0|1` in `~/.config/dtop/config`, so the chosen
  view is remembered across launches (theme/host saves preserve it).

## [0.4.0] - 2026-12-15

### Added
- Hotkeys: `r` refresh now (wakes the collector threads and refetches
  panel logs), `[`/`]` previous/next sort field, `y`/`Y` yank/copy
  container id/name via OSC 52, `e` shell alias, `p` pause/unpause
  alias, `Space` toggle all/running-only alias, `Ctrl+L` force
  redraw, `Q` quit alias. Documented in the in-app help (`?`).

## [0.3.1] - 2026-12-15

### Fixed
- Remote docker calls broke on arguments containing spaces
  (`docker: 'docker ps' accepts no arguments`): ssh joins argv and
  the remote shell re-splits it, so the whole remote command is now
  sent as one `shlex.join`ed string. This also fixes `exec -c`
  scripts with `;`/spaces over ssh.

## [0.3.0] - 2026-12-15

### Added
- In-TUI host switching: press `H` to open the ssh host picker without
  quitting (current host preselected). Switching suspends the TUI for
  ssh preflight (password prompts work), restarts the collectors for
  the new destination(s), and saves the choice as the new default;
  a failed switch keeps the current host.

## [0.2.0] - 2026-12-15

### Added
- SSH remote monitoring: open `dtop` and connect straight to a server
  without an interactive ssh session first. Destinations are aliases
  from `~/.ssh/config` (including `Include` files), `user@host[:port]`,
  a host picker shown on first launch (choice saved as the default in
  `~/.config/dtop/config`), `--ssh` (repeatable), `--all`, a bare
  positional host argument, and `$DTOP_SSH`.
- Multi-host mode: several hosts merge into one container table with a
  HOST column; the host CPU/RAM overview follows the selected
  container's host, and logs/actions/shell/files/network views are
  routed to the container's own host. Host stats are fetched over ssh
  (`cat /proc/...`); docker calls run as `ssh <dest> docker ...` with
  ControlMaster multiplexing so polling reuses one connection.


## [0.1.0] - 2026-07-01

Initial release.

### Added
- btop-styled TUI: 24-bit truecolor, braille graphs, gradient meter bars,
  rounded boxes, diff-based rendering, painted canvas.
- Host overview: per-core CPU bars + total CPU graph, load average,
  RAM/SWAP meters and history (from `/proc`).
- Container table: live CPU%/MEM% gradient meters, memory, network rate,
  PIDs, per-row braille CPU-history sparkline; sorting and filtering.
- Detail panel: CPU/MEM/NET braille graphs for the selected container.
- Full-width live logs panel across the bottom, plus a large scrollable
  full log view with wrap toggle and horizontal scroll (`l`).
- Container management: start/stop/restart/pause/kill/remove (confirmations
  for destructive actions).
- Explore: shell into a container (`s`), filesystem browser (`f`), and a
  network view with ASCII topology + copy-paste Mermaid diagram (`n`).
- Six themes (btop, gruvbox, dracula, nord, tokyo-night, matrix); live
  cycling with `t`, `--theme`, `--list-themes`; persisted to
  `~/.config/dtop/config`.
- Wide-character/emoji-aware, tab-safe rendering with per-panel clipping.
- `--demo` mode: curated, animated fake data (no Docker required) for trying
  dtop out and grabbing screenshots; works with every view and `--selftest`.
- CLI: `--selftest`, `--version`, `--help`.
