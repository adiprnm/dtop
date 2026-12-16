#!/usr/bin/env python3
"""
dtop - a btop-styled TUI to monitor and manage Docker containers.

Pure Python standard library. No third-party dependencies.
24-bit truecolor, braille graphs, rounded boxes, diff rendering.

Keys:
  Navigation : Up/Down j/k   PgUp/PgDn   Home/End g/G
  Sort       : o cycle field  O reverse
  View       : a all/running  / filter    i inspect   l/Enter logs
  Actions    : S start  T stop  R restart  P pause/unpause  K kill  D remove
  Misc       : ? help    q quit
"""

import base64
import glob
import os
import re
import shlex
import sys
import json
import math
import time
import random
import select
import signal
import hashlib
import subprocess
import tempfile
import threading
import collections

__version__ = "0.5.0"

# demo mode: when True, all docker-backed helpers serve curated fake data
DEMO = False
_DEMO = {"logs": {}, "meta": {}}

# SSH remote mode: destinations to monitor over ssh ([] = this machine).
# A destination is anything ssh(1) accepts: an alias from ~/.ssh/config
# ("myserver"), "user@host", optionally with a ":port" suffix.
SSH_DESTS = []
SSH_OPTS = []  # extra ssh(1) options from --ssh-opt, used for every ssh call
SSH_CONFIG_PATH = os.path.expanduser("~/.ssh/config")

# ----------------------------------------------------------------------------
# Terminal helpers
# ----------------------------------------------------------------------------
try:
    import termios
    import tty
    HAVE_TTY = True
except ImportError:  # pragma: no cover
    HAVE_TTY = False

ESC = "\x1b"
CSI = ESC + "["
ALT_ON = CSI + "?1049h"
ALT_OFF = CSI + "?1049l"
CUR_HIDE = CSI + "?25l"
CUR_SHOW = CSI + "?25h"
CLEAR = CSI + "2J" + CSI + "H"
RESET = CSI + "0m"
OSC_BG_RESET = ESC + "]111" + ESC + "\\"   # reset terminal default background


def term_bg_seq(rgb):
    """OSC 11: set the terminal's default background (also colors the window
    padding around the character grid) so no term-colored border shows."""
    return f"{ESC}]11;#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}{ESC}\\"


HIST = 300  # history samples kept per metric


# ----------------------------------------------------------------------------
# Themes (btop-inspired). Each metric gets its own start->mid->end gradient,
# and each box a distinct title hue, for that high-contrast btop look.
# ----------------------------------------------------------------------------
# keys:
#   bg fg dim faint box border sel_bg sel_fg ok warn bad info accent title hdr
#   g_cpu g_mem g_down g_up      each = (start, mid, end)
THEMES = {
    "btop": {
        "bg": (0x0a, 0x0c, 0x12), "fg": (0xcc, 0xd2, 0xde),
        "dim": (0x71, 0x79, 0x8d), "faint": (0x2c, 0x33, 0x44),
        "box": (0x2f, 0x37, 0x49), "sel_bg": (0x1d, 0x33, 0x50),
        "sel_fg": (0xff, 0xff, 0xff), "accent": (0x66, 0xd9, 0xef),
        "title": (0x69, 0xf0, 0xb0), "hdr": (0x8f, 0xb8, 0xff),
        "ok": (0x4f, 0xe3, 0x7a), "warn": (0xf7, 0xd7, 0x3e),
        "bad": (0xff, 0x53, 0x4a), "info": (0x74, 0xc0, 0xff),
        "g_cpu": ((0x1e, 0xd7, 0x60), (0xf6, 0xd7, 0x32), (0xff, 0x38, 0x38)),
        "g_mem": ((0x2a, 0xd0, 0xc8), (0x53, 0x9b, 0xf6), (0xc9, 0x6a, 0xf2)),
        "g_down": ((0x2f, 0x6f, 0xd6), (0x5b, 0xc8, 0xff), (0x9d, 0xf0, 0xff)),
        "g_up": ((0xf0, 0x9a, 0x3a), (0xf7, 0x63, 0x5b), (0xff, 0x46, 0x8a)),
    },
    "gruvbox": {
        "bg": (0x1d, 0x20, 0x21), "fg": (0xeb, 0xdb, 0xb2),
        "dim": (0x92, 0x83, 0x74), "faint": (0x3c, 0x38, 0x36),
        "box": (0x50, 0x49, 0x45), "sel_bg": (0x3c, 0x38, 0x36),
        "sel_fg": (0xfb, 0xf1, 0xc7), "accent": (0x83, 0xa5, 0x98),
        "title": (0xb8, 0xbb, 0x26), "hdr": (0xfa, 0xbd, 0x2f),
        "ok": (0xb8, 0xbb, 0x26), "warn": (0xfa, 0xbd, 0x2f),
        "bad": (0xfb, 0x49, 0x34), "info": (0x83, 0xa5, 0x98),
        "g_cpu": ((0xb8, 0xbb, 0x26), (0xfa, 0xbd, 0x2f), (0xfb, 0x49, 0x34)),
        "g_mem": ((0x8e, 0xc0, 0x7c), (0x83, 0xa5, 0x98), (0xd3, 0x86, 0x9b)),
        "g_down": ((0x45, 0x85, 0x88), (0x83, 0xa5, 0x98), (0x8e, 0xc0, 0x7c)),
        "g_up": ((0xd6, 0x5d, 0x0e), (0xfe, 0x80, 0x19), (0xfb, 0x49, 0x34)),
    },
    "dracula": {
        "bg": (0x21, 0x22, 0x2c), "fg": (0xf8, 0xf8, 0xf2),
        "dim": (0x62, 0x72, 0xa4), "faint": (0x38, 0x3a, 0x4a),
        "box": (0x44, 0x47, 0x5a), "sel_bg": (0x44, 0x47, 0x5a),
        "sel_fg": (0xf8, 0xf8, 0xf2), "accent": (0x8b, 0xe9, 0xfd),
        "title": (0x50, 0xfa, 0x7b), "hdr": (0xbd, 0x93, 0xf9),
        "ok": (0x50, 0xfa, 0x7b), "warn": (0xf1, 0xfa, 0x8c),
        "bad": (0xff, 0x55, 0x55), "info": (0x8b, 0xe9, 0xfd),
        "g_cpu": ((0x50, 0xfa, 0x7b), (0xf1, 0xfa, 0x8c), (0xff, 0x55, 0x55)),
        "g_mem": ((0x8b, 0xe9, 0xfd), (0xbd, 0x93, 0xf9), (0xff, 0x79, 0xc6)),
        "g_down": ((0x62, 0x72, 0xa4), (0x8b, 0xe9, 0xfd), (0xf8, 0xf8, 0xf2)),
        "g_up": ((0xff, 0xb8, 0x6c), (0xff, 0x79, 0xc6), (0xff, 0x55, 0x55)),
    },
    "nord": {
        "bg": (0x2e, 0x34, 0x40), "fg": (0xe5, 0xe9, 0xf0),
        "dim": (0x7b, 0x88, 0x94), "faint": (0x3b, 0x42, 0x52),
        "box": (0x43, 0x4c, 0x5e), "sel_bg": (0x3b, 0x42, 0x52),
        "sel_fg": (0xec, 0xef, 0xf4), "accent": (0x88, 0xc0, 0xd0),
        "title": (0xa3, 0xbe, 0x8c), "hdr": (0x81, 0xa1, 0xc1),
        "ok": (0xa3, 0xbe, 0x8c), "warn": (0xeb, 0xcb, 0x8b),
        "bad": (0xbf, 0x61, 0x6a), "info": (0x88, 0xc0, 0xd0),
        "g_cpu": ((0xa3, 0xbe, 0x8c), (0xeb, 0xcb, 0x8b), (0xbf, 0x61, 0x6a)),
        "g_mem": ((0x8f, 0xbc, 0xbb), (0x81, 0xa1, 0xc1), (0xb4, 0x8e, 0xad)),
        "g_down": ((0x5e, 0x81, 0xac), (0x88, 0xc0, 0xd0), (0x8f, 0xbc, 0xbb)),
        "g_up": ((0xd0, 0x87, 0x70), (0xeb, 0xcb, 0x8b), (0xbf, 0x61, 0x6a)),
    },
    "tokyo-night": {
        "bg": (0x1a, 0x1b, 0x26), "fg": (0xc0, 0xca, 0xf5),
        "dim": (0x56, 0x5f, 0x89), "faint": (0x2a, 0x2e, 0x42),
        "box": (0x30, 0x35, 0x4f), "sel_bg": (0x28, 0x33, 0x57),
        "sel_fg": (0xc0, 0xca, 0xf5), "accent": (0x7d, 0xcf, 0xff),
        "title": (0x9e, 0xce, 0x6a), "hdr": (0x7a, 0xa2, 0xf7),
        "ok": (0x9e, 0xce, 0x6a), "warn": (0xe0, 0xaf, 0x68),
        "bad": (0xf7, 0x76, 0x8e), "info": (0x7d, 0xcf, 0xff),
        "g_cpu": ((0x9e, 0xce, 0x6a), (0xe0, 0xaf, 0x68), (0xf7, 0x76, 0x8e)),
        "g_mem": ((0x2a, 0xc3, 0xde), (0x7a, 0xa2, 0xf7), (0xbb, 0x9a, 0xf7)),
        "g_down": ((0x3d, 0x59, 0xa1), (0x7a, 0xa2, 0xf7), (0x7d, 0xcf, 0xff)),
        "g_up": ((0xff, 0x9e, 0x64), (0xf7, 0x76, 0x8e), (0xbb, 0x9a, 0xf7)),
    },
    "matrix": {
        "bg": (0x00, 0x08, 0x02), "fg": (0x3a, 0xf0, 0x62),
        "dim": (0x1f, 0x9e, 0x3f), "faint": (0x0c, 0x3d, 0x1a),
        "box": (0x15, 0x63, 0x2c), "sel_bg": (0x0c, 0x3d, 0x1a),
        "sel_fg": (0xd7, 0xff, 0xe0), "accent": (0x8f, 0xff, 0xa8),
        "title": (0x8f, 0xff, 0xa8), "hdr": (0x5a, 0xff, 0x82),
        "ok": (0x3a, 0xf0, 0x62), "warn": (0xd7, 0xff, 0x8f),
        "bad": (0xff, 0x99, 0x66), "info": (0x8f, 0xff, 0xa8),
        "g_cpu": ((0x0f, 0x8a, 0x2f), (0x33, 0xff, 0x66), (0xc9, 0xff, 0xd4)),
        "g_mem": ((0x0f, 0x8a, 0x2f), (0x33, 0xff, 0x66), (0xc9, 0xff, 0xd4)),
        "g_down": ((0x0f, 0x8a, 0x2f), (0x33, 0xff, 0x66), (0xc9, 0xff, 0xd4)),
        "g_up": ((0x0f, 0x8a, 0x2f), (0x33, 0xff, 0x66), (0xc9, 0xff, 0xd4)),
    },
}
THEME_ORDER = ["btop", "gruvbox", "dracula", "nord", "tokyo-night", "matrix"]


def _stops(triple):
    """(start, mid, end) -> a 4-point stop list with an extra hot top stop."""
    s, m, e = triple
    return [(0.0, s), (0.5, m), (1.0, e)]


class Theme:
    """Holds the *current* theme. set_theme() swaps these in place."""
    name = "btop"


def set_theme(name):
    if name not in THEMES:
        name = "btop"
    t = THEMES[name]
    Theme.name = name
    for k in ("bg", "fg", "dim", "faint", "box", "sel_bg", "sel_fg",
              "accent", "title", "hdr", "ok", "warn", "bad", "info"):
        setattr(Theme, k, t[k])
    Theme.paused = t["warn"]
    Theme.box_hi = t["accent"]
    Theme.g_cpu = _stops(t["g_cpu"])
    Theme.g_mem = _stops(t["g_mem"])
    Theme.g_down = _stops(t["g_down"])
    Theme.g_up = _stops(t["g_up"])
    Theme.grad = Theme.g_cpu          # default gradient
    Theme.net_grad = Theme.g_down
    # per-box title hues = the vivid mid of each metric gradient
    Theme.c_cpu = t["g_cpu"][1]
    Theme.c_mem = t["g_mem"][1]
    Theme.c_net = t["g_down"][1]
    Theme.c_proc = t["g_up"][1]


def blend(a, b, f):
    """Mix color a toward b by fraction f (0..1)."""
    return (int(a[0] + (b[0] - a[0]) * f),
            int(a[1] + (b[1] - a[1]) * f),
            int(a[2] + (b[2] - a[2]) * f))


def gradient(t, stops=None):
    if stops is None:
        stops = Theme.grad
    if t <= 0:
        return stops[0][1]
    if t >= 1:
        return stops[-1][1]
    for i in range(1, len(stops)):
        p0, c0 = stops[i - 1]
        p1, c1 = stops[i]
        if t <= p1:
            f = (t - p0) / (p1 - p0) if p1 > p0 else 0
            return (int(c0[0] + (c1[0] - c0[0]) * f),
                    int(c0[1] + (c1[1] - c0[1]) * f),
                    int(c0[2] + (c1[2] - c0[2]) * f))
    return stops[-1][1]


set_theme("btop")


CONFIG_PATH = os.path.expanduser("~/.config/dtop/config")


def load_config_values():
    values = {}
    try:
        with open(CONFIG_PATH) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                values[key.strip()] = val.strip()
    except OSError:
        pass
    return values


def load_config():
    return load_config_values().get("theme")


def save_config(theme=None, ssh=None, show_all=None):
    # ssh=None leaves any saved ssh default untouched (theme cycling
    # must not wipe the host chosen in the ssh picker).
    values = load_config_values()
    if theme is not None:
        values["theme"] = theme
    if ssh is not None:
        values["ssh"] = ssh
    if show_all is not None:
        values["show_all"] = show_all
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            if "theme" in values:
                f.write(f"theme={values['theme']}\n")
            if "ssh" in values:
                f.write(f"ssh={values['ssh']}\n")
            if "show_all" in values:
                f.write(f"show_all={values['show_all']}\n")
    except OSError:
        pass


# ----------------------------------------------------------------------------
# SSH destinations: discovery from ~/.ssh/config + command wrapping
# ----------------------------------------------------------------------------
def ssh_config_entries(path=None):
    """Concrete hosts from an ssh_config file, in file order.

    Returns [(alias, {"hostname":..., "user":..., "port":...}), ...].
    Wildcard/negated patterns are skipped; Include directives are followed
    (relative paths resolve against the including file's directory, as in
    ~/.ssh). Only the first value for each keyword is kept, like ssh(1).
    The alias itself is handed to ssh(1) later, so ssh performs the real
    resolution (jump hosts, keys, agents, ...).
    """
    if path is None:
        path = SSH_CONFIG_PATH
    entries = {}
    order = []

    def parse_file(filepath, seen, depth):
        apath = os.path.abspath(os.path.expanduser(filepath))
        if apath in seen or depth > 5:
            return
        seen.add(apath)
        try:
            with open(apath) as f:
                lines = f.readlines()
        except OSError:
            return
        block = []  # concrete aliases of the current Host block
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"([A-Za-z0-9]+)(?:\s*=\s*|\s+)(.*)$", line)
            if not m:
                continue
            key, rest = m.group(1).lower(), m.group(2).strip()
            if key == "include":
                base = os.path.dirname(apath)
                for pat in rest.split():
                    if pat.startswith("#"):
                        break
                    if os.path.isabs(pat):
                        full = pat
                    elif pat.startswith("~"):
                        full = os.path.expanduser(pat)
                    else:
                        full = os.path.join(base, pat)
                        alt = os.path.join(
                            os.path.expanduser("~/.ssh"), pat)
                        if not glob.glob(full) and glob.glob(alt):
                            full = alt
                    for inc in sorted(glob.glob(os.path.expanduser(full))):
                        parse_file(inc, seen, depth + 1)
                continue
            if key == "host":
                block = []
                for pat in rest.split():
                    if pat.startswith("#"):
                        break
                    if pat.startswith("!") or "*" in pat or "?" in pat:
                        continue
                    block.append(pat)
                    if pat not in entries:
                        entries[pat] = {}
                        order.append(pat)
                continue
            if key == "match":
                block = []
                continue
            if key in ("hostname", "user", "port") and block and rest:
                val = rest.split()[0]
                for alias in block:
                    entries[alias].setdefault(key, val)

    parse_file(path, set(), 0)
    return [(alias, entries[alias]) for alias in order]


def ssh_config_hosts(path=None):
    return [alias for alias, _ in ssh_config_entries(path)]


def split_ssh_dest(dest):
    """Split 'user@host:2222' / '[::1]:2222' into (hostpart, port|None)."""
    dest = str(dest).strip()
    if dest.startswith("["):
        end = dest.find("]")
        if end != -1:
            rest = dest[end + 1:]
            if rest.startswith(":") and rest[1:].isdigit():
                return dest[:end + 1], int(rest[1:])
        return dest, None
    if dest.count(":") == 1:
        host, _, port = dest.partition(":")
        if host and port.isdigit():
            return host, int(port)
    return dest, None


def ssh_dest_label(dest):
    if not dest:
        return "local"
    return split_ssh_dest(dest)[0]


def _ssh_control_path(dest):
    tag = hashlib.sha256(str(dest).encode()).hexdigest()[:16]
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return os.path.join(tempfile.gettempdir(),
                        "dtop-ssh-%s-%s" % (uid, tag))


