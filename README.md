# dtop

A [btop](https://github.com/aristocratos/btop)-styled terminal UI to **monitor and manage Docker containers** — 24-bit truecolor, braille graphs, rounded boxes, live logs, and swappable themes. One dependency-free Python file.

[![CI](https://github.com/adiprnm/dtop/actions/workflows/ci.yml/badge.svg)](https://github.com/adiprnm/dtop/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)

![dtop screenshot](docs/screenshot.png)

![dtop demo](docs/demo.gif)

> Shown in `--demo` mode. Try it yourself with `dtop --demo` (no Docker needed), or `dtop --selftest` to render one frame to stdout. The GIF is scripted with [VHS](https://github.com/charmbracelet/vhs) — see [`docs/demo.tape`](docs/demo.tape).

## Features

- **btop aesthetic** — 24-bit truecolor, braille line graphs, gradient meter bars, rounded boxes, and a fully painted canvas.
- **Host overview** — per-core CPU bars + total CPU graph, load average, RAM/SWAP meters with history.
- **Container table** — name, live CPU%/MEM% gradient meters, memory, network rate, PIDs, and a per-row braille CPU-history sparkline. Sortable and filterable.
- **Detail panel** — CPU / memory / network (download + upload) braille graphs for the selected container, plus image, ports, project and status.
- **Live logs panel** across the bottom, following the selected container (error/warn lines highlighted). Press `l` for a large, scrollable, wrap-toggleable full log view.
- **Manage containers** — start, stop, restart, pause/unpause, kill, and remove (destructive actions ask to confirm).
- **Explore** — `s` shell into a container (`exec` bash/sh), `f` browse its filesystem, `n` view its network setup with an ASCII topology **and a copy-paste Mermaid diagram**.
- **Remote SSH hosts** — monitor servers without SSH-ing in first: destinations come from `~/.ssh/config` (aliases, `Include`s, jump hosts, keys), via a built-in host picker, `--ssh`/`--all`, or `$DTOP_SSH`. Multiple hosts can be watched at once in a single merged table (see below). Press `H` in the TUI to switch hosts without quitting.
- **Themes** — 6 built-in (`btop`, `gruvbox`, `dracula`, `nord`, `tokyo-night`, `matrix`); cycle live with `t` (persisted), or `--theme NAME`.
- **Robust rendering** — diff-based redraws (low bandwidth over SSH), wide-character/emoji aware, tab-safe, and everything clipped to its panel.
- **Responsive to the terminal** — works from a phone over SSH: below 80 columns the host panel stacks into one box, the table sheds columns it cannot fit, the header and footer shorten instead of overlapping, overlays go full-bleed, and help/logs scroll.
- **Zero dependencies** — pure Python standard library, single file.

## Requirements

- By default: a Linux host with the `docker` CLI available and permission to use it (member of the `docker` group, or run via sudo). Host CPU/memory stats are read from `/proc`.
- Remote mode (`--ssh`): the `docker` CLI and Linux `/proc` are needed on the **remote** host instead; locally you only need an `ssh` client.
- Python **3.8+**.
- A terminal with 24-bit color and a font that includes braille glyphs (most modern terminals qualify).

## Install

### Run the single file (no install)

```bash
curl -fsSL https://raw.githubusercontent.com/tpenzkofer/dtop/main/dtop.py -o dtop
chmod +x dtop
./dtop
```

### With pipx (recommended)

```bash
pipx install git+https://github.com/adiprnm/dtop.git
dtop
```

### With pip

```bash
pip install git+https://github.com/adiprnm/dtop.git
```

### System-wide

```bash
sudo install -m755 dtop.py /usr/local/bin/dtop
```

## Usage

```
dtop [options] [host]

  --ssh DEST       monitor DEST over ssh: an alias from ~/.ssh/config,
                   user@host, or user@host:port (repeat for many hosts)
  --ssh-opt OPT    extra ssh(1) option, repeatable (e.g. -i ~/.ssh/id_x)
  --all            monitor all hosts listed in ~/.ssh/config at once
  --demo           run with curated fake data (no Docker needed)
  --theme NAME     start with a theme (btop/gruvbox/dracula/nord/tokyo-night/matrix)
  --list-themes    list available themes and exit
  --selftest       render one frame to stdout and exit (no TTY needed)
  --version        print version
  -h, --help       show help
```

### Try it without Docker

```bash
dtop --demo               # full interactive UI with lively fake data
dtop --demo --theme dracula
```

`--demo` populates a realistic set of containers with animated graphs, colorful
logs, and working detail/network/filesystem views — handy for trying it out or
grabbing a screenshot. Combine with `--selftest` to print a single frame.

### Remote hosts over SSH

No separate `ssh` session needed — `dtop` connects for you:

```bash
dtop myserver                     # alias from ~/.ssh/config
dtop --ssh user@203.0.113.10:2222 # user@host[:port]
dtop --ssh web1 --ssh db1         # several hosts in one view
dtop --all                        # every host in ~/.ssh/config
DTOP_SSH=myserver dtop            # or export it in your shell profile
```

How destinations resolve, in order:

1. Explicit flags/positional argument (`--ssh`, `--all`, bare `dtop <host>`).
2. `$DTOP_SSH` (comma-separated).
3. The host saved in `~/.config/dtop/config` (`ssh=...`).
4. A picker listing `local` plus every concrete `Host` alias from `~/.ssh/config` (and its `Include` files). Your choice is saved as the new default, so the next launch connects directly. Picking `local` saves `ssh=local` and reopens locally without the picker.
5. Otherwise, this machine.

Destinations are handed to `ssh` verbatim, so everything in your config just works: aliases, jump hosts (`ProxyJump`), identity files, agents. Wildcard `Host` patterns are skipped in discovery/picking. Extra options can be passed with repeatable `--ssh-opt` (e.g. `--ssh-opt '-J bastion'`).

Inside the TUI, press `H` at any time to switch hosts without quitting: the same picker opens with the current host preselected and marked, ssh authentication for the new host happens on a suspended terminal (so password prompts work), a failed switch keeps the current host, and a successful switch is saved as the new default.

With several hosts, containers merge into one table with a `HOST` column; the host overview (CPU/RAM) and header follow the selected container's host, and logs, actions, shell, files and network views are routed to each container's own host. The `/` filter also matches host names. Unreachable hosts are skipped with a warning when several are configured; a single unreachable `--ssh` target exits with an error.

The first connection may prompt for a password/host key (before the TUI starts). Polling reuses that one connection via ssh `ControlMaster` multiplexing — key/agent auth is recommended. Set `DTOP_NO_SSH_CONTROL=1` to disable multiplexing.

### Keys

| Key | Action |
| --- | --- |
| `↑`/`k` `↓`/`j` | move selection |
| `PgUp`/`PgDn`, `Home`/`g`, `End`/`G` | jump |
| `o` / `O` | cycle sort field / reverse order |
| `a` | toggle all / running-only (default: running-only; choice saved) |
| `/` | filter by name / image / project / host |
| `l` / `Enter` | full log view (`w` wrap, `←`/`→` scroll, `r` refresh) |
| `i` | inspect (`docker inspect` JSON) |
| `s` | shell into container (`exec` bash/sh) |
| `f` | browse container filesystem |
| `n` | network setup + Mermaid diagram |
| `S` `T` `R` `P` `K` `D` | start · stop · restart · pause/unpause · kill · remove |
| `t` | cycle color theme (saved to config) |
| `H` | switch host (ssh picker; saved as the new default) |
| `r` | refresh now (collectors + panel logs) |
| `[` / `]` | previous / next sort field |
| `y` / `Y` | copy container id / name (OSC 52 clipboard) |
| `e` | shell into container (alias of `s`) |
| `p` | pause / unpause (alias of `P`) |
| `Space` | toggle all / running-only (alias of `a`) |
| `Ctrl+L` | force redraw |
| `?` | help · `q` / `Q` quit |

Theme, the default ssh host, and the all/running-only view (`show_all=0|1`, default running-only) are persisted to `~/.config/dtop/config`.

## How it works

`dtop` shells out to the `docker` CLI (`ps`, `stats`, `logs`, `inspect`, `exec`, `network inspect`) in background threads and reads host stats from `/proc`. In ssh mode every docker call is wrapped as `ssh <dest> docker ...` and the `/proc` stats are fetched with one `ssh <dest> cat /proc/...` call per host per second. Rendering is done into an in-memory cell buffer and flushed with a minimal diff each frame, which keeps it smooth and cheap — even over SSH. No images, no daemons, no dependencies.

## Development

```bash
python3 -m py_compile dtop.py   # syntax check
python3 test_dtop.py            # logic + rendering tests (no Docker needed)
python3 test_loop.py            # exercises the real event loop (Linux)
python3 test_ssh.py             # ssh config parsing, wrapping, fake-remote e2e
```

`test_dtop.py` is hermetic (Docker calls are stubbed). `test_loop.py` drives the actual `main()` loop with a stubbed terminal and needs Linux (`/proc`). `test_ssh.py` covers `~/.ssh/config` discovery, CLI/env/config precedence, command wrapping and multi-host rendering, plus an end-to-end `--selftest` against fake `ssh`/`docker` shims — no real servers contacted.

## License

[MIT](LICENSE) © tpenzkofer