def ssh_argv(dest, tty=False):
    """argv prefix that runs a command on dest over ssh.

    User --ssh-opt options come before the built-in ControlMaster options
    so an explicit ControlPath/ConnectTimeout wins (ssh keeps the first
    value). ControlMaster multiplexes polling onto the one connection
    (and possible password prompt) established by the preflight check.
    """
    host, port = split_ssh_dest(dest)
    argv = ["ssh"]
    if port:
        argv += ["-p", str(port)]
    if tty:
        argv.append("-t")
    argv += list(SSH_OPTS)
    if not os.environ.get("DTOP_NO_SSH_CONTROL"):
        argv += ["-o", "ControlMaster=auto",
                 "-o", "ControlPath=" + _ssh_control_path(dest),
                 "-o", "ControlPersist=120",
                 "-o", "ConnectTimeout=10"]
    argv.append(host)
    return argv


def _default_ssh_dest():
    return SSH_DESTS[0] if len(SSH_DESTS) == 1 else None


def wrap_docker(args, ssh_dest=None, tty=False):
    """['docker', ...args] locally, or ['ssh', dest, <one shell command>].

    ssh joins its command arguments with spaces and the remote shell
    re-parses them, so an argv-style list would split arguments that
    contain spaces (e.g. --format '{{json .}}' -> a stray '.}}' arg:
    "docker: 'docker ps' accepts no arguments"). Send a single
    shlex.join'ed command string instead, which the remote shell
    parses back into exactly the intended argv."""
    dest = ssh_dest if ssh_dest is not None else _default_ssh_dest()
    if dest:
        cmd = shlex.join(["docker"] + list(args))
        return ssh_argv(dest, tty=tty) + [cmd]
    return ["docker"] + list(args)


def cont_key(cid, ssh_dest=None):
    """Model dict key for a container (unique across hosts)."""
    return ("%s|%s" % (ssh_dest, cid)) if ssh_dest else cid


def key_dest(key):
    if "|" in key:
        return key.split("|", 1)[0] or None
    return None


def _dest_active(ssh_dest):
    """True if ssh_dest is in the currently configured destination set.
    Collector threads for a previous host check this (under model.lock)
    before applying results, so a late reply cannot resurrect containers
    after an in-TUI host switch cleared the model."""
    return ssh_dest in (SSH_DESTS or [None])


def _dedupe(items):
    out = []
    for it in items:
        if it is not None and it != "" and it not in out:
            out.append(it)
    return out


def parse_ssh_cli(argv):
    """Parse ssh-related CLI options out of argv (sys.argv style).

    Returns the explicit destination list ([] means explicit local),
    or None when nothing was specified. Raises ValueError on bad usage.
    Side effect: resets and fills the global SSH_OPTS.
    """
    global SSH_OPTS
    SSH_OPTS = []
    dests = []
    explicit = False
    want_all = False
    args = list(argv[1:])
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--ssh":
            if i + 1 >= len(args):
                raise ValueError("--ssh requires a destination")
            dests.append(args[i + 1]); explicit = True; i += 2; continue
        if a.startswith("--ssh="):
            dests.append(a.split("=", 1)[1]); explicit = True; i += 1; continue
        if a == "--ssh-opt":
            if i + 1 >= len(args):
                raise ValueError("--ssh-opt requires an option")
            SSH_OPTS += shlex.split(args[i + 1]); i += 2; continue
        if a.startswith("--ssh-opt="):
            SSH_OPTS += shlex.split(a.split("=", 1)[1]); i += 1; continue
        if a == "--all":
            want_all = True; explicit = True; i += 1; continue
        if a == "--theme" and i + 1 < len(args):
            i += 2; continue
        if a.startswith("-"):
            i += 1; continue
        dests.append(a); explicit = True; i += 1
    if want_all:
        for alias in ssh_config_hosts():
            if alias not in dests:
                dests.append(alias)
        if not dests:
            raise ValueError("--all: no hosts found in ~/.ssh/config")
    if not explicit:
        return None
    return _dedupe(dests)


def resolve_ssh_dests(argv=None):
    """CLI args > $DTOP_SSH > saved config default > None (unresolved)."""
    if argv is None:
        argv = sys.argv
    explicit = parse_ssh_cli(argv)
    if explicit is not None:
        return explicit
    env = os.environ.get("DTOP_SSH", "").strip()
    if env:
        return _dedupe(p.strip() for p in env.split(","))
    saved = load_config_values().get("ssh", "").strip()
    if saved:
        if saved == "local":
            return []
        return _dedupe(p.strip() for p in saved.split(","))
    return None


def build_host_options(entries=None):
    """Picker rows: [(label, [dests])] — [] = local, [alias] = via ssh."""
    if entries is None:
        entries = ssh_config_entries()
    options = [("local \u2014 this machine", [])]
    for alias, info in entries:
        detail = ""
        if info.get("hostname"):
            detail = info["hostname"]
            if info.get("user"):
                detail = info["user"] + "@" + detail
            if info.get("port"):
                detail += ":" + info["port"]
        label = alias + (f" ({detail})" if detail else "")
        options.append((label, [alias]))
    if len(entries) > 1:
        options.append((f"all hosts ({len(entries)})",
                        [alias for alias, _ in entries]))
    return options


def choose_hosts_interactively(options=None):
    """Raw-mode menu of build_host_options(); returns the picked dest
    list ([] = local) or None when aborted with q/esc/Ctrl-C."""
    if options is None:
        options = build_host_options()
    if len(options) <= 1:
        return []
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    sel = 0
    prev = None
    try:
        tty.setraw(fd)
        while True:
            w, h = shutil_size()
            scr = Screen(w, h)
            bw = max(20, min(76, w - 4))
            bh = min(h - 2, len(options) + 5)
            bx = max(0, (w - bw) // 2)
            by = max(0, (h - bh) // 2)
            draw_box(scr, bx, by, bw, bh, "dtop \u2014 select host (ssh)",
                     tcolor=Theme.c_proc)
            scr.put(bx + 2, by + 1, "hosts from ~/.ssh/config",
                    Theme.dim)
            for j, (label, _) in enumerate(options):
                ly = by + 3 + j
                if ly >= by + bh - 2:
                    break
                if j == sel:
                    scr.fill_bg(bx + 1, ly, bw - 2, 1, Theme.sel_bg)
                    scr.put(bx + 2, ly, "\u25b6 " + label[:bw - 6],
                            Theme.sel_fg, Theme.sel_bg, attr=1)
                else:
                    scr.put(bx + 2, ly, "  " + label[:bw - 6], Theme.fg)
            scr.put(bx + 2, by + bh - 2,
                    "\u2191\u2193 select \u00b7 enter open (saved as default) \u00b7 q quit",
                    Theme.dim)
            sys.stdout.write(scr.diff(prev))
            sys.stdout.flush()
            prev = scr
            done = False
            for k in read_keys(0.2):
                if k in ("q", "esc", "\x03"):
                    return None
                elif k in ("up", "k"):
                    sel = max(0, sel - 1)
                elif k in ("down", "j"):
                    sel = min(len(options) - 1, sel + 1)
                elif k in ("home", "g"):
                    sel = 0
                elif k in ("end", "G"):
                    sel = len(options) - 1
                elif k == "enter":
                    return list(options[sel][1])
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        except Exception:
            pass
        sys.stdout.write(RESET + CUR_SHOW + CLEAR)
        sys.stdout.flush()


def preflight_dests(dests):
    """Verify ssh+docker reachability per dest before the TUI starts.

    Runs in cooked mode so a password/host-key prompt works; the
    ControlMaster connection it establishes is reused by all polling.
    Unreachable hosts are dropped with a warning; returns the live dests.
    """
    ok = []
    for dest in dests or []:
        try:
            p = subprocess.run(
                wrap_docker(["version", "--format", "{{.Server.Version}}"],
                            dest),
                stdout=subprocess.PIPE, text=True, timeout=25)
            good = p.returncode == 0
        except Exception:
            good = False
        if good:
            ok.append(dest)
        else:
            sys.stderr.write(
                f"dtop: warning: cannot reach {dest} via ssh/docker; "
                "skipping it\n")
    return ok


# ----------------------------------------------------------------------------
# Screen buffer with diff rendering
# ----------------------------------------------------------------------------
class Screen:
    def __init__(self, w, h):
        self.w = w
        self.h = h
        self.ch = [[' '] * w for _ in range(h)]
        self.fgc = [[None] * w for _ in range(h)]
        self.bgc = [[None] * w for _ in range(h)]
        self.at = [[0] * w for _ in range(h)]
        self.clip = (0, 0, w - 1, h - 1)

    def put(self, x, y, text, fg=None, bg=None, attr=0, maxx=None):
        cx0, cy0, cx1, cy1 = self.clip
        if y < cy0 or y > cy1:
            return
        limit = cx1 + 1 if maxx is None else min(cx1 + 1, maxx)
        for c in text:
            cw = char_width(c)
            if cw == 0:
                continue
            if x + cw - 1 >= limit:
                break
            if x >= cx0:
                self.ch[y][x] = c
                self.fgc[y][x] = fg
                self.bgc[y][x] = bg
                self.at[y][x] = attr
                if cw == 2 and x + 1 <= cx1:
                    self.ch[y][x + 1] = WIDE_CONT
                    self.fgc[y][x + 1] = fg
                    self.bgc[y][x + 1] = bg
                    self.at[y][x + 1] = attr
            x += cw

    def set_clip(self, x, y, w, h):
        self.clip = (max(0, x), max(0, y),
                     min(self.w - 1, x + w - 1), min(self.h - 1, y + h - 1))

    def reset_clip(self):
        self.clip = (0, 0, self.w - 1, self.h - 1)

    def cell(self, x, y, c, fg=None, bg=None, attr=0):
        cx0, cy0, cx1, cy1 = self.clip
        if cx0 <= x <= cx1 and cy0 <= y <= cy1:
            self.ch[y][x] = c
            self.fgc[y][x] = fg
            self.bgc[y][x] = bg
            self.at[y][x] = attr

    def hline(self, x, y, w, ch, fg=None, bg=None):
        for i in range(w):
            self.cell(x + i, y, ch, fg, bg)

    def fill_bg(self, x, y, w, h, bg):
        cx0, cy0, cx1, cy1 = self.clip
        for j in range(h):
            for i in range(w):
                px, py = x + i, y + j
                if cx0 <= px <= cx1 and cy0 <= py <= cy1:
                    self.bgc[py][px] = bg

    def clear_region(self, x, y, w, h, bg=None, fg=None):
        """Blank out a rectangle: chars, fg, attr AND bg (opaque)."""
        for j in range(h):
            for i in range(w):
                self.cell(x + i, y + j, ' ', fg, bg, 0)

    def diff(self, prev):
        out = []
        lastx = lasty = -9
        cfg = cbg = cat = "INIT"
        for y in range(self.h):
            row = self.ch[y]
            for x in range(self.w):
                c = row[x]
                if c == WIDE_CONT:      # right half of a wide glyph: don't emit
                    continue
                fgv = self.fgc[y][x]
                bgv = self.bgc[y][x]
                atv = self.at[y][x]
                if prev is not None:
                    if (c == prev.ch[y][x] and fgv == prev.fgc[y][x]
                            and bgv == prev.bgc[y][x] and atv == prev.at[y][x]):
                        continue
                if not (y == lasty and x == lastx + 1):
                    out.append(f"{CSI}{y + 1};{x + 1}H")
                rfg = fgv if fgv else Theme.fg
                rbg = bgv if bgv else Theme.bg
                if (rfg, rbg, atv) != (cfg, cbg, cat):
                    seq = CSI + "0m"
                    if atv & 1:
                        seq += CSI + "1m"
                    if atv & 2:
                        seq += CSI + "2m"
                    seq += f"{CSI}38;2;{rfg[0]};{rfg[1]};{rfg[2]}m"
                    seq += f"{CSI}48;2;{rbg[0]};{rbg[1]};{rbg[2]}m"
                    out.append(seq)
                    cfg, cbg, cat = rfg, rbg, atv
                out.append(c)
                lastx, lasty = x, y
        return "".join(out)

    def to_lines(self):
        lines = []
        for y in range(self.h):
            parts = []
            cfg = cbg = cat = "INIT"
            for x in range(self.w):
                if self.ch[y][x] == WIDE_CONT:
                    continue
                fgv, bgv, atv = self.fgc[y][x], self.bgc[y][x], self.at[y][x]
                rfg = fgv if fgv else Theme.fg
                rbg = bgv if bgv else Theme.bg
                if (rfg, rbg, atv) != (cfg, cbg, cat):
                    seq = CSI + "0m"
                    if atv & 1:
                        seq += CSI + "1m"
                    if atv & 2:
                        seq += CSI + "2m"
                    seq += f"{CSI}38;2;{rfg[0]};{rfg[1]};{rfg[2]}m"
                    seq += f"{CSI}48;2;{rbg[0]};{rbg[1]};{rbg[2]}m"
                    parts.append(seq)
                    cfg, cbg, cat = rfg, rbg, atv
                parts.append(self.ch[y][x])
            parts.append(RESET)
            lines.append("".join(parts))
        return lines


# ----------------------------------------------------------------------------
# Drawing primitives
# ----------------------------------------------------------------------------
BOX = {"tl": "╭", "tr": "╮", "bl": "╰", "br": "╯", "h": "─", "v": "│"}


def draw_box(scr, x, y, w, h, title="", color=None, tcolor=None,
             right=""):
    if w < 2 or h < 2:
        return
    if color is None:
        color = Theme.box
    if tcolor is None:
        tcolor = Theme.title
    scr.cell(x, y, BOX["tl"], color)
    scr.cell(x + w - 1, y, BOX["tr"], color)
    scr.cell(x, y + h - 1, BOX["bl"], color)
    scr.cell(x + w - 1, y + h - 1, BOX["br"], color)
    for i in range(1, w - 1):
        scr.cell(x + i, y, BOX["h"], color)
        scr.cell(x + i, y + h - 1, BOX["h"], color)
    for j in range(1, h - 1):
        scr.cell(x, y + j, BOX["v"], color)
        scr.cell(x + w - 1, y + j, BOX["v"], color)
    # the right-hand label is placed first so the title can be trimmed
    # around it instead of being overwritten on narrow terminals
    title_max = w - 4
    if right:
        rt = f" {right} "
        rx = x + w - 2 - len(rt)
        if rx > x + 2:
            scr.put(rx, y, rt, Theme.dim)
            title_max = rx - (x + 2) - 1
    if title and title_max > 0:
        t = f" {title} "
        scr.put(x + 2, y, t[:title_max], tcolor, attr=1)


# braille dot bit values, columns: left rows 1,2,3,7 ; right rows 4,5,6,8
BR_LEFT = [0x01, 0x02, 0x04, 0x40]
BR_RIGHT = [0x08, 0x10, 0x20, 0x80]


def braille_graph(scr, x, y, w, h, series, maxval, stops=None,
                  bg=None):
    """Render a braille line/area graph into region (x,y,w,h)."""
    if w <= 0 or h <= 0:
        return
    if stops is None:
        stops = Theme.grad
    cols = w * 2
    rows = h * 4
    data = list(series)[-cols:]
    if len(data) < cols:
        data = [0.0] * (cols - len(data)) + data
    mv = maxval if maxval and maxval > 0 else 1.0
    # dot heights per column
    heights = []
    for v in data:
        f = v / mv
        if f < 0:
            f = 0
        if f > 1:
            f = 1
        heights.append(int(round(f * rows)))
    for cy in range(h):
        for cx in range(w):
            lc = cx * 2
            rc = cx * 2 + 1
            bits = 0
            top_filled = -1
            for r in range(4):
                dot_row = cy * 4 + r  # 0 = top
                dot_from_bottom = rows - 1 - dot_row
                if lc < cols and heights[lc] > dot_from_bottom:
                    bits |= BR_LEFT[r]
                if rc < cols and heights[rc] > dot_from_bottom:
                    bits |= BR_RIGHT[r]
            if bits:
                # color by vertical position in whole graph (flame look)
                vpos = 1.0 - (cy * 4) / max(1, rows - 1)
                col = gradient(vpos, stops)
                scr.cell(x + cx, y + cy, chr(0x2800 + bits), col, bg)
            elif bg is not None:
                scr.cell(x + cx, y + cy, ' ', None, bg)


BLOCKS = [' ', '▏', '▎', '▍', '▌', '▋', '▊', '▉', '█']


def meter(scr, x, y, w, frac, stops=None, empty=None, bg=None):
    """Horizontal gradient meter bar of width w."""
    if w <= 0:
        return
    if stops is None:
        stops = Theme.grad
    if empty is None:
        empty = Theme.faint
    frac = max(0.0, min(1.0, frac))
    filled = frac * w
    full = int(filled)
    for i in range(w):
        t = (i + 0.5) / w
        if i < full:
            scr.cell(x + i, y, '█', gradient(t, stops), bg)
        elif i == full:
            rem = filled - full
            idx = int(rem * 8)
            if idx > 0:
                scr.cell(x + i, y, BLOCKS[idx], gradient(t, stops), bg)
            else:
                scr.cell(x + i, y, '─', empty, bg)
        else:
            scr.cell(x + i, y, '─', empty, bg)


def braille_spark(scr, x, y, w, series, maxval, stops=None, bg=None,
                  color_max=None):
    """One-row braille sparkline: 2 samples & 4 levels per cell.
    Height is scaled to `maxval` (pass a per-row peak to show shape);
    color is scaled to `color_max` (pass absolute capacity to show load).
    A faint baseline is drawn where the value is ~0."""
    if w <= 0:
        return
    if stops is None:
        stops = Theme.grad
    cols = w * 2
    data = list(series)[-cols:]
    if len(data) < cols:
        data = [0.0] * (cols - len(data)) + data
    mv = maxval if maxval and maxval > 0 else 1.0
    cmv = color_max if color_max and color_max > 0 else mv
    for cx in range(w):
        rawl = data[cx * 2]
        rawr = data[cx * 2 + 1]
        vl = max(0.0, min(1.0, rawl / mv))
        vr = max(0.0, min(1.0, rawr / mv))
        cv = max(0.0, min(1.0, max(rawl, rawr) / cmv))
        hl = int(round(vl * 4))
        hr = int(round(vr * 4))
        bits = 0
        for r in range(4):
            if (3 - r) < hl:
                bits |= BR_LEFT[r]
            if (3 - r) < hr:
                bits |= BR_RIGHT[r]
        if bits:
            scr.cell(x + cx, y, chr(0x2800 + bits), gradient(cv, stops), bg)
        else:
            scr.cell(x + cx, y, '⣀', Theme.faint, bg)  # baseline


# ----------------------------------------------------------------------------
# Formatting helpers
# ----------------------------------------------------------------------------
_UNITS = {'B': 1, 'kB': 1e3, 'KB': 1e3, 'MB': 1e6, 'GB': 1e9, 'TB': 1e12,
          'PB': 1e15, 'KiB': 1024, 'MiB': 1024**2, 'GiB': 1024**3,
          'TiB': 1024**4, 'kiB': 1024}

_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[a-zA-Z]|\x1b[()][A-Za-z0-9]')


def clean_line(s):
    """Strip ANSI escapes, expand tabs and drop control chars so raw log
    output can't corrupt the screen buffer or spill past a panel."""
    s = _ANSI_RE.sub('', s).expandtabs(4)
    return ''.join(ch if ch >= ' ' else ' ' for ch in s)


def clip_name(name, w):
    """Fit a container name into w columns, marking truncation with an
    ellipsis so a long name can't eat the table on a narrow terminal."""
    if w <= 0:
        return ""
    if len(name) <= w:
        return name
    return name[:max(0, w - 1)] + "…"


# ranges of Unicode code points rendered two terminal columns wide
_WIDE_RANGES = (
    (0x1100, 0x115F), (0x2329, 0x232A), (0x2E80, 0x303E), (0x3041, 0x33FF),
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xA000, 0xA4CF), (0xAC00, 0xD7A3),
    (0xF900, 0xFAFF), (0xFE10, 0xFE19), (0xFE30, 0xFE6F), (0xFF00, 0xFF60),
    (0xFFE0, 0xFFE6), (0x1F000, 0x1FAFF), (0x20000, 0x3FFFD),
)
_ZERO_RANGES = ((0x0300, 0x036F), (0x200B, 0x200F), (0xFE00, 0xFE0F))
WIDE_CONT = '\x00'   # sentinel: right half of a double-width cell


def char_width(ch):
    cp = ord(ch)
    if cp < 0x300:            # ASCII + Latin-1: always single width
        return 1
    for lo, hi in _ZERO_RANGES:
        if lo <= cp <= hi:
            return 0
    for lo, hi in _WIDE_RANGES:
        if lo <= cp <= hi:
            return 2
    return 1


def parse_size(s):
    if not s:
        return 0.0
    m = re.match(r'\s*([0-9.]+)\s*([A-Za-z]+)', s)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2)
    return val * _UNITS.get(unit, 1)


def parse_pair(s):
    if not s or '/' not in s:
        return 0.0, 0.0
    a, b = s.split('/', 1)
    return parse_size(a), parse_size(b)


def parse_pct(s):
    try:
        return float(s.replace('%', '').strip())
    except (ValueError, AttributeError):
        return 0.0


def human_bytes(n):
    n = float(n)
    for unit in ('B', 'K', 'M', 'G', 'T', 'P'):
        if abs(n) < 1024.0:
            if unit == 'B':
                return f"{int(n)}{unit}"
            return f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}E"


def human_rate(n):
    return human_bytes(n) + "/s"


# ----------------------------------------------------------------------------
# Data model
# ----------------------------------------------------------------------------
class Container:
    def __init__(self, cid):
        self.id = cid
        self.name = ""
        self.image = ""
        self.state = ""
        self.status = ""
        self.command = ""
        self.ports = ""
        self.created = ""
        self.networks = ""
        self.health = ""
        self.compose = ""
        self.ssh_dest = None        # ssh destination it lives on (None=local)
        self.host_label = "local"
        # live stats
        self.cpu = 0.0
        self.mem_pct = 0.0
        self.mem_used = 0.0
        self.mem_limit = 0.0
        self.pids = 0
        self.net_rx = 0.0
        self.net_tx = 0.0
        self.blk_r = 0.0
        self.blk_w = 0.0
        self.net_rx_rate = 0.0
        self.net_tx_rate = 0.0
        self.blk_r_rate = 0.0
        self.blk_w_rate = 0.0
        self._prev_net = None
        self._prev_blk = None
        self._prev_t = None
        self.have_stats = False
        self.cpu_h = collections.deque(maxlen=HIST)
        self.mem_h = collections.deque(maxlen=HIST)
        self.rx_h = collections.deque(maxlen=HIST)
        self.tx_h = collections.deque(maxlen=HIST)

    @property
    def key(self):
        return cont_key(self.id, self.ssh_dest)

    def update_stats(self, d, now):
        self.cpu = parse_pct(d.get("CPUPerc", "0"))
        self.mem_pct = parse_pct(d.get("MemPerc", "0"))
        self.mem_used, self.mem_limit = parse_pair(d.get("MemUsage", ""))
        try:
            self.pids = int(d.get("PIDs", "0"))
        except ValueError:
            self.pids = 0
        rx, tx = parse_pair(d.get("NetIO", ""))
        br, bw = parse_pair(d.get("BlockIO", ""))
        if self._prev_t is not None:
            dt = now - self._prev_t
            if dt > 0:
                self.net_rx_rate = max(0.0, (rx - self._prev_net[0]) / dt)
                self.net_tx_rate = max(0.0, (tx - self._prev_net[1]) / dt)
                self.blk_r_rate = max(0.0, (br - self._prev_blk[0]) / dt)
                self.blk_w_rate = max(0.0, (bw - self._prev_blk[1]) / dt)
        self.net_rx, self.net_tx = rx, tx
        self.blk_r, self.blk_w = br, bw
        self._prev_net = (rx, tx)
        self._prev_blk = (br, bw)
        self._prev_t = now
        self.have_stats = True
        self.cpu_h.append(self.cpu)
        self.mem_h.append(self.mem_pct)
        self.rx_h.append(self.net_rx_rate)
        self.tx_h.append(self.net_tx_rate)


class Model:
    def __init__(self):
        self.lock = threading.Lock()
        self.conts = {}          # id -> Container
        self.order = []          # id list from ps
        self.docker_ver = ""
        self.host = ""
        self.n_images = 0
        self.err = ""
        self.refresh_evt = threading.Event()
        self.host_stats = {}   # ssh dest ("" = local) -> per-host stats dict
        self.errs = {}         # ssh dest ("" = local) -> last collector error
        self.active_dest = None
        # host metrics
        self.ncpu = os.cpu_count() or 1
        self.cpu_total = 0.0
        self.cpu_cores = []
        self.cpu_h = collections.deque(maxlen=HIST)
        self.mem_total = 0
        self.mem_used = 0
        self.mem_pct = 0.0
        self.mem_h = collections.deque(maxlen=HIST)
        self.swap_total = 0
        self.swap_used = 0
        self.load = (0.0, 0.0, 0.0)
        self._prev_cpu = None
        self._prev_cores = None

    def snapshot(self):
        with self.lock:
            return [self.conts[c] for c in self.order if c in self.conts]

    def _entry(self, ssh_dest=None):
        # per-host stats entry (created on first use). Holds everything the
        # single-host fields below used to hold, one set per ssh destination.
        key = ssh_dest or ""
        e = self.host_stats.get(key)
        if e is None:
            e = {
                "hostname": "", "docker_ver": "", "n_images": 0,
                "ncpu": os.cpu_count() or 1,
                "cpu_total": 0.0, "cpu_cores": [],
                "cpu_h": collections.deque(maxlen=HIST),
                "mem_total": 0, "mem_used": 0, "mem_pct": 0.0,
                "mem_h": collections.deque(maxlen=HIST),
                "swap_total": 0, "swap_used": 0,
                "load": (0.0, 0.0, 0.0),
                "_prev_cpu": None, "_prev_cores": None,
            }
            self.host_stats[key] = e
        return e

    def sync_host_view(self, container=None):
        """Mirror the active host's stats into the legacy single-host
        fields the renderer reads. Active = the selected container's
        host, else the first configured host. No-op without host_stats
        (e.g. tests that populate the legacy fields directly)."""
        if not self.host_stats:
            return
        dest = None
        if container is not None and getattr(container, "ssh_dest", None) \
                and container.ssh_dest in self.host_stats:
            dest = container.ssh_dest
        elif SSH_DESTS and SSH_DESTS[0] in self.host_stats:
            dest = SSH_DESTS[0]
        elif "" in self.host_stats:
            dest = ""
        else:
            dest = next(iter(self.host_stats))
        e = self.host_stats[dest]
        self.active_dest = dest or None
        self.host = e["hostname"]
        self.docker_ver = e["docker_ver"]
        self.n_images = e["n_images"]
        self.ncpu = e["ncpu"] or 1
        self.cpu_total = e["cpu_total"]
        self.cpu_cores = e["cpu_cores"]
        self.cpu_h = e["cpu_h"]
        self.mem_total = e["mem_total"]
        self.mem_used = e["mem_used"]
        self.mem_pct = e["mem_pct"]
        self.mem_h = e["mem_h"]
        self.swap_total = e["swap_total"]
        self.swap_used = e["swap_used"]
        self.load = e["load"]
        self.err = self.errs.get(dest, "")

    def host_ncpu(self, ssh_dest=None):
        e = self.host_stats.get(ssh_dest or "")
        if e and e.get("ncpu"):
            return e["ncpu"]
        return self.ncpu

    def reset_data(self):
        """Clear all collected data (used when switching hosts)."""
        with self.lock:
            self.conts.clear()
            self.order.clear()
            self.host_stats.clear()
            self.errs.clear()
            self.err = ""
            self.active_dest = None
            self.docker_ver = ""
            self.host = ""
            self.n_images = 0
            self.ncpu = os.cpu_count() or 1
            self.cpu_total = 0.0
            self.cpu_cores = []
            self.cpu_h = collections.deque(maxlen=HIST)
            self.mem_total = 0
            self.mem_used = 0
            self.mem_pct = 0.0
            self.mem_h = collections.deque(maxlen=HIST)
            self.swap_total = 0
            self.swap_used = 0
            self.load = (0.0, 0.0, 0.0)
            self._prev_cpu = None
            self._prev_cores = None


# ----------------------------------------------------------------------------
# Collectors (threads)
# ----------------------------------------------------------------------------
def _wait_poll(stop, refresh_evt, timeout):
    if refresh_evt is None:
        stop.wait(timeout)
    elif refresh_evt.wait(timeout):
        refresh_evt.clear()


def run_json_lines(args):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
    except Exception as e:
        return None, str(e)
    if p.returncode != 0:
        return None, (p.stderr.strip() or f"exit {p.returncode}")
    out = []
    for line in p.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out, ""


def ps_loop(model, stop, ssh_dest=None, refresh_evt=None):
    while not stop.is_set():
        rows, err = run_json_lines(wrap_docker(
            ["ps", "-a", "--no-trunc", "--format", "{{json .}}"], ssh_dest))
        with model.lock:
            if not _dest_active(ssh_dest):
                pass
            elif err:
                model.errs[ssh_dest or ""] = err
                if len(SSH_DESTS) <= 1:
                    model.err = err
            elif rows is not None:
                model.errs.pop(ssh_dest or "", None)
                if len(SSH_DESTS) <= 1:
                    model.err = ""
                seen = []
                for r in rows:
                    cid = r.get("ID", "")[:12]
                    if not cid:
                        continue
                    key = cont_key(cid, ssh_dest)
                    seen.append(key)
                    c = model.conts.get(key)
                    if c is None:
                        c = Container(cid)
                        c.ssh_dest = ssh_dest
                        c.host_label = ssh_dest_label(ssh_dest)
                        model.conts[key] = c
                    c.name = r.get("Names", "")
                    c.image = r.get("Image", "")
                    c.state = r.get("State", "")
                    c.status = r.get("Status", "")
                    c.command = r.get("Command", "").strip('"')
                    c.ports = r.get("Ports", "")
                    c.created = r.get("CreatedAt", "")
                    c.networks = r.get("Networks", "")
                    c.health = r.get("HealthStatus", "")
                    labels = r.get("Labels", "")
                    m = re.search(r'com\.docker\.compose\.project=([^,]+)',
                                  labels)
                    c.compose = m.group(1) if m else ""
                # replace only this host's slice of the order list so
                # concurrent per-host loops don't clobber each other
                model.order = [k for k in model.order
                               if key_dest(k) != ssh_dest] + seen
                # drop removed containers of this host
                for key in list(model.conts):
                    if model.conts[key].ssh_dest == ssh_dest \
                            and key not in seen:
                        del model.conts[key]
        _wait_poll(stop, refresh_evt, 2.0)


def stats_loop(model, stop, ssh_dest=None, refresh_evt=None):
    while not stop.is_set():
        rows, err = run_json_lines(wrap_docker(
            ["stats", "--no-stream", "--format", "{{json .}}"], ssh_dest))
        now = time.time()
        if rows is not None:
            with model.lock:
                if not _dest_active(ssh_dest):
                    rows = []
                for r in rows:
                    cid = r.get("ID", "")[:12]
                    if not cid:
                        continue
                    key = cont_key(cid, ssh_dest)
                    c = model.conts.get(key)
                    if c is None:
                        c = Container(cid)
                        c.ssh_dest = ssh_dest
                        c.host_label = ssh_dest_label(ssh_dest)
                        c.name = r.get("Name", "")
                        model.conts[key] = c
                        if key not in model.order:
                            model.order.append(key)
                    c.update_stats(r, now)
                # zero out stats for non-running to avoid stale graphs
                running_ids = {cont_key(r.get("ID", "")[:12], ssh_dest)
                               for r in rows}
                for key, c in model.conts.items():
                    if c.ssh_dest == ssh_dest and key not in running_ids \
                            and c.state != "running":
                        c.cpu = 0.0
        _wait_poll(stop, refresh_evt, 0.3)


def meta_loop(model, stop, ssh_dest=None):
    while not stop.is_set():
        try:
            p = subprocess.run(
                wrap_docker(["version", "--format", "{{.Server.Version}}"],
                            ssh_dest),
                capture_output=True, text=True, timeout=10,
                stdin=subprocess.DEVNULL)
            ver = p.stdout.strip()
        except Exception:
            ver = ""
        try:
            pi = subprocess.run(wrap_docker(["images", "-q"], ssh_dest),
                                capture_output=True, text=True, timeout=10,
                                stdin=subprocess.DEVNULL)
            nimg = len([x for x in pi.stdout.splitlines() if x.strip()])
        except Exception:
            nimg = 0
        with model.lock:
            if _dest_active(ssh_dest):
                e = model._entry(ssh_dest)
                e["docker_ver"] = ver
                e["n_images"] = nimg
                if not ssh_dest:
                    # local hostname; remote hostnames arrive via update_host
                    e["hostname"] = (os.uname().nodename
                                     if hasattr(os, "uname") else "")
                if len(SSH_DESTS) <= 1:
                    model.docker_ver = e["docker_ver"]
                    model.n_images = e["n_images"]
                    model.host = e["hostname"]
        stop.wait(10.0)


_HOST_PROC_FILES = ["/proc/stat", "/proc/meminfo", "/proc/loadavg",
                    "/proc/sys/kernel/hostname"]
_MEMINFO_RE = re.compile(r"^(\w+):\s+(\d+)\s*kB")
_LOADAVG_RE = re.compile(
    r"^(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)"
    r"\s+\d+/\d+\s+\d+\s*$")


def fetch_host_text(ssh_dest=None):
    """Concatenated /proc/stat+meminfo+loadavg+hostname, from this
    machine or from a remote host over ssh (one call, parsed apart)."""
    if ssh_dest:
        try:
            p = subprocess.run(ssh_argv(ssh_dest) + ["cat"] + _HOST_PROC_FILES,
                               capture_output=True, text=True, timeout=15,
                               stdin=subprocess.DEVNULL)
            return p.stdout or ""
        except Exception:
            return ""
    out = []
    for path in _HOST_PROC_FILES:
        try:
            with open(path) as f:
                out.append(f.read())
        except OSError:
            pass
    return "".join(out)


def parse_host_text(text):
    cores = {}
    total = None
    mem = {}
    load = (0.0, 0.0, 0.0)
    hostname = ""
    for line in (text or "").splitlines():
        if line.startswith("cpu"):
            parts = line.split()
            try:
                vals = list(map(int, parts[1:8]))
            except (ValueError, IndexError):
                continue
            if len(vals) < 7:
                continue
            idle = vals[3] + vals[4]
            tot = sum(vals)
            if parts[0] == "cpu":
                total = (idle, tot)
            else:
                cores[parts[0]] = (idle, tot)
            continue
        m = _MEMINFO_RE.match(line)
        if m:
            mem[m.group(1)] = int(m.group(2)) * 1024
            continue
        m = _LOADAVG_RE.match(line)
        if m:
            load = (float(m.group(1)), float(m.group(2)),
                    float(m.group(3)))
            continue
        s = line.strip()
        if s and ":" not in s and not s[0].isdigit():
            hostname = s  # trailing /proc/sys/kernel/hostname line
    return {"total": total, "cores": cores, "mem": mem, "load": load,
            "hostname": hostname}


def read_proc_stat():
    parsed = parse_host_text(fetch_host_text(None))
    return parsed["total"], parsed["cores"]


def update_host(model):
    dests = list(SSH_DESTS) if SSH_DESTS else [None]
    for dest in dests:
        parsed = parse_host_text(fetch_host_text(dest))
        total, cores, mem = parsed["total"], parsed["cores"], parsed["mem"]
        with model.lock:
            if dest not in (SSH_DESTS or [None]):
                continue
            e = model._entry(dest)
            if parsed["hostname"]:
                e["hostname"] = parsed["hostname"]
            if total and e["_prev_cpu"]:
                di = total[0] - e["_prev_cpu"][0]
                dt = total[1] - e["_prev_cpu"][1]
                if dt > 0:
                    e["cpu_total"] = max(
                        0.0, min(100.0, 100.0 * (1 - di / dt)))
                    e["cpu_h"].append(e["cpu_total"])
            e["_prev_cpu"] = total
            if cores:
                e["ncpu"] = len(cores)
            if cores and e["_prev_cores"]:
                usage = []
                for k in sorted(cores, key=lambda s: int(s[3:])):
                    if k in e["_prev_cores"]:
                        di = cores[k][0] - e["_prev_cores"][k][0]
                        dt = cores[k][1] - e["_prev_cores"][k][1]
                        usage.append(max(0.0, min(100.0,
                                                  100.0 * (1 - di / dt)))
                                     if dt > 0 else 0.0)
                e["cpu_cores"] = usage
            e["_prev_cores"] = cores
            if mem:
                e["mem_total"] = mem.get("MemTotal", 0)
                avail = mem.get("MemAvailable", mem.get("MemFree", 0))
                e["mem_used"] = e["mem_total"] - avail
                e["mem_pct"] = (100.0 * e["mem_used"] / e["mem_total"]
                                if e["mem_total"] else 0.0)
                e["mem_h"].append(e["mem_pct"])
                e["swap_total"] = mem.get("SwapTotal", 0)
                e["swap_used"] = e["swap_total"] - mem.get("SwapFree", 0)
            e["load"] = parsed["load"]
    # mirror the first host into the legacy fields (render re-syncs to
    # the selected container's host every frame via sync_host_view)
    first = model.host_stats.get(dests[0] or "")
    if first is not None:
        model.host = first["hostname"]
        model.ncpu = first["ncpu"] or model.ncpu
        model.cpu_total = first["cpu_total"]
        model.cpu_cores = first["cpu_cores"]
        model.cpu_h = first["cpu_h"]
        model.mem_total = first["mem_total"]
        model.mem_used = first["mem_used"]
        model.mem_pct = first["mem_pct"]
        model.mem_h = first["mem_h"]
        model.swap_total = first["swap_total"]
        model.swap_used = first["swap_used"]
        model.load = first["load"]
        model._prev_cpu = first["_prev_cpu"]
        model._prev_cores = first["_prev_cores"]


def host_loop(model, stop):
    # background: over ssh each fetch costs a round-trip per host, which
    # must not stall the UI loop (update_host itself stays synchronous
    # for --selftest and tests)
    while not stop.is_set():
        update_host(model)
        stop.wait(1.0)


# ----------------------------------------------------------------------------
# Docker actions
# ----------------------------------------------------------------------------
def docker_action(action, cid, name, toast, ssh_dest=None):
    if DEMO:
        toast(f"{action} {name} — demo mode, no real action", Theme.info)
        return
    def run():
        args = wrap_docker({
            "start": ["start", cid],
            "stop": ["stop", cid],
            "restart": ["restart", cid],
            "pause": ["pause", cid],
            "unpause": ["unpause", cid],
            "kill": ["kill", cid],
            "remove": ["rm", "-f", cid],
        }[action], ssh_dest)
        try:
            p = subprocess.run(args, capture_output=True, text=True,
                               timeout=60, stdin=subprocess.DEVNULL)
            if p.returncode == 0:
                toast(f"{action} {name}: ok", Theme.ok)
            else:
                toast(f"{action} {name}: {p.stderr.strip()[:60]}", Theme.bad)
        except Exception as e:
            toast(f"{action} {name}: {e}", Theme.bad)
    threading.Thread(target=run, daemon=True).start()


def get_logs(cid, tail=500, timestamps=True, ssh_dest=None):
    if DEMO:
        return list(_DEMO["logs"].get(cid, ["(no logs)"]))[-tail:]
    args = wrap_docker(["logs", "--tail", str(tail)], ssh_dest)
    if timestamps:
        args.append("--timestamps")
    args.append(cid)
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL)
        text = p.stdout + p.stderr
        return text.splitlines() or ["(no output)"]
    except Exception as e:
        return [f"error: {e}"]


def get_inspect(cid, ssh_dest=None):
    if DEMO:
        return json.dumps([_demo_inspect(cid)], indent=4).splitlines()
    try:
        p = subprocess.run(wrap_docker(["inspect", cid], ssh_dest),
                           capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL)
        return p.stdout.splitlines() or ["(empty)"]
    except Exception as e:
        return [f"error: {e}"]


def inspect_json(cid, ssh_dest=None):
    if DEMO:
        return _demo_inspect(cid)
    try:
        p = subprocess.run(wrap_docker(["inspect", cid], ssh_dest),
                           capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL)
        data = json.loads(p.stdout)
        return data[0] if data else None
    except Exception:
        return None


def list_container_dir(cid, path, ssh_dest=None):
    """Return (entries, error). Each entry is (name, is_dir). Uses `ls`
    inside the container; degrades gracefully if ls is absent."""
    if DEMO:
        return _demo_fs(path), ""
    script = ("LC_ALL=C ls -Ap --group-directories-first -- %s 2>/dev/null "
              "|| LC_ALL=C ls -Ap -- %s") % (_shq(path), _shq(path))
    try:
        p = subprocess.run(
            wrap_docker(["exec", cid, "sh", "-c", script], ssh_dest),
            capture_output=True, text=True, timeout=15,
            stdin=subprocess.DEVNULL)
    except Exception as e:
        return [], str(e)
    if p.returncode != 0:
        err = p.stderr.strip() or "cannot read directory"
        return [], err
    entries = []
    for line in p.stdout.splitlines():
        if not line:
            continue
        is_dir = line.endswith("/")
        name = line[:-1] if is_dir else line
        entries.append((name, is_dir))
    return entries, ""


def _shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


def copy_to_clipboard(text):
    """OSC 52 clipboard write (works over ssh in supporting terminals).
    Returns True if the escape was emitted."""
    try:
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        sys.stdout.write("\x1b]52;c;" + payload + "\x07")
        sys.stdout.flush()
        return True
    except Exception:
        return False


def _norm_path(base, name):
    if name == "..":
        if base in ("/", ""):
            return "/"
        return "/" + "/".join(base.strip("/").split("/")[:-1])
    joined = (base.rstrip("/") + "/" + name) if base != "/" else "/" + name
    return joined or "/"


def build_network_view(cid, name, model, ssh_dest=None):
    """Build scrollable lines describing the container's network setup,
    an ASCII topology, and a copy-pasteable Mermaid diagram."""
    info = inspect_json(cid, ssh_dest)
    lines = []
    if not info:
        return ["(could not inspect container)"]
    ns = info.get("NetworkSettings", {}) or {}
    nets = ns.get("Networks", {}) or {}
    ports = ns.get("Ports", {}) or {}

    lines.append(f"container : {name}")
    lines.append(f"id        : {cid}")
    lines.append("")

    # gather peers per network via `docker network inspect`
    peers_by_net = {}
    for net in nets:
        peers_by_net[net] = _network_peers(net, cid, ssh_dest)

    lines.append("── networks ──")
    for net, ncfg in nets.items():
        ip = ncfg.get("IPAddress") or "-"
        gw = ncfg.get("Gateway") or "-"
        mac = ncfg.get("MacAddress") or "-"
        aliases = ncfg.get("Aliases") or []
        lines.append(f"● {net}")
        lines.append(f"    ip {ip}   gw {gw}   mac {mac}")
        if aliases:
            lines.append(f"    aliases: {', '.join(aliases)}")
        peers = peers_by_net.get(net, [])
        others = [p for p in peers if p[0] != cid[:12]]
        if others:
            lines.append(f"    peers ({len(others)}):")
            for pid, pname, pip in others:
                lines.append(f"      ├ {pname}  {pip}")
        lines.append("")

    # ports
    pub = []
    for cport, binds in (ports or {}).items():
        if binds:
            for b in binds:
                hip = b.get("HostIp", "")
                hport = b.get("HostPort", "")
                pub.append(f"{hip}:{hport} → {cport}")
        else:
            pub.append(f"(exposed) {cport}")
    lines.append("── ports ──")
    lines.extend(["  " + p for p in pub] or ["  (none published)"])
    lines.append("")

    # ASCII topology
    lines.append("── topology ──")
    short = name if len(name) <= 22 else name[:21] + "…"
    for net, ncfg in nets.items():
        ip = ncfg.get("IPAddress") or "-"
        lines.append(f"  [{short}] ─({ip})─ «{net}»")
        for pid, pname, pip in peers_by_net.get(net, []):
            if pid == cid[:12]:
                continue
            lines.append(f"        «{net}» ─({pip})─ [{pname}]")
    lines.append("")

    # Mermaid diagram (copy/paste into any mermaid renderer)
    lines.append("── mermaid ──")
    lines.append("graph LR")
    node_self = "C_" + re.sub(r'\W', '_', cid[:12])
    lines.append(f'  {node_self}["🧊 {name}"]')
    seen_nodes = set()
    for i, (net, ncfg) in enumerate(nets.items()):
        nnode = f"N{i}"
        lines.append(f'  {nnode}(["🌐 {net}"])')
        ip = ncfg.get("IPAddress") or ""
        lines.append(f'  {node_self} -->|"{ip}"| {nnode}')
        for pid, pname, pip in peers_by_net.get(net, []):
            if pid == cid[:12]:
                continue
            pnode = "P_" + re.sub(r'\W', '_', pid)
            if pnode not in seen_nodes:
                lines.append(f'  {pnode}["{pname}"]')
                seen_nodes.add(pnode)
            lines.append(f'  {nnode} -->|"{pip}"| {pnode}')
    return lines


def _network_peers(net, self_cid, ssh_dest=None):
    """Return [(short_id, name, ipv4), ...] for containers on `net`."""
    if DEMO:
        return _demo_peers(net)
    try:
        p = subprocess.run(
            wrap_docker(["network", "inspect", net], ssh_dest),
            capture_output=True, text=True, timeout=15,
            stdin=subprocess.DEVNULL)
        data = json.loads(p.stdout)
    except Exception:
        return []
    if not data:
        return []
    out = []
    for full_id, c in (data[0].get("Containers") or {}).items():
        ip = (c.get("IPv4Address") or "").split("/")[0] or "-"
        out.append((full_id[:12], c.get("Name", full_id[:12]), ip))
    out.sort(key=lambda t: t[1])
    return out


# ----------------------------------------------------------------------------
# Input
# ----------------------------------------------------------------------------
KEY_MAP = {
    "\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left",
    "\x1bOA": "up", "\x1bOB": "down", "\x1bOC": "right", "\x1bOD": "left",
    "\x1b[5~": "pgup", "\x1b[6~": "pgdn",
    "\x1b[H": "home", "\x1b[F": "end", "\x1b[1~": "home", "\x1b[4~": "end",
    "\r": "enter", "\n": "enter", "\x7f": "bksp", "\x08": "bksp",
    "\x1b": "esc", "\t": "tab",
}


def read_keys(timeout):
    r, _, _ = select.select([sys.stdin.fileno()], [], [], timeout)
    if not r:
        return []
    try:
        data = os.read(sys.stdin.fileno(), 1024).decode("utf-8", "replace")
    except OSError:
        return []
    keys = []
    i = 0
    while i < len(data):
        if data[i] == "\x1b":
            matched = None
            for length in (4, 3, 2):
                chunk = data[i:i + length]
                if chunk in KEY_MAP:
                    matched = (KEY_MAP[chunk], length)
                    break
            if matched:
                keys.append(matched[0])
                i += matched[1]
                continue
            keys.append("esc")
            i += 1
            continue
        ch = data[i]
        keys.append(KEY_MAP.get(ch, ch))
        i += 1
    return keys


# ----------------------------------------------------------------------------
# Sorting
# ----------------------------------------------------------------------------
SORT_FIELDS = [
    ("cpu", lambda c: c.cpu),
    ("mem", lambda c: c.mem_pct),
    ("name", lambda c: c.name.lower()),
    ("state", lambda c: c.state),
    ("net", lambda c: c.net_rx_rate + c.net_tx_rate),
    ("pids", lambda c: c.pids),
]


def state_color(state):
    return {"running": Theme.ok, "exited": Theme.bad, "paused": Theme.paused,
            "restarting": Theme.warn, "created": Theme.info,
            "dead": Theme.bad}.get(state, Theme.dim)


# ----------------------------------------------------------------------------
# The application
# ----------------------------------------------------------------------------
class App:
    def __init__(self, model):
        self.model = model
        self.sel = 0
        self.top = 0            # scroll offset for table
        self.sort_i = 0
        self.reverse = True
        # default: running containers only (show_all=1 in config to
        # remember the all-containers view across launches)
        self.show_all = load_config_values().get("show_all") == "1"
        self.filter = ""
        self.mode = "normal"   # normal | filter | confirm | logs | inspect | help | hostpick
        self.confirm = None    # (action, cid, name, ssh_dest)
        self.overlay_lines = []
        self.overlay_off = 0
        self.overlay_maxoff = 0
        self.overlay_title = ""
        self.wrap = False        # wrap long lines in text overlays
        self.hoff = 0            # horizontal scroll when unwrapped
        self.toast_msg = ""
        self.toast_col = None
        self.toast_t = 0
        self.prev_screen = None
        self.visible = []
        self.force_redraw = False
        # live panel logs cache (fetched off the render thread)
        self.log_lock = threading.Lock()
        self.log_cache = {}      # cid -> list[str]
        self.log_fetch_t = {}    # cid -> monotonic ts of last fetch
        self.log_fetching = set()
        # filesystem browser state
        self.fs_cid = None
        self.fs_dest = None
        self.fs_name = ""
        self.fs_path = "/"
        self.fs_items = []       # [(name, is_dir)]
        self.fs_sel = 0
        self.fs_off = 0
        self.fs_err = ""
        # host picker (H) state
        self.host_options = []   # [(label, [dests])]
        self.host_sel = 0
        # request for the main loop to perform a terminal-suspending action
        self.request = None      # ("shell", cid, name, ssh_dest) | ("switchhost", dests, label)

    def ensure_panel_logs(self, cid, tail=200, interval=2.0, ssh_dest=None):
        """Kick off a background log fetch for cid if stale/missing."""
        key = cont_key(cid, ssh_dest)
        now = time.monotonic()
        with self.log_lock:
            if key in self.log_fetching:
                return
            last = self.log_fetch_t.get(key, 0)
            if key in self.log_cache and now - last < interval:
                return
            self.log_fetching.add(key)

        def run():
            lines = get_logs(cid, tail=tail, timestamps=False,
                             ssh_dest=ssh_dest)
            with self.log_lock:
                self.log_cache[key] = lines
                self.log_fetch_t[key] = time.monotonic()
                self.log_fetching.discard(key)
        threading.Thread(target=run, daemon=True).start()

    def panel_logs(self, key):
        with self.log_lock:
            return self.log_cache.get(key)

    def set_toast(self, msg, col=None):
        self.toast_msg = msg
        self.toast_col = col if col else Theme.accent
        self.toast_t = time.time()

    def cycle_theme(self, step):
        i = THEME_ORDER.index(Theme.name) if Theme.name in THEME_ORDER else 0
        name = THEME_ORDER[(i + step) % len(THEME_ORDER)]
        set_theme(name)
        save_config(name)
        self.force_redraw = True
        self.set_toast(f"theme: {name}", Theme.title)

    # -- data view -------------------------------------------------------
    def compute_visible(self):
        conts = self.model.snapshot()
        if not self.show_all:
            conts = [c for c in conts if c.state == "running"]
        if self.filter:
            f = self.filter.lower()
            conts = [c for c in conts if f in c.name.lower()
                     or f in c.image.lower() or f in c.id.lower()
                     or f in c.host_label.lower()
                     or (c.ssh_dest and f in c.ssh_dest.lower())
                     or f in c.compose.lower()]
        name, keyf = SORT_FIELDS[self.sort_i]
        conts.sort(key=keyf, reverse=self.reverse)
        self.visible = conts
        if self.sel >= len(conts):
            self.sel = max(0, len(conts) - 1)
        return conts

    def selected(self):
        if 0 <= self.sel < len(self.visible):
            return self.visible[self.sel]
        return None

    # -- input -----------------------------------------------------------
    def handle(self, key):
        if self.mode == "filter":
            self._handle_filter(key)
            return True
        if self.mode == "confirm":
            self._handle_confirm(key)
            return True
        if self.mode == "files":
            self._handle_files(key)
            return True
        if self.mode == "hostpick":
            self._handle_hostpick(key)
            return True
        if self.mode in ("logs", "inspect", "help", "net"):
            self._handle_overlay(key)
            return True
        return self._handle_normal(key)

    def _handle_normal(self, key):
        n = len(self.visible)
        if key in ("q", "Q"):
            return False
        elif key in ("up", "k"):
            self.sel = max(0, self.sel - 1)
        elif key in ("down", "j"):
            self.sel = min(n - 1, self.sel + 1) if n else 0
        elif key == "pgup":
            self.sel = max(0, self.sel - 10)
        elif key == "pgdn":
            self.sel = min(n - 1, self.sel + 10) if n else 0
        elif key in ("home", "g"):
            self.sel = 0
        elif key in ("end", "G"):
            self.sel = max(0, n - 1)
        elif key == "o":
            self.sort_i = (self.sort_i + 1) % len(SORT_FIELDS)
        elif key == "O":
            self.reverse = not self.reverse
        elif key == "]":
            self.sort_i = (self.sort_i + 1) % len(SORT_FIELDS)
        elif key == "[":
            self.sort_i = (self.sort_i - 1) % len(SORT_FIELDS)
        elif key == "t":
            self.cycle_theme(1)
        elif key in ("a", " "):
            self.show_all = not self.show_all
            save_config(show_all="1" if self.show_all else "0")
        elif key == "r":
            if DEMO:
                self.set_toast("refresh: demo mode", Theme.info)
            else:
                self.model.refresh_evt.set()
                c = self.selected()
                if c is not None:
                    with self.log_lock:
                        self.log_fetch_t[c.key] = 0
                self.force_redraw = True
                self.set_toast("refreshing\u2026", Theme.info)
        elif key in ("y", "Y"):
            c = self.selected()
            if c is not None:
                text = c.id if key == "y" else c.name
                what = "id" if key == "y" else "name"
                if copy_to_clipboard(text):
                    self.set_toast(f"copied {what}: {text}", Theme.ok)
                else:
                    self.set_toast("clipboard unavailable", Theme.bad)
        elif key == "\x0c":  # Ctrl+L
            self.force_redraw = True
        elif key == "/":
            self.mode = "filter"
        elif key in ("l", "enter"):
            c = self.selected()
            if c:
                self.overlay_lines = get_logs(c.id, ssh_dest=c.ssh_dest)
                self.overlay_off = max(0, len(self.overlay_lines) - 1)
                self.overlay_title = f"logs: {c.name}"
                self.mode = "logs"
                self.overlay_bottom = True
        elif key == "i":
            c = self.selected()
            if c:
                self.overlay_lines = get_inspect(c.id, ssh_dest=c.ssh_dest)
                self.overlay_off = 0
                self.overlay_title = f"inspect: {c.name}"
                self.mode = "inspect"
                self.overlay_bottom = False
        elif key == "n":
            c = self.selected()
            if c:
                self.overlay_lines = build_network_view(
                    c.id, c.name, self.model, c.ssh_dest)
                self.overlay_off = 0
                self.overlay_title = f"network: {c.name}"
                self.mode = "net"
                self.overlay_bottom = False
        elif key == "f":
            c = self.selected()
            if c:
                self.open_files(c)
        elif key in ("s", "e"):
            c = self.selected()
            if c and c.state == "running":
                self.request = ("shell", c.id, c.name, c.ssh_dest)
            elif c:
                self.set_toast("shell: container not running", Theme.warn)
        elif key == "H":
            self.open_hostpick()
        elif key == "?":
            self.overlay_off = 0
            self.mode = "help"
        elif key == "p":
            self._action_key("P")
        elif key in ("S", "T", "R", "P", "K", "D"):
            self._action_key(key)
        return True

    # -- host picker (H) ------------------------------------------------
    def open_hostpick(self):
        if DEMO:
            self.set_toast("host switch disabled in demo mode", Theme.warn)
            return
        entries = ssh_config_entries()
        options = build_host_options(entries)
        known = {d for _, ds in options for d in ds}
        extra = [d for d in SSH_DESTS if d not in known]
        if extra:
            # hosts given explicitly on the CLI may not be in ssh_config
            all_dests = [a for a, _ in entries]
            pos = next((i for i, (_, ds) in enumerate(options)
                        if ds == all_dests and len(all_dests) > 1),
                       len(options))
            for d in extra:
                options.insert(pos, (ssh_dest_label(d), [d]))
                pos += 1
        self.host_options = options
        self.host_sel = 0
        for i, (_, ds) in enumerate(options):
            if list(ds) == list(SSH_DESTS):
                self.host_sel = i
                break
        self.mode = "hostpick"

    def _handle_hostpick(self, key):
        n = len(self.host_options)
        if key in ("esc", "q"):
            self.mode = "normal"
        elif key in ("up", "k"):
            self.host_sel = max(0, self.host_sel - 1)
        elif key in ("down", "j"):
            self.host_sel = min(n - 1, self.host_sel + 1) if n else 0
        elif key == "pgup":
            self.host_sel = max(0, self.host_sel - 10)
        elif key == "pgdn":
            self.host_sel = min(n - 1, self.host_sel + 10) if n else 0
        elif key in ("home", "g"):
            self.host_sel = 0
        elif key in ("end", "G"):
            self.host_sel = max(0, n - 1)
        elif len(key) == 1 and key.isdigit() and 1 <= int(key) <= n:
            self.host_sel = int(key) - 1
        elif key == "enter" and n:
            label, dests = self.host_options[self.host_sel]
            self.mode = "normal"
            if list(dests) == list(SSH_DESTS):
                self.set_toast(f"already on {label}", Theme.info)
            else:
                self.request = ("switchhost", list(dests), label)

    # -- filesystem browser ---------------------------------------------
    def open_files(self, c):
        if c.state != "running":
            self.set_toast("files: container not running", Theme.warn)
            return
        self.fs_cid = c.id
        self.fs_dest = c.ssh_dest
        self.fs_name = c.name
        self.fs_path = "/"
        self.fs_sel = 0
        self.fs_off = 0
        self._load_fs()
        self.mode = "files"

    def _load_fs(self):
        items, err = list_container_dir(self.fs_cid, self.fs_path,
                                      self.fs_dest)
        self.fs_err = err
        if self.fs_path != "/":
            items = [("..", True)] + items
        self.fs_items = items
        self.fs_sel = min(self.fs_sel, max(0, len(items) - 1))
        self.fs_off = 0

    def _handle_files(self, key):
        n = len(self.fs_items)
        if key in ("esc", "q", "f"):
            self.mode = "normal"
        elif key in ("up", "k"):
            self.fs_sel = max(0, self.fs_sel - 1)
        elif key in ("down", "j"):
            self.fs_sel = min(n - 1, self.fs_sel + 1) if n else 0
        elif key == "pgup":
            self.fs_sel = max(0, self.fs_sel - 15)
        elif key == "pgdn":
            self.fs_sel = min(n - 1, self.fs_sel + 15) if n else 0
        elif key in ("home", "g"):
            self.fs_sel = 0
        elif key in ("end", "G"):
            self.fs_sel = max(0, n - 1)
        elif key in ("left", "bksp"):
            if self.fs_path != "/":
                self.fs_path = _norm_path(self.fs_path, "..")
                self.fs_sel = 0
                self._load_fs()
        elif key in ("enter", "right"):
            if 0 <= self.fs_sel < n:
                name, is_dir = self.fs_items[self.fs_sel]
                if is_dir:
                    self.fs_path = _norm_path(self.fs_path, name)
                    self.fs_sel = 0
                    self._load_fs()
        elif key == "s":  # shell into container at current path
            self.request = ("shell", self.fs_cid, self.fs_name,
                            self.fs_dest)
            self.mode = "normal"

    def _action_key(self, key):
        c = self.selected()
        if not c:
            return
        if key == "S":
            docker_action("start", c.id, c.name, self.set_toast,
                          c.ssh_dest)
        elif key == "R":
            docker_action("restart", c.id, c.name, self.set_toast,
                          c.ssh_dest)
        elif key == "P":
            act = "unpause" if c.state == "paused" else "pause"
            docker_action(act, c.id, c.name, self.set_toast, c.ssh_dest)
        elif key == "T":
            self.confirm = ("stop", c.id, c.name, c.ssh_dest)
            self.mode = "confirm"
        elif key == "K":
            self.confirm = ("kill", c.id, c.name, c.ssh_dest)
            self.mode = "confirm"
        elif key == "D":
            self.confirm = ("remove", c.id, c.name, c.ssh_dest)
            self.mode = "confirm"

    def _handle_filter(self, key):
        if key == "enter":
            self.mode = "normal"
        elif key == "esc":
            self.filter = ""
            self.mode = "normal"
        elif key == "bksp":
            self.filter = self.filter[:-1]
        elif len(key) == 1 and key.isprintable():
            self.filter += key

    def _handle_confirm(self, key):
        if key in ("y", "Y", "enter"):
            action, cid, name, ssh_dest = (list(self.confirm) + [None])[:4]
            docker_action(action, cid, name, self.set_toast, ssh_dest)
            self.mode = "normal"
            self.confirm = None
        elif key in ("n", "N", "esc", "q"):
            self.mode = "normal"
            self.confirm = None

    def _handle_overlay(self, key):
        page = 20
        toggle = {"logs": "l", "inspect": "i", "net": "n"}.get(self.mode)
        if key in ("esc", "q") or (toggle and key == toggle):
            self.mode = "normal"
        elif key in ("up", "k"):
            self.overlay_off -= 1
        elif key in ("down", "j"):
            self.overlay_off += 1
        elif key == "pgup":
            self.overlay_off -= page
        elif key == "pgdn":
            self.overlay_off += page
        elif key in ("home", "g"):
            self.overlay_off = 0
            self.hoff = 0
        elif key in ("end", "G"):
            self.overlay_off = 10 ** 9        # clamped in render
        elif key == "w" and self.mode != "help":
            self.wrap = not self.wrap
            self.hoff = 0
        elif key == "left" and not self.wrap:
            self.hoff = max(0, self.hoff - 8)
        elif key == "right" and not self.wrap:
            self.hoff += 8
        elif key == "r" and self.mode in ("logs", "inspect", "net"):
            c = self.selected()
            if c:
                if self.mode == "logs":
                    self.overlay_lines = get_logs(
                        c.id, ssh_dest=c.ssh_dest)
                    self.overlay_off = 10 ** 9
                elif self.mode == "inspect":
                    self.overlay_lines = get_inspect(
                        c.id, ssh_dest=c.ssh_dest)
                else:
                    self.overlay_lines = build_network_view(
                        c.id, c.name, self.model, c.ssh_dest)
        self.overlay_off = max(0, min(self.overlay_off, self.overlay_maxoff))

    # -- rendering -------------------------------------------------------
    def render(self, w, h):
        scr = Screen(w, h)
        self.compute_visible()
        self.model.sync_host_view(self.selected())
        self._draw_header(scr, w)
        host_h = 9 if h >= 26 else 7
        if h < 18:
            host_h = 0
        if host_h:
            self._draw_host(scr, 0, 1, w, host_h)
        main_y = 1 + host_h
        avail = h - main_y - 1                 # rows between host and footer
        # persistent full-width logs panel across the bottom
        logs_h = 0
        if avail >= 16:
            logs_h = max(6, min(14, avail // 3))
        main_h = avail - logs_h
        # split the upper area into table + detail
        detail_w = 0
        if w >= 90:
            detail_w = max(34, int(w * 0.36))
        table_w = w - detail_w
        self._draw_table(scr, 0, main_y, table_w, main_h)
        if detail_w:
            self._draw_detail(scr, table_w, main_y, detail_w, main_h)
        if logs_h:
            self._draw_logs_panel(scr, 0, main_y + main_h, w, logs_h)
        self._draw_footer(scr, w, h)
        if self.mode in ("logs", "inspect", "help", "net", "hostpick"):
            self._draw_overlay(scr, w, h)
        if self.mode == "files":
            self._draw_files(scr, w, h)
        if self.mode == "confirm":
            self._draw_confirm(scr, w, h)
        return scr

    def _draw_header(self, scr, w):
        m = self.model
        scr.put(1, 0, "▟▙ dtop", Theme.title, attr=1)
        running = sum(1 for c in m.snapshot() if c.state == "running")
        total = len(m.snapshot())
        # right side is laid out first (clock, then theme, then error) so the
        # info text on the left knows exactly how much room it has
        clk = time.strftime("%H:%M:%S")
        scr.put(w - len(clk) - 1, 0, clk, Theme.accent, attr=1)
        end = w - len(clk) - 2              # last usable column for the left
        thm = f"◈ {Theme.name}"
        tx = w - len(clk) - 2 - len(thm)
        # drop the theme badge before it squeezes the host name off the bar
        if tx > 14 and tx - 11 >= 20:
            scr.put(tx, 0, thm, Theme.c_proc)
            end = tx - 2
        if m.err:
            e = f"⚠ {m.err}"
            room = end - 12
            if room >= 6:
                if len(e) > room:
                    e = e[:room - 1] + "…"
                scr.put(end - len(e), 0, e, Theme.bad)
                end -= len(e) + 1
        bits_full = []
        if w >= 96:
            bits_full.append(f"docker {m.docker_ver}")
        if m.host:
            bits_full.append(m.host)
        if SSH_DESTS and not DEMO and w >= 96:
            where = m.active_dest or (SSH_DESTS[0] if len(SSH_DESTS) == 1
                                      else "")
            if where:
                bits_full.append(f"via ssh {ssh_dest_label(where)}")
            if len(SSH_DESTS) > 1:
                bits_full.append(f"{len(SSH_DESTS)} hosts")
        bits_full.append(f"containers {running}/{total}")
        if w >= 110:
            bits_full.append(f"images {m.n_images}")
        # progressively shorter versions, first one that fits wins
        count = f"containers {running}/{total}"
        cands = ["  ".join(bits_full)]
        if m.host:
            cands.append(f"{m.host}  {count}")
            cands.append(f"{m.host}  {running}/{total}")
        else:
            cands.append(count)
        cands.append(m.host or f"{running}/{total}")
        avail = end - 11
        if avail >= 8:                    # below this it's just noise
            info = next((c for c in cands if len(c) <= avail), None)
            if info is None:
                info = m.host or f"{running}/{total}"
                info = info[:avail - 1] + "…"
            scr.put(11, 0, info, Theme.dim)

    def _draw_host(self, scr, x, y, w, h):
        if w < 80:
            # phone / narrow terminal: one stacked box reads better than two
            # cramped ones side by side
            self._draw_host_compact(scr, x, y, w, h)
            return
        m = self.model
        cpu_w = int(w * 0.6)
        mem_w = w - cpu_w
        # ---- CPU box ----
        draw_box(scr, x, y, cpu_w, h, "cpu", tcolor=Theme.c_cpu,
                 right=f"{m.cpu_total:4.1f}%  load {m.load[0]:.2f}")
        scr.set_clip(x + 1, y + 1, cpu_w - 2, h - 2)
        inner_x = x + 2
        inner_w = cpu_w - 4
        # per-core mini bars on left, graph on right
        cores = m.cpu_cores
        label_w = 16
        ncols = 2 if (len(cores) > 4 and inner_w >= 44) else 1
        core_area = min(len(cores), (h - 2) * ncols)
        for idx in range(core_area):
            col = idx % ncols
            row = idx // ncols
            cx = inner_x + col * (label_w + 8)
            cy = y + 1 + row
            if cy >= y + h - 1:
                break
            frac = cores[idx] / 100.0
            scr.put(cx, cy, f"c{idx}", Theme.dim)
            meter(scr, cx + 3, cy, 8, frac)
            scr.put(cx + 12, cy, f"{cores[idx]:3.0f}%",
                    gradient(frac))
        # big cpu graph on the right portion
        gx = inner_x + (ncols * (label_w + 8) if ncols > 1 else label_w)
        gw = x + cpu_w - 2 - gx
        if gw >= 10:
            braille_graph(scr, gx, y + 1, gw, h - 2, m.cpu_h, 100.0,
                          Theme.g_cpu)
        scr.reset_clip()
        # ---- MEM box ----
        mx = x + cpu_w
        draw_box(scr, mx, y, mem_w, h, "mem", tcolor=Theme.c_mem,
                 right=f"{human_bytes(m.mem_used)}/{human_bytes(m.mem_total)}")
        scr.set_clip(mx + 1, y + 1, mem_w - 2, h - 2)
        ix = mx + 2
        iw = mem_w - 4
        scr.put(ix, y + 1, "RAM", Theme.hdr)
        meter(scr, ix + 4, y + 1, iw - 12, m.mem_pct / 100.0, Theme.g_mem)
        scr.put(ix + iw - 6, y + 1, f"{m.mem_pct:4.1f}%",
                gradient(m.mem_pct / 100, Theme.g_mem))
        if m.swap_total:
            sp = 100.0 * m.swap_used / m.swap_total
            scr.put(ix, y + 2, "SWP", Theme.hdr)
            meter(scr, ix + 4, y + 2, iw - 12, sp / 100.0, Theme.g_mem)
            scr.put(ix + iw - 6, y + 2, f"{sp:4.1f}%",
                    gradient(sp / 100, Theme.g_mem))
        if h - 2 >= 4:
            braille_graph(scr, ix, y + 3, iw, h - 4, m.mem_h, 100.0, Theme.g_mem)
        scr.reset_clip()

    def _draw_host_compact(self, scr, x, y, w, h):
        """Narrow-terminal host box: stacked meters + full-width cpu graph."""
        m = self.model
        draw_box(scr, x, y, w, h, "system", tcolor=Theme.c_cpu,
                 right=f"load {m.load[0]:.2f}")
        scr.set_clip(x + 1, y + 1, w - 2, h - 2)
        ix = x + 2
        iw = w - 4
        meter_w = max(4, iw - 10)          # "CPU " + meter + " 100.0%"
        rows = [("CPU", m.cpu_total / 100.0, Theme.g_cpu, m.cpu_total),
                ("RAM", m.mem_pct / 100.0, Theme.g_mem, m.mem_pct)]
        if m.swap_total:
            sp = 100.0 * m.swap_used / m.swap_total
            rows.append(("SWP", sp / 100.0, Theme.g_mem, sp))
        yy = y + 1
        for lbl, frac, stops, pct in rows:
            if yy > y + h - 2:
                break
            scr.put(ix, yy, lbl, Theme.hdr)
            meter(scr, ix + 4, yy, meter_w, frac, stops)
            scr.put(ix + 5 + meter_w, yy, f"{pct:5.1f}%",
                    gradient(frac, stops))
            yy += 1
        body = y + h - 1 - yy
        if body >= 2:
            braille_graph(scr, ix, yy, iw, body, m.cpu_h, 100.0,
                          Theme.g_cpu)
        scr.reset_clip()

    def _draw_table(self, scr, x, y, w, h):
        arrow = "▼" if self.reverse else "▲"
        field = SORT_FIELDS[self.sort_i][0]
        if w >= 52:
            title = f"containers  sort:{field}{arrow}"
            if not self.show_all:
                title += " [running]"
        else:
            title = f"ctr  {field}{arrow}"
            if not self.show_all:
                title += " run"
        if self.filter:
            title += f" /{self.filter}"
        draw_box(scr, x, y, w, h, title, tcolor=Theme.c_proc,
                 right=f"{len(self.visible)}")
        scr.set_clip(x + 1, y + 1, w - 2, h - 2)
        ix = x + 1
        iw = w - 2
        rows_h = max(1, h - 4)     # h-2 inner rows minus header + separator
        hy = y + 1
        cx = ix + 1              # state dot
        name_x = cx + 2         # name start
        ncpu = self.model.ncpu

        # right-aligned columns (label, width), kept by priority as the
        # terminal narrows. Container memory usage is the number people watch
        # most, so its column survives down to the smallest layout; CPU%/MEM%
        # become gradient meter+value bars when there's room.
        gap = 1
        meter_cols = iw > 62
        cw = 12 if meter_cols else 5
        mem_w = 10 if meter_cols else 7

        def _cols_w(cols):
            return sum(wd for _, wd in cols) + gap * (len(cols) - 1)

        rcols = [("CPU%", cw), ("MEM%", cw)]
        # add MEM (absolute usage) as long as names keep >= 10 columns
        if ix + iw - _cols_w(rcols + [("MEM", mem_w)]) - 2 - name_x >= 10:
            rcols.append(("MEM", mem_w))
        if iw > 92:
            rcols.append(("NET↓", 10))
        if iw > 100:
            rcols.append(("PIDS", 5))
        if len(SSH_DESTS) > 1 and iw > 70:
            hw = max(6, min(18, max(
                (len(c.host_label) for c in self.visible), default=4)))
            rcols.append(("HOST", hw))
        rblock = _cols_w(rcols)
        rx0 = ix + iw - rblock                  # first col of right block
        longest = max((len(c.name) for c in self.visible), default=8)
        avail = max(0, rx0 - 2 - name_x)         # name + gap + sparkline
        # cap the name so one long container name can't swallow the middle
        # of the table (and the cpu sparkline with it): the sparkline keeps
        # at least 12 columns once there's room for a 12-char name + gap
        cap = 30 if avail >= 52 else 26 if avail >= 44 else 22 if avail >= 34 \
            else 18
        if avail >= 12 + 1 + 12:
            name_w = min(longest, min(cap, max(12, avail - 13)))
            graph_w = avail - name_w - 1
            if graph_w < 12:                     # not worth a graph
                graph_w = 0
                name_w = avail
        else:
            graph_w = 0
            name_w = avail
        graph_x = name_x + name_w + 1

        # header row
        scr.put(name_x, hy, "NAME"[:name_w], Theme.hdr, attr=1)
        if graph_w >= 12:
            lbl = "cpu history" if graph_w >= 11 else "cpu hist"
            scr.put(graph_x, hy, lbl[:graph_w], Theme.faint)
        colx = rx0
        for lbl, wd in rcols:
            if lbl in ("CPU%", "MEM%") and wd >= 11:
                scr.put(colx, hy, lbl, Theme.hdr, attr=1)
            else:
                scr.put(colx, hy, lbl.rjust(wd), Theme.hdr, attr=1)
            colx += wd + gap
        scr.hline(ix, hy + 1, iw, "─", Theme.faint)

        # scroll window
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + rows_h:
            self.top = self.sel - rows_h + 1
        self.top = max(0, min(self.top, max(0, len(self.visible) - rows_h)))

        for r in range(rows_h):
            idx = self.top + r
            if idx >= len(self.visible):
                break
            c = self.visible[idx]
            ry = hy + 2 + r
            selected = (idx == self.sel)
            bg = Theme.sel_bg if selected else None
            if bg:
                scr.fill_bg(ix, ry, iw, 1, bg)
            sc = state_color(c.state)
            dot = "▶" if c.state == "running" else (
                "⏸" if c.state == "paused" else "■")
            scr.cell(cx, ry, dot, sc, bg)
            scr.put(name_x, ry, clip_name(c.name, name_w),
                    Theme.sel_fg if selected else Theme.fg, bg,
                    attr=1 if selected else 0)
            c_ncpu = self.model.host_ncpu(c.ssh_dest)
            if graph_w >= 6 and c.cpu_h:
                peak = max(max(c.cpu_h), 10.0)   # autoscale shape to own peak
                braille_spark(scr, graph_x, ry, graph_w, c.cpu_h, peak,
                              Theme.g_cpu, bg, color_max=100.0 * c_ncpu)
            colx = rx0
            for lbl, wd in rcols:
                if lbl in ("CPU%", "MEM%"):
                    if lbl == "CPU%":
                        frac = min(1.0, c.cpu / (100.0 * c_ncpu))
                        stops = Theme.g_cpu
                        val = f"{c.cpu:.1f}"
                    else:
                        frac = c.mem_pct / 100.0
                        stops = Theme.g_mem
                        val = f"{c.mem_pct:.1f}"
                    if wd >= 11:
                        mw = wd - 6
                        meter(scr, colx, ry, mw, frac, stops, bg=bg)
                        scr.put(colx + mw + 1, ry, val.rjust(5),
                                gradient(frac, stops), bg)
                    else:
                        scr.put(colx, ry, val.rjust(wd),
                                gradient(frac, stops), bg)
                elif lbl == "MEM":
                    scr.put(colx, ry, human_bytes(c.mem_used).rjust(wd),
                            Theme.fg, bg)
                elif lbl == "NET↓":
                    scr.put(colx, ry, human_rate(c.net_rx_rate).rjust(wd),
                            Theme.info, bg)
                elif lbl == "HOST":
                    scr.put(colx, ry, c.host_label[:wd].rjust(wd),
                            Theme.info, bg)
                else:  # PIDS
                    scr.put(colx, ry, str(c.pids).rjust(wd), Theme.dim, bg)
                colx += wd + gap
        if not self.visible:
            scr.put(name_x, hy + 3, "no containers", Theme.dim)
        scr.reset_clip()

    def _draw_detail(self, scr, x, y, w, h):
        c = self.selected()
        title = "detail"
        draw_box(scr, x, y, w, h, title, color=Theme.box_hi,
                 tcolor=Theme.c_net)
        scr.set_clip(x + 1, y + 1, w - 2, h - 2)
        if not c:
            scr.put(x + 2, y + 1, "select a container", Theme.dim)
            scr.reset_clip()
            return
        ix = x + 2
        iw = w - 4
        yy = y + 1
        sc = state_color(c.state)
        scr.put(ix, yy, clip_name(c.name, iw), Theme.accent, attr=1); yy += 1
        scr.put(ix, yy, f"{c.state}", sc, attr=1)
        scr.put(ix + len(c.state) + 1, yy, f"{c.status}"[:iw - len(c.state) - 1],
                Theme.dim); yy += 1
        scr.put(ix, yy, f"id    {c.id}", Theme.dim); yy += 1
        if c.ssh_dest:
            scr.put(ix, yy, f"host  {c.host_label}"[:iw], Theme.info)
            yy += 1
        scr.put(ix, yy, f"image {c.image}"[:iw], Theme.fg); yy += 1
        if c.compose:
            scr.put(ix, yy, f"proj  {c.compose}"[:iw], Theme.dim); yy += 1
        if c.ports:
            scr.put(ix, yy, f"ports {c.ports}"[:iw], Theme.info); yy += 1
        yy += 1
        # --- CPU / MEM / NET braille graphs fill the remaining detail area ---
        avail = y + h - 1 - yy
        if avail >= 18:
            gh, nh = 5, 4
        elif avail >= 14:
            gh, nh = 4, 3
        elif avail >= 10:
            gh, nh = 3, 2
        elif avail >= 7:
            gh, nh = 2, 1
        else:
            gh, nh = 0, 0

        ncpu = self.model.host_ncpu(c.ssh_dest)
        if gh > 0:
            scr.put(ix, yy, f"CPU {c.cpu:.1f}%", Theme.c_cpu, attr=1)
            meter(scr, ix + 11, yy, iw - 11,
                  min(1.0, c.cpu / (100.0 * ncpu)), Theme.g_cpu)
            yy += 1
            braille_graph(scr, ix, yy, iw, gh, c.cpu_h, 100.0 * ncpu,
                          Theme.g_cpu)
            yy += gh
            scr.put(ix, yy, f"MEM {c.mem_pct:.1f}%", Theme.c_mem, attr=1)
            meter(scr, ix + 11, yy, iw - 11, c.mem_pct / 100.0, Theme.g_mem)
            yy += 1
            braille_graph(scr, ix, yy, iw, gh, c.mem_h, 100.0, Theme.g_mem)
            yy += gh
            # NET (download+upload split, each its own gradient)
            maxr = max([1.0] + list(c.rx_h) + list(c.tx_h))
            scr.put(ix, yy, "NET", Theme.c_net, attr=1)
            scr.put(ix + 4, yy, f"↓{human_rate(c.net_rx_rate)}"[:iw - 20],
                    gradient(0.5, Theme.g_down))
            up_lbl = f"↑{human_rate(c.net_tx_rate)}"
            scr.put(ix + iw - len(up_lbl), yy, up_lbl, gradient(0.5, Theme.g_up))
            yy += 1
            body = y + h - 1 - yy            # graph net into all leftover rows
            if body >= 4:
                half = body // 2
                braille_graph(scr, ix, yy, iw, half, c.rx_h, maxr, Theme.g_down)
                braille_graph(scr, ix, yy + half, iw, body - half, c.tx_h,
                              maxr, Theme.g_up)
            elif body > 0:
                braille_graph(scr, ix, yy, iw, body, c.rx_h, maxr, Theme.g_down)
        scr.reset_clip()

    def _draw_logs_panel(self, scr, x, y, w, h):
        """Full-width live logs panel across the bottom for the selected ctr."""
        c = self.selected()
        name = c.name if c else "—"
        draw_box(scr, x, y, w, h, f"logs: {name}", color=Theme.box,
                 tcolor=Theme.c_proc, right="l = full view")
        scr.set_clip(x + 1, y + 1, w - 2, h - 2)
        ix = x + 2
        iw = w - 4
        rows = h - 2
        if not c:
            scr.put(ix, y + 1, "select a container", Theme.dim)
            scr.reset_clip()
            return
        self.ensure_panel_logs(c.id, ssh_dest=c.ssh_dest)
        lines = self.panel_logs(c.key)
        if lines is None:
            scr.put(ix, y + 1, "loading…", Theme.dim)
            scr.reset_clip()
            return
        for i, ln in enumerate(lines[-rows:]):
            low = ln.lower()
            if any(k in low for k in ("error", "exception", "fatal",
                                      "panic", "traceback")):
                col = Theme.bad
            elif "warn" in low:
                col = Theme.warn
            else:
                col = Theme.fg
            scr.put(ix, y + 1 + i, clean_line(ln)[:iw], col)
        scr.reset_clip()

    def _draw_footer(self, scr, w, h):
        y = h - 1
        if time.time() - self.toast_t < 4 and self.toast_msg:
            scr.put(1, y, f" {self.toast_msg} ", self.toast_col, attr=1)
            return
        if self.mode == "filter":
            scr.put(1, y, f" filter: {self.filter}"[:w - 2], Theme.accent,
                    attr=1)
            scr.cell(min(1 + 9 + len(self.filter), w - 2), y, "█",
                     Theme.accent)
            return
        # hint bar: keep the essentials on narrow terminals instead of
        # chopping the list mid-word, and always leave room for ? help / q
        items = [("↑↓", "nav"), ("o/[ ]", "sort"), ("/", "filter"),
                 ("l", "logs"), ("s/e", "shell"), ("f", "files"),
                 ("n", "net"), ("i", "inspect"), ("r", "refresh"),
                 ("y", "yank"), ("S/T/R/P/K/D", "acts"), ("t", "theme"),
                 ("H", "host")]
        tail = "? help  q quit"
        budget = w - 2 - len(tail) - 2
        parts, used = [], 0
        for k, lbl in items:
            seg = f"{k} {lbl}"
            need = (2 if parts else 0) + len(seg)
            if used + need > budget:
                break
            parts.append(seg)
            used += need
        line = "  ".join(parts)
        line = (line + ("  " if line else "") + tail)[:w - 2]
        scr.put(1, y, line, Theme.dim)

    def _draw_overlay(self, scr, w, h):
        BG = blend(Theme.bg, Theme.box, 0.30)  # subtly raised panel
        scr.reset_clip()
        if self.mode == "help":
            # full-bleed on narrow terminals: a floating box wastes the few
            # columns a phone has
            if w >= 72:
                ox, oy = max(2, w // 12), max(1, h // 12)
            else:
                ox, oy = 0, 0
            ow = w - ox * 2
            oh = h - oy * 2
            scr.clear_region(ox, oy, ow, oh, BG)
            self._draw_help(scr, ox, oy, ow, oh)
            return
        if self.mode == "hostpick":
            bw = max(24, min(78, w - 4))
            bh = min(max(7, h - 2), len(self.host_options) + 5)
            bx = max(0, (w - bw) // 2)
            by = max(0, (h - bh) // 2)
            scr.clear_region(bx, by, bw, bh, BG)
            draw_box(scr, bx, by, bw, bh, "select host (ssh)",
                     color=Theme.box_hi, tcolor=Theme.c_proc,
                     right="esc cancel")
            scr.put(bx + 2, by + 1, "hosts from ~/.ssh/config", Theme.dim)
            for j, (label, dests) in enumerate(self.host_options):
                ly = by + 3 + j
                if ly >= by + bh - 2:
                    break
                cur = list(dests) == list(SSH_DESTS)
                text = ("● " if cur else "  ") + label
                if j == self.host_sel:
                    scr.fill_bg(bx + 1, ly, bw - 2, 1, Theme.sel_bg)
                    scr.put(bx + 2, ly, "▶ " + text[:bw - 6],
                            Theme.sel_fg, Theme.sel_bg, attr=1)
                else:
                    scr.put(bx + 2, ly, "  " + text[:bw - 6],
                            Theme.accent if cur else Theme.fg)
            scr.put(bx + 2, by + bh - 2,
                    "↑↓ select · enter switch & save default · q cancel"[:bw - 4],
                    Theme.dim)
            return
        # large, bottom-docked window (logs/inspect/net)
        ox = max(2, w // 24) if w >= 72 else 0
        ow = w - ox * 2
        oh = max(8, int(h * 0.72))
        oy = h - oh - 1
        if oy < 1:
            oy, oh = 1, h - 2
        text_w = ow - 2
        scr.clear_region(ox, oy, ow, oh, BG)
        wrap_lbl = "wrap:on" if self.wrap else "wrap:off"
        # keep the hint bar within the box: it would otherwise eat the title
        # on narrow terminals
        right = f"w {wrap_lbl}  ←→ scroll  r refresh  q close"
        if len(self.overlay_title) + len(right) + 6 > ow:
            right = f"w {wrap_lbl}  q close"
        if len(self.overlay_title) + len(right) + 6 > ow:
            right = "q close"
        if len(self.overlay_title) + len(right) + 6 > ow:
            right = ""
        draw_box(scr, ox, oy, ow, oh, self.overlay_title, color=Theme.box_hi,
                 tcolor=Theme.c_net, right=right)
        view_h = oh - 2

        # build display lines (wrapped or raw)
        raw = [clean_line(s) for s in self.overlay_lines]
        if self.wrap:
            disp = []
            for s in raw:
                if s == "":
                    disp.append("")
                while len(s) > text_w:
                    disp.append(s[:text_w])
                    s = s[text_w:]
                disp.append(s)
        else:
            disp = raw
        maxoff = max(0, len(disp) - view_h)
        self.overlay_maxoff = maxoff
        if getattr(self, "overlay_bottom", False):
            self.overlay_off = maxoff
            self.overlay_bottom = False
        off = max(0, min(self.overlay_off, maxoff))
        self.overlay_off = off
        hoff = 0 if self.wrap else self.hoff

        scr.set_clip(ox + 1, oy + 1, text_w, view_h)
        for i in range(view_h):
            li = off + i
            if li >= len(disp):
                break
            line = disp[li]
            if hoff:
                line = line[hoff:]
            scr.put(ox + 1, oy + 1 + i, line[:text_w], Theme.fg, BG)
        scr.reset_clip()
        # scrollbar (on the right border)
        if len(disp) > view_h:
            frac = off / maxoff if maxoff else 0
            sb = oy + 1 + int(frac * (view_h - 1))
            scr.cell(ox + ow - 1, sb, "█", Theme.accent)

    def _draw_files(self, scr, w, h):
        BG = blend(Theme.bg, Theme.box, 0.30)
        if w >= 72:
            ox, oy = max(2, w // 10), max(1, h // 10)
        else:
            ox, oy = 0, 0
        ow = w - ox * 2
        oh = h - oy * 2
        scr.reset_clip()
        scr.clear_region(ox, oy, ow, oh, BG)
        title = f"files: {self.fs_name}"
        draw_box(scr, ox, oy, ow, oh, title, color=Theme.box_hi,
                 tcolor=Theme.c_proc,
                 right="↑↓ nav  ⏎ open  ← up  s shell  q close")
        scr.set_clip(ox + 1, oy + 1, ow - 2, oh - 2)
        # path breadcrumb
        scr.put(ox + 2, oy + 1, ("path " + self.fs_path)[:ow - 4],
                Theme.accent, BG)
        view_y = oy + 3
        view_h = oh - 4
        if self.fs_err:
            scr.put(ox + 2, view_y, ("⚠ " + self.fs_err)[:ow - 4], Theme.bad, BG)
            scr.reset_clip()
            return
        if not self.fs_items:
            scr.put(ox + 2, view_y, "(empty)", Theme.dim, BG)
            scr.reset_clip()
            return
        # keep selection in view
        if self.fs_sel < self.fs_off:
            self.fs_off = self.fs_sel
        elif self.fs_sel >= self.fs_off + view_h:
            self.fs_off = self.fs_sel - view_h + 1
        for i in range(view_h):
            idx = self.fs_off + i
            if idx >= len(self.fs_items):
                break
            name, is_dir = self.fs_items[idx]
            ry = view_y + i
            sel = (idx == self.fs_sel)
            rbg = Theme.sel_bg if sel else BG
            if sel:
                scr.fill_bg(ox + 1, ry, ow - 2, 1, rbg)
            icon = "▸ " if is_dir else "  "
            col = (Theme.accent if is_dir else Theme.fg)
            if sel:
                col = Theme.sel_fg
            label = icon + name + ("/" if is_dir else "")
            scr.put(ox + 2, ry, label[:ow - 4], col, rbg,
                    attr=1 if (sel or is_dir) else 0)
        # scrollbar
        if len(self.fs_items) > view_h:
            frac = self.fs_off / max(1, len(self.fs_items) - view_h)
            sb = view_y + int(frac * (view_h - 1))
            scr.cell(ox + ow - 1, sb, "█", Theme.accent)
        scr.reset_clip()

    def _draw_help(self, scr, x, y, w, h):
        rows = [
            ("Navigation", ""),
            ("  ↑ / k  ↓ / j", "move selection"),
            ("  PgUp / PgDn", "jump 10 rows"),
            ("  Home/g  End/G", "first / last"),
            ("View", ""),
            ("  o", "cycle sort field"),
            ("  O", "reverse sort order"),
            ("  a", "toggle all / running-only"),
            ("  /", "filter by name/image/project"),
            ("  l / Enter", "view logs (r to refresh)"),
            ("  i", "inspect (docker inspect JSON)"),
            ("Explore", ""),
            ("  s", "shell into container (exec sh/bash)"),
            ("  f", "browse container filesystem"),
            ("  n", "network setup + mermaid diagram"),
            ("Actions", ""),
            ("  S", "start container"),
            ("  T", "stop container (confirm)"),
            ("  R", "restart container"),
            ("  P", "pause / unpause toggle"),
            ("  K", "kill container (confirm)"),
            ("  D", "remove -f container (confirm)"),
            ("Hotkeys", ""),
            ("  r", "refresh now (collectors + panel logs)"),
            ("  [ / ]", "previous / next sort field"),
            ("  y / Y", "copy container id / name (OSC 52 clipboard)"),
            ("  e", "shell into container (alias of s)"),
            ("  p", "pause / unpause (alias of P)"),
            ("  Space", "toggle all / running-only (alias of a)"),
            ("  Ctrl+L", "force redraw"),
            ("Other", ""),
            ("  H", "switch host (ssh picker, saved as default)"),
            ("  t", "cycle color theme (saved to config)"),
            ("  ?", "this help"),
            ("  q", "quit"),
        ]
        # two columns when there's room, otherwise key + description stacked
        # (and the whole thing scrolls, so nothing is unreachable on a phone)
        keyw = max((len(k) for k, v in rows if v), default=0)
        desc_x = x + 3 + keyw + 2
        two_col = desc_x + 22 <= x + w - 2
        lines = []
        for k, v in rows:
            if v == "":
                lines.append([(x + 2, k, Theme.title, 1)])
            elif two_col:
                lines.append([(x + 3, k, Theme.accent, 0),
                              (desc_x, v, Theme.fg, 0)])
            else:
                lines.append([(x + 3, k, Theme.accent, 0)])
                lines.append([(x + 5, v, Theme.fg, 0)])
        view_h = h - 2
        maxoff = max(0, len(lines) - view_h)
        self.overlay_maxoff = maxoff
        off = max(0, min(self.overlay_off, maxoff))
        self.overlay_off = off
        hint = "↑↓ scroll  q close" if maxoff else "q close"
        draw_box(scr, x, y, w, h, "help — dtop", color=Theme.box_hi,
                 right=hint)
        scr.set_clip(x + 1, y + 1, w - 2, view_h)
        for i, segs in enumerate(lines[off:off + view_h]):
            yy = y + 1 + i
            for cx, text, col, attr in segs:
                scr.put(cx, yy, text[:x + w - 1 - cx], col, attr=attr)
        if maxoff:
            frac = off / maxoff
            sb = y + 1 + int(frac * (view_h - 1))
            scr.cell(x + w - 1, sb, "█", Theme.accent)
        scr.reset_clip()

    def _draw_confirm(self, scr, w, h):
        action, cid, name = (list(self.confirm) + [None])[:3]
        msg = f"{action} '{name}' ?"
        bw = min(w - 2, max(24, len(msg) + 6))
        bh = 5
        bx = max(0, (w - bw) // 2)
        by = (h - bh) // 2
        cbg = blend(Theme.bg, Theme.bad, 0.28)
        scr.reset_clip()
        scr.clear_region(bx, by, bw, bh, cbg)
        draw_box(scr, bx, by, bw, bh, "confirm", color=Theme.bad,
                 tcolor=Theme.bad)
        scr.put(bx + 3, by + 1, msg, Theme.fg, cbg, attr=1)
        scr.put(bx + 3, by + 3, "y", Theme.ok, cbg, attr=1)
        scr.put(bx + 4, by + 3, " yes   ", Theme.fg, cbg)
        scr.put(bx + 11, by + 3, "n", Theme.bad, cbg, attr=1)
        scr.put(bx + 12, by + 3, " no", Theme.fg, cbg)


# ----------------------------------------------------------------------------
# Main loops
# ----------------------------------------------------------------------------
def start_threads(model):
    stop = threading.Event()
    threads = [threading.Thread(target=host_loop, args=(model, stop),
                              daemon=True)]
    for dest in (list(SSH_DESTS) if SSH_DESTS else [None]):
        threads += [
            threading.Thread(target=ps_loop,
                             args=(model, stop, dest, model.refresh_evt),
                             daemon=True),
            threading.Thread(target=stats_loop,
                             args=(model, stop, dest, model.refresh_evt),
                             daemon=True),
            threading.Thread(target=meta_loop, args=(model, stop, dest),
                             daemon=True),
        ]
    for t in threads:
        t.start()
    return stop


# ----------------------------------------------------------------------------
# Demo mode — curated, self-contained data for a nice screenshot
# ----------------------------------------------------------------------------
# name, image, project, running, cpu%, mem%, mem_bytes, pids, rx B/s, tx B/s
_DEMO_SPECS = [
    ("worker-ingest",  "acme/worker:2.4",           "jobs",          1, 88, 33, 512e6, 41,  42e3, 12e3),
    ("api-gateway",    "traefik:v3.1",              "edge",          1, 61, 24, 384e6, 28, 320e3, 260e3),
    ("worker-render",  "acme/worker:2.4",           "jobs",          1, 73, 30, 486e6, 38,  20e3, 8e3),
    ("web-frontend",   "nginx:1.27-alpine",         "edge",          1, 34, 18, 220e6, 14, 180e3, 90e3),
    ("prometheus",     "prom/prometheus:v2.54",     "observability", 1, 23, 28, 540e6, 19, 140e3, 30e3),
    ("postgres-main",  "postgres:16",               "data",          1, 12, 41, 648e6, 53,  60e3, 220e3),
    ("grafana",        "grafana/grafana:11.2",      "observability", 1,  6, 12, 214e6, 17,  24e3, 60e3),
    ("redis-cache",    "redis:7.4",                 "data",          1,  4,  6,  96e6,  6, 512e3, 480e3),
    ("minio",          "minio/minio:latest",        "data",          1,  2,  5,  92e6, 11,   8e3, 4e3),
    ("nats",           "nats:2.10",                 "edge",          1,  1,  2,  34e6,  9,   6e3, 6e3),
    ("elasticsearch",  "elasticsearch:8.15.0",      "observability", 0,  0,  0,     0,  0,     0, 0),
    ("backup-nightly", "offen/docker-volume-backup", "ops",          0,  0,  0,     0,  0,     0, 0),
]
_DEMO_NETS = {  # project -> (network name, subnet, gateway)
    "edge": ("edge-net", "172.20.1", "172.20.1.1"),
    "jobs": ("jobs-net", "172.20.2", "172.20.2.1"),
    "data": ("data-net", "172.20.3", "172.20.3.1"),
    "observability": ("obs-net", "172.20.4", "172.20.4.1"),
    "ops": ("ops-net", "172.20.5", "172.20.5.1"),
}
_DEMO_PORTS = {
    "web-frontend": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
    "api-gateway": {"443/tcp": [{"HostIp": "0.0.0.0", "HostPort": "443"}],
                    "80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "80"}]},
    "grafana": {"3000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "3000"}]},
    "prometheus": {"9090/tcp": [{"HostIp": "0.0.0.0", "HostPort": "9090"}]},
    "minio": {"9000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "9000"}]},
    "postgres-main": {"5432/tcp": []},
    "redis-cache": {"6379/tcp": []},
}


def _demo_cid(name):
    return hashlib.md5(name.encode()).hexdigest()[:12]


def _demo_series(base, amp, period, n=150, spikes=False):
    out = []
    ph = random.uniform(0, 6.28)
    for i in range(n):
        v = base + base * amp * math.sin(i / period + ph)
        v += random.uniform(-base * 0.12, base * 0.12)
        if spikes and random.random() < 0.06:
            v += base * 0.6
        out.append(max(0.0, v))
    return out


_DEMO_LOG_TMPL = {
    "nginx": ['{ip} - - "GET / HTTP/1.1" 200 1024 "-" "Mozilla/5.0"',
              '{ip} - - "GET /assets/app.{h}.js HTTP/1.1" 200 88213',
              '{ip} - - "GET /api/health HTTP/1.1" 200 2',
              '[warn] {ip} upstream api-gateway response slow: 812ms',
              '{ip} - - "POST /login HTTP/1.1" 302 0',
              '[error] {ip} upstream timed out (110: Connection timed out)'],
    "traefik": ['level=info msg="Configuration loaded from flags."',
                'level=info msg="Server up" address="[::]:443"',
                'level=warning msg="No default certificate, generating one"',
                '{ip} - "GET /dashboard/ HTTP/2.0" 200 1567ms',
                'level=error msg="service \\"api@docker\\" error: 502"'],
    "worker": ['job {h} started (queue=ingest)',
               'job {h} processed 1284 records in 2.3s',
               'level=info msg="checkpoint flushed"',
               '[warn] retry job {h} attempt 2/5 (backoff 4s)',
               'job {h} processed 903 records in 1.7s',
               '[error] job {h} failed: connection reset by peer'],
    "postgres": ['LOG:  database system is ready to accept connections',
                 'LOG:  checkpoint starting: time',
                 'LOG:  checkpoint complete: wrote 214 buffers (1.3%)',
                 'LOG:  connection received: host={ip} port=54233',
                 'WARNING:  there is already a transaction in progress'],
    "redis": ['* Background saving started by pid {p}',
              '* Background saving terminated with success',
              '* 10 changes in 300 seconds. Saving...',
              '# Warning: high memory usage, maxmemory-policy=allkeys-lru'],
    "prometheus": ['level=info ts=T caller=main.go msg="Server is ready"',
                   'level=info ts=T caller=head.go msg="head GC completed"',
                   'level=warn ts=T caller=scrape.go msg="scrape target down" job=node',
                   'level=info ts=T caller=compact.go msg="compaction done"'],
    "grafana": ['logger=infra.usagestats level=info msg="Usage stats sent"',
                'logger=http.server level=info msg="request" method=GET status=200',
                'logger=live level=info msg="client connected" user=admin',
                'logger=alerting level=warn msg="no notifiers configured"'],
    "generic": ['level=info msg="service started"',
                'level=info msg="handling request" id={h}',
                'level=warn msg="config value deprecated"',
                'level=info msg="ok"'],
}


def _demo_tmpl_for(image, name):
    key = "generic"
    for k in ("nginx", "traefik", "worker", "postgres", "redis", "prometheus",
              "grafana"):
        if k in image or k in name:
            key = k
            break
    return _DEMO_LOG_TMPL[key]


def _demo_log_line(image, name, ip):
    t = random.choice(_demo_tmpl_for(image, name))
    return t.format(ip=ip, h=hashlib.md5(str(random.random()).encode())
                    .hexdigest()[:8], p=random.randint(20, 900),
                    T=time.strftime("%H:%M:%S"))


def _demo_logs(image, name, ip, n=60):
    tmpl = _demo_tmpl_for(image, name)
    out = []
    for i in range(n):
        line = tmpl[i % len(tmpl)]
        out.append("2026-07-01T14:%02d:%02dZ " % (i % 60, (i * 7) % 60)
                   + line.format(ip=ip, h="%08x" % (i * 2654435761 & 0xffffffff),
                                 p=20 + i, T="14:%02d:%02d" % (i % 60, i % 47)))
    return out


def build_demo(model):
    random.seed()
    model.docker_ver = "27.3.1"
    model.host = "demo-host"
    model.n_images = 42
    model.conts = {}
    model.order = []
    for i, sp in enumerate(_DEMO_SPECS):
        name, image, proj, run, cpu, memp, memu, pids, rx, tx = sp
        cid = _demo_cid(name)
        netname, subnet, gw = _DEMO_NETS[proj]
        ip = f"{subnet}.{i + 2}"
        c = Container(cid)
        c.name, c.image, c.compose = name, image, proj
        c.state = "running" if run else "exited"
        c.status = ("Up " + random.choice(["2 hours", "37 minutes", "5 days",
                                            "3 hours", "8 days"])) if run else \
                   ("Exited (0) " + random.choice(["12 minutes", "1 hour",
                                                   "3 days"]) + " ago")
        c.networks = netname
        c.ports = ", ".join(sorted(_DEMO_PORTS.get(name, {}).keys())) or ""
        c.pids, c.cpu, c.mem_pct, c.mem_used = pids, cpu, memp, memu
        c.mem_limit = 2e9
        c.net_rx_rate, c.net_tx_rate = rx, tx
        if run:
            c.cpu_h = collections.deque(
                _demo_series(cpu, 0.3, 7, spikes=cpu > 55), maxlen=HIST)
            c.mem_h = collections.deque(
                _demo_series(memp, 0.12, 11), maxlen=HIST)
            c.rx_h = collections.deque(
                _demo_series(rx, 0.6, 5, spikes=True), maxlen=HIST)
            c.tx_h = collections.deque(
                _demo_series(tx, 0.6, 6, spikes=True), maxlen=HIST)
        model.conts[cid] = c
        model.order.append(cid)
        _DEMO["meta"][cid] = {"name": name, "image": image, "proj": proj,
                              "net": netname, "gw": gw, "ip": ip,
                              "ports": _DEMO_PORTS.get(name, {})}
        _DEMO["logs"][cid] = _demo_logs(image, name, ip) if run else \
            ["container exited with code 0"]
    # host
    n = model.ncpu
    model.cpu_cores = [random.uniform(12, 92) for _ in range(n)]
    model.cpu_total = sum(model.cpu_cores) / n
    model.cpu_h = collections.deque(_demo_series(46, 0.4, 9), maxlen=HIST)
    model.mem_total = 32 * 2 ** 30
    model.mem_used = int(13.8 * 2 ** 30)
    model.mem_pct = 100.0 * model.mem_used / model.mem_total
    model.mem_h = collections.deque(_demo_series(model.mem_pct, 0.06, 13),
                                    maxlen=HIST)
    model.swap_total = 8 * 2 ** 30
    model.swap_used = int(0.6 * 2 ** 30)
    model.load = (3.2, 2.7, 2.1)


def demo_tick(model):
    with model.lock:
        for cid in model.order:
            c = model.conts.get(cid)
            if not c or c.state != "running":
                continue
            c.cpu = min(130.0, max(0.2, c.cpu + random.uniform(-7, 7)))
            c.mem_pct = min(96.0, max(0.1, c.mem_pct + random.uniform(-1, 1)))
            c.mem_used = c.mem_pct / 100.0 * 1.5e9
            c.net_rx_rate = max(0.0, c.net_rx_rate * random.uniform(0.6, 1.5))
            c.net_tx_rate = max(0.0, c.net_tx_rate * random.uniform(0.6, 1.5))
            c.cpu_h.append(c.cpu)
            c.mem_h.append(c.mem_pct)
            c.rx_h.append(c.net_rx_rate)
            c.tx_h.append(c.net_tx_rate)
        cores = [min(99.0, max(2.0, v + random.uniform(-9, 9)))
                 for v in model.cpu_cores]
        model.cpu_cores = cores
        model.cpu_total = sum(cores) / len(cores)
        model.cpu_h.append(model.cpu_total)
        model.mem_pct = min(95.0, max(5.0, model.mem_pct + random.uniform(-0.6, 0.6)))
        model.mem_used = int(model.mem_pct / 100.0 * model.mem_total)
        model.mem_h.append(model.mem_pct)
    # occasionally append a fresh log line to a running container
    if random.random() < 0.7:
        running = [cid for cid in model.order
                   if model.conts.get(cid) and model.conts[cid].state == "running"]
        if running:
            cid = random.choice(running)
            meta = _DEMO["meta"][cid]
            buf = _DEMO["logs"].setdefault(cid, [])
            buf.append("2026-07-01T%s " % time.strftime("%H:%M:%S")
                       + _demo_log_line(meta["image"], meta["name"], meta["ip"]))
            if len(buf) > 400:
                del buf[:len(buf) - 400]


def start_demo(model):
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            demo_tick(model)
            stop.wait(0.7)
    threading.Thread(target=loop, daemon=True).start()
    return stop


def _demo_peers(net):
    out = []
    for cid, m in _DEMO["meta"].items():
        if m["net"] == net:
            out.append((cid, m["name"], m["ip"]))
    out.sort(key=lambda t: t[1])
    return out


def _demo_inspect(cid):
    m = _DEMO["meta"].get(cid, {"name": "unknown", "image": "?", "net": "net",
                                "ip": "0.0.0.0", "gw": "0.0.0.0", "ports": {}})
    return {
        "Id": cid + "0" * 52,
        "Name": "/" + m["name"],
        "Created": "2026-07-01T11:02:33.120Z",
        "Path": "/entrypoint.sh",
        "Args": ["--config", "/etc/app/config.yaml"],
        "State": {"Status": "running", "Running": True, "Paused": False,
                  "Pid": random.randint(1000, 9000), "ExitCode": 0,
                  "StartedAt": "2026-07-01T11:02:34.5Z"},
        "Image": "sha256:" + hashlib.md5(m["image"].encode()).hexdigest() * 2,
        "Config": {"Hostname": cid, "Image": m["image"],
                   "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/bin",
                           "APP_ENV=production"],
                   "Labels": {"com.docker.compose.project": m["proj"]}},
        "NetworkSettings": {
            "Ports": m["ports"],
            "Networks": {m["net"]: {"IPAddress": m["ip"], "Gateway": m["gw"],
                                    "MacAddress": "02:42:" + ":".join(
                                        cid[i:i + 2] for i in range(0, 8, 2)),
                                    "Aliases": [m["name"]]}}},
    }


_DEMO_FS = {
    "/": [("app", True), ("bin", True), ("etc", True), ("lib", True),
          ("usr", True), ("var", True), ("tmp", True), ("entrypoint.sh", False),
          ("Dockerfile", False), (".dockerenv", False)],
    "/app": [("node_modules", True), ("src", True), ("public", True),
             ("package.json", False), ("server.js", False),
             ("config.yaml", False), ("README.md", False)],
    "/app/src": [("routes", True), ("models", True), ("index.js", False),
                 ("db.js", False), ("auth.js", False)],
    "/etc": [("nginx", True), ("ssl", True), ("hosts", False),
             ("resolv.conf", False), ("passwd", False), ("hostname", False)],
    "/etc/nginx": [("conf.d", True), ("nginx.conf", False),
                   ("mime.types", False)],
    "/var": [("log", True), ("lib", True), ("cache", True), ("run", True)],
    "/var/log": [("app.log", False), ("access.log", False),
                 ("error.log", False)],
}


def _demo_fs(path):
    return list(_DEMO_FS.get(path, [("(empty)", False)]))


def selftest():
    model = Model()
    if DEMO:
        build_demo(model)
        app = App(model)
        app.compute_visible()
        sel = app.selected()
        if sel:
            app.log_cache[sel.key] = get_logs(sel.id, tail=60)
            app.log_fetch_t[sel.key] = time.monotonic()
        w = int(os.environ.get("COLUMNS", 130))
        h = int(os.environ.get("LINES", 42))
        sys.stdout.write("\n".join(app.render(w, h).to_lines()) + RESET + "\n")
        return
    first_dest = SSH_DESTS[0] if SSH_DESTS else None
    rows, err = run_json_lines(wrap_docker(
        ["ps", "-a", "--no-trunc", "--format", "{{json .}}"], first_dest))
    now = time.time()
    if rows:
        seen = []
        for r in rows:
            cid = r.get("ID", "")[:12]
            seen.append(cont_key(cid, first_dest))
            c = Container(cid)
            c.ssh_dest = first_dest
            c.host_label = ssh_dest_label(first_dest)
            c.name = r.get("Names", "")
            c.image = r.get("Image", "")
            c.state = r.get("State", "")
            c.status = r.get("Status", "")
            c.ports = r.get("Ports", "")
            labels = r.get("Labels", "")
            m = re.search(r'com\.docker\.compose\.project=([^,]+)', labels)
            c.compose = m.group(1) if m else ""
            model.conts[c.key] = c
        model.order = seen
    srows, _ = run_json_lines(wrap_docker(
        ["stats", "--no-stream", "--format", "{{json .}}"], first_dest))
    if srows:
        for r in srows:
            cid = r.get("ID", "")[:12]
            c = model.conts.get(cont_key(cid, first_dest))
            if c:
                for k in range(20):
                    c.update_stats(r, now + k * 0.5)
                # fake some variation
                import math
                c.cpu_h = collections.deque(
                    [c.cpu * (0.6 + 0.4 * math.sin(i / 3)) for i in range(60)],
                    maxlen=HIST)
                c.mem_h = collections.deque(
                    [c.mem_pct * (0.7 + 0.3 * math.cos(i / 4)) for i in range(60)],
                    maxlen=HIST)
                c.rx_h = collections.deque(
                    [abs(1000 * math.sin(i / 5)) for i in range(60)], maxlen=HIST)
    update_host(model)
    time.sleep(0.2)
    update_host(model)
    import math
    model.cpu_h = collections.deque(
        [40 + 30 * math.sin(i / 4) for i in range(80)], maxlen=HIST)
    model.mem_h = collections.deque(
        [model.mem_pct] * 80, maxlen=HIST)
    model.cpu_cores = [50 + 40 * math.sin(i) for i in range(model.ncpu)]
    model.docker_ver = "test"
    if not SSH_DESTS:
        model.host = os.uname().nodename
    _entry = model.host_stats.get(first_dest or "")
    if _entry is not None:
        # render syncs from the per-host entry; keep the fakes there too
        _entry["docker_ver"] = model.docker_ver
        _entry["hostname"] = model.host
        _entry["cpu_h"] = model.cpu_h
        _entry["mem_h"] = model.mem_h
        _entry["cpu_cores"] = model.cpu_cores
        _entry["ncpu"] = model.ncpu
    app = App(model)
    app.compute_visible()
    sel = app.selected()
    if sel:                      # warm the panel-logs cache synchronously
        app.log_cache[sel.key] = get_logs(sel.id, tail=60,
                                          timestamps=False,
                                          ssh_dest=sel.ssh_dest)
        app.log_fetch_t[sel.key] = time.monotonic()
    w = int(os.environ.get("COLUMNS", 130))
    h = int(os.environ.get("LINES", 42))
    scr = app.render(w, h)
    sys.stdout.write("\n".join(scr.to_lines()) + RESET + "\n")


def apply_cli_theme():
    """Resolve theme from --theme flag, else saved config, else default."""
    name = None
    for i, a in enumerate(sys.argv):
        if a == "--theme" and i + 1 < len(sys.argv):
            name = sys.argv[i + 1]
        elif a.startswith("--theme="):
            name = a.split("=", 1)[1]
    if name is None:
        name = load_config()
    if name:
        set_theme(name)
        return name in THEMES
    return True


def run_interactive_shell(fd, old_termios, cid, name, ssh_dest=None):
    """Drop out of the TUI, exec an interactive shell in the container,
    then hand control back to the caller (which restores the TUI)."""
    # leave raw mode + alt screen so the child owns the real terminal
    sys.stdout.write(RESET + CUR_SHOW + ALT_OFF)
    sys.stdout.flush()
    try:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
    except Exception:
        pass
    os.system("clear")
    print(f"\x1b[1;36m▟▙ dtop\x1b[0m  shell into "
          f"\x1b[1m{name}\x1b[0m ({cid})   —  type 'exit' to return\n")
    # prefer bash, fall back to sh
    script = ("if command -v bash >/dev/null 2>&1; then exec bash; "
              "else exec sh; fi")
    try:
        subprocess.call(wrap_docker(
            ["exec", "-it", cid, "sh", "-c", script], ssh_dest, tty=True))
    except Exception as e:
        print(f"shell error: {e}")
        try:
            input("press enter to return…")
        except EOFError:
            pass
    # re-enter raw mode + alt screen (caller repaints)
    try:
        tty.setraw(fd)
    except Exception:
        pass
    sys.stdout.write(ALT_ON + CUR_HIDE)
    sys.stdout.flush()


USAGE = """dtop {ver} - a btop-styled TUI to monitor & manage Docker containers

usage: dtop [options] [host]

options:
  --ssh DEST       monitor DEST over ssh: an alias from ~/.ssh/config,
                   user@host, or user@host:port (repeat for many hosts)
  --ssh-opt OPT    extra ssh(1) option, repeatable (e.g. -i ~/.ssh/id_x)
  --all            monitor all hosts listed in ~/.ssh/config at once
  --demo           run with curated fake data (great for screenshots/trying it)
  --theme NAME     start with a color theme ({themes})
  --list-themes    list available themes and exit
  --selftest       render one frame to stdout and exit (no TTY needed)
  --version        print version and exit
  -h, --help       show this help and exit

With no host at all, dtop uses $DTOP_SSH (comma-separated), then the
host saved in ~/.config/dtop/config, then (when ~/.ssh/config defines
hosts) a picker listing them; otherwise it monitors this machine.
A bare positional argument is shorthand for --ssh <host>.

In-app keys: press ? for the full list. q to quit.
Config (persisted theme) lives at ~/.config/dtop/config.
Tip: dtop --demo --theme dracula  (then press t to try each theme)
""".format(ver=__version__, themes="/".join(THEME_ORDER))


def main():
    if "-h" in sys.argv or "--help" in sys.argv:
        print(USAGE)
        return
    if "--version" in sys.argv:
        print(f"dtop {__version__}")
        return
    if "--list-themes" in sys.argv:
        for n in THEME_ORDER:
            print(n + ("  (current)" if n == (load_config() or "btop") else ""))
        return
    global DEMO, SSH_DESTS
    DEMO = "--demo" in sys.argv
    try:
        dests = resolve_ssh_dests(sys.argv)
    except ValueError as e:
        sys.stderr.write(f"dtop: {e}\n")
        sys.exit(2)
    SSH_DESTS = dests if dests is not None else []
    unresolved_ssh = dests is None
    ok = apply_cli_theme()
    if "--selftest" in sys.argv or "--once" in sys.argv:
        selftest()
        return
    if not ok:
        sys.stderr.write(f"dtop: unknown theme; options: "
                         f"{', '.join(THEME_ORDER)}\n")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.stderr.write("dtop: needs an interactive terminal "
                         "(try --selftest to render one frame)\n")
        sys.exit(1)

    if unresolved_ssh and not DEMO:
        entries = ssh_config_entries()
        if entries:
            picked = choose_hosts_interactively(
                build_host_options(entries))
            if picked is None:
                return
            SSH_DESTS = picked
            save_config(Theme.name,
                        ssh=(",".join(SSH_DESTS) if SSH_DESTS else "local"))
    if SSH_DESTS and not DEMO:
        reachable = preflight_dests(SSH_DESTS)
        if not reachable:
            sys.stderr.write("dtop: no reachable ssh hosts "
                             "(see warnings above)\n")
            sys.exit(1)
        SSH_DESTS = reachable

    model = Model()
    if DEMO:
        build_demo(model)
        stop = start_demo(model)
    else:
        stop = start_threads(model)
    app = App(model)

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    resize_flag = {"v": True}

    def on_winch(signum, frame):
        resize_flag["v"] = True
    try:
        signal.signal(signal.SIGWINCH, on_winch)
    except (ValueError, AttributeError):
        pass

    try:
        tty.setraw(fd)
        bg = Theme.bg
        sys.stdout.write(ALT_ON + CUR_HIDE + term_bg_seq(bg)
                         + f"{CSI}48;2;{bg[0]};{bg[1]};{bg[2]}m" + CLEAR)
        sys.stdout.flush()
        prev_screen = None
        last_draw = 0.0
        w, h = shutil_size()
        running = True
        while running:
            keys = read_keys(0.12)
            for k in keys:
                if k == "\x03":  # Ctrl-C
                    running = False
                    break
                if not app.handle(k):
                    running = False
                    break
            if not running:
                break
            # terminal-suspending requests (shell into a container,
            # switching hosts)
            if app.request:
                req = app.request
                app.request = None
                if req[0] == "shell" and DEMO:
                    app.set_toast("shell disabled in demo mode", Theme.warn)
                elif req[0] == "shell":
                    cid, name, ssh_dest = (list(req[1:])
                                           + [None, None, None])[:3]
                    run_interactive_shell(fd, old, cid, name, ssh_dest)
                    prev_screen = None
                    bg = Theme.bg
                    sys.stdout.write(f"{CSI}48;2;{bg[0]};{bg[1]};{bg[2]}m"
                                     + CLEAR)
                    app.set_toast(f"exited shell: {name}", Theme.accent)
                elif req[0] == "switchhost" and not DEMO:
                    new_dests = list(req[1]) if len(req) > 1 else []
                    label = req[2] if len(req) > 2 else "local"
                    # suspend the TUI so ssh password/host-key prompts
                    # during preflight work in a cooked terminal
                    sys.stdout.write(RESET + CUR_SHOW + ALT_OFF)
                    sys.stdout.flush()
                    try:
                        termios.tcsetattr(fd, termios.TCSADRAIN, old)
                    except Exception:
                        pass
                    os.system("clear")
                    where = ", ".join(new_dests) if new_dests \
                        else "local machine"
                    print(f"\x1b[1;36m▟▙ dtop\x1b[0m  switching to "
                          f"{where} ...\n")
                    reachable = (preflight_dests(new_dests)
                                 if new_dests else [])
                    switched = not new_dests or bool(reachable)
                    if not switched:
                        print("dtop: connection failed, "
                              "keeping the current host")
                        try:
                            input("press enter to return\u2026")
                        except EOFError:
                            pass
                    try:
                        tty.setraw(fd)
                    except Exception:
                        pass
                    sys.stdout.write(ALT_ON + CUR_HIDE)
                    sys.stdout.flush()
                    prev_screen = None
                    if switched:
                        stop.set()
                        SSH_DESTS = reachable if new_dests else []
                        model.reset_data()
                        save_config(
                            Theme.name,
                            ssh=(",".join(SSH_DESTS) if SSH_DESTS
                                 else "local"))
                        stop = start_threads(model)
                        app = App(model)
                        note = label
                        if new_dests and len(reachable) < len(new_dests):
                            note += (f" ({len(reachable)}/{len(new_dests)}"
                                     " reachable)")
                        app.set_toast(f"host: {note}", Theme.ok)
                    else:
                        app.set_toast("host switch failed", Theme.bad)
                    bg = Theme.bg
                    sys.stdout.write(f"{CSI}48;2;{bg[0]};{bg[1]};{bg[2]}m"
                                     + CLEAR)
            now = time.time()
            if resize_flag["v"]:
                w, h = shutil_size()
                resize_flag["v"] = False
                prev_screen = None
                sys.stdout.write(CLEAR)
            if app.force_redraw:
                app.force_redraw = False
                prev_screen = None
                # repaint terminal bg (incl. window padding) to the new theme
                bg = Theme.bg
                sys.stdout.write(term_bg_seq(bg)
                                 + f"{CSI}48;2;{bg[0]};{bg[1]};{bg[2]}m" + CLEAR)
            if now - last_draw >= 0.2 or keys:
                if w >= 40 and h >= 10:
                    scr = app.render(w, h)
                    out = scr.diff(prev_screen)
                    if out:
                        sys.stdout.write(out)
                        sys.stdout.flush()
                    prev_screen = scr
                else:
                    sys.stdout.write(CLEAR + "terminal too small")
                    sys.stdout.flush()
                    prev_screen = None
                last_draw = now
    finally:
        stop.set()
        sys.stdout.write(RESET + OSC_BG_RESET + CUR_SHOW + ALT_OFF)
        sys.stdout.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def shutil_size():
    cols = lines = 0
    try:
        sz = os.get_terminal_size()
        cols, lines = sz.columns, sz.lines
    except OSError:
        pass
    if cols <= 0:
        cols = int(os.environ.get("COLUMNS", 0) or 0)
    if lines <= 0:
        lines = int(os.environ.get("LINES", 0) or 0)
    return (cols or 80), (lines or 24)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.stdout.write(RESET + OSC_BG_RESET + CUR_SHOW + ALT_OFF)
