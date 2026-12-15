#!/usr/bin/env python3
"""Tests for dtop's ssh remote support. Hermetic: no real ssh/docker
servers are contacted (the integration test uses fake ssh/docker shims
on PATH that execute locally)."""
import io
import os
import re
import subprocess
import sys
import tempfile
import textwrap

import dtop

fails = []


def check(name, fn):
    try:
        fn()
        print(f"  ok   {name}")
    except Exception as e:
        import traceback
        fails.append(name)
        print(f"  FAIL {name}: {e}")
        traceback.print_exc()


def reset_globals():
    dtop.SSH_DESTS = []
    dtop.SSH_OPTS = []


# 1. ~/.ssh/config discovery: aliases, wildcards, Include, key=value form
def t_ssh_config():
    with tempfile.TemporaryDirectory() as td:
        sshdir = os.path.join(td, ".ssh")
        os.makedirs(os.path.join(sshdir, "config.d"))
        with open(os.path.join(sshdir, "config"), "w") as f:
            f.write(textwrap.dedent("""                # comment
                Host bastion prod-*
                    HostName bastion.example.com
                    User ops
                    Port 2222
                Host *.internal !secret.internal
                    HostName internal.example.com
                Host web1 web2
                    HostName 10.0.0.5
                    User deploy
                Include config.d/*.conf
                Host db1
                    HostName=db.internal
                    Port=2200
                """))
        with open(os.path.join(sshdir, "config.d", "extra.conf"), "w") as f:
            f.write("Host cache1\n    HostName cache.internal\n")
        entries = dtop.ssh_config_entries(os.path.join(sshdir, "config"))
        aliases = [a for a, _ in entries]
        assert aliases == ["bastion", "web1", "web2", "cache1", "db1"], aliases
        info = dict(entries)
        assert info["bastion"] == {"hostname": "bastion.example.com",
                                   "user": "ops", "port": "2222"}, info["bastion"]
        assert info["web2"]["hostname"] == "10.0.0.5"
        assert info["db1"] == {"hostname": "db.internal", "port": "2200"}, info["db1"]
        assert dtop.ssh_config_hosts(os.path.join(sshdir, "config")) == aliases
check("ssh_config_entries", t_ssh_config)


# 2. CLI parsing: --ssh (repeatable), positional, --ssh-opt, --theme skip
def t_parse_cli():
    reset_globals()
    dests = dtop.parse_ssh_cli(
        ["dtop", "--ssh", "a@h:2222", "--ssh", "b", "pos1",
         "--theme", "dracula"])
    assert dests == ["a@h:2222", "b", "pos1"], dests
    assert dtop.SSH_OPTS == []
    dests = dtop.parse_ssh_cli(
        ["dtop", "--ssh-opt", "-i ~/.ssh/id_x -J jump", "--ssh=h2"])
    assert dests == ["h2"], dests
    assert dtop.SSH_OPTS == ["-i", "~/.ssh/id_x", "-J", "jump"], dtop.SSH_OPTS
    assert dtop.parse_ssh_cli(["dtop"]) is None
    assert dtop.parse_ssh_cli(["dtop", "--demo"]) is None
    for bad in (["dtop", "--ssh"], ["dtop", "--ssh-opt"]):
        try:
            dtop.parse_ssh_cli(bad)
            raise AssertionError(f"expected ValueError for {bad}")
        except ValueError:
            pass
check("parse_ssh_cli", t_parse_cli)


# 3. --all expands from ssh_config_hosts
def t_parse_all():
    reset_globals()
    orig = dtop.ssh_config_hosts
    dtop.ssh_config_hosts = lambda path=None: ["h1", "h2"]
    try:
        assert dtop.parse_ssh_cli(["dtop", "--all"]) == ["h1", "h2"]
        got = dtop.parse_ssh_cli(["dtop", "--all", "--ssh", "extra"])
        assert got == ["extra", "h1", "h2"], got
    finally:
        dtop.ssh_config_hosts = orig
check("parse_all", t_parse_all)


# 4. precedence: CLI > $DTOP_SSH > saved config > None; saved "local" = []
def t_resolve():
    reset_globals()
    orig = dtop.load_config_values
    try:
        dtop.load_config_values = lambda: {"ssh": "saved1,saved2"}
        os.environ["DTOP_SSH"] = "env1, env2"
        assert dtop.resolve_ssh_dests(["dtop", "--ssh", "cli"]) == ["cli"]
        assert dtop.resolve_ssh_dests(["dtop"]) == ["env1", "env2"]
        del os.environ["DTOP_SSH"]
        assert dtop.resolve_ssh_dests(["dtop"]) == ["saved1", "saved2"]
        dtop.load_config_values = lambda: {"ssh": "local"}
        assert dtop.resolve_ssh_dests(["dtop"]) == []
        dtop.load_config_values = lambda: {}
        assert dtop.resolve_ssh_dests(["dtop"]) is None
    finally:
        dtop.load_config_values = orig
        os.environ.pop("DTOP_SSH", None)
check("resolve_precedence", t_resolve)


# 5. dest splitting (port suffix, IPv6 brackets)
def t_split():
    assert dtop.split_ssh_dest("myserver") == ("myserver", None)
    assert dtop.split_ssh_dest("user@h") == ("user@h", None)
    assert dtop.split_ssh_dest("user@h:2222") == ("user@h", 2222)
    assert dtop.split_ssh_dest("h:22") == ("h", 22)
    assert dtop.split_ssh_dest("[::1]:2200") == ("[::1]", 2200)
    assert dtop.split_ssh_dest("[::1]") == ("[::1]", None)
check("split_ssh_dest", t_split)


# 6. command wrapping: local unchanged, remote goes through ssh
def t_wrap():
    reset_globals()
    assert dtop.wrap_docker(["ps"]) == ["docker", "ps"]
    dtop.SSH_DESTS = ["onlyone"]
    assert dtop.wrap_docker(["ps"])[0] == "ssh"
    reset_globals()
    argv = dtop.wrap_docker(["ps", "-a"], "u@h:2222")
    assert argv[0] == "ssh", argv
    assert "-p" in argv and argv[argv.index("-p") + 1] == "2222", argv
    assert argv[-2] == "u@h", argv
    assert argv[-1] == "docker ps -a", argv
    # regression: args with spaces/shell metachars must survive the
    # ssh join + remote-shell reparse as single arguments
    fmt = dtop.wrap_docker(["ps", "--format", "{{json .}}"], "u@h")[-1]
    assert dtop.shlex.split(fmt) == ["docker", "ps", "--format",
                                     "{{json .}}"], fmt
    exe = dtop.wrap_docker(["exec", "cid", "sh", "-c", "a; b"], "u@h")[-1]
    assert dtop.shlex.split(exe) == ["docker", "exec", "cid", "sh", "-c",
                                     "a; b"], exe
    assert any(a.startswith("ControlPath=") for a in argv), argv
    reset_globals()
check("wrap_docker", t_wrap)


# 7. container keys are unique across hosts
def t_cont_key():
    reset_globals()
    c = dtop.Container("abc123")
    assert c.key == "abc123"
    c.ssh_dest = "srv1"
    c.host_label = "srv1"
    assert c.key == "srv1|abc123"
    assert dtop.key_dest(c.key) == "srv1"
    assert dtop.key_dest("abc123") is None
check("cont_key", t_cont_key)


# 8. remote /proc parsing + update_host into per-host entry (+legacy mirror)
_FIXTURE = (
    "cpu  100 0 100 800 0 0 0 0 0 0\n"
    "cpu0 50 0 50 400 0 0 0 0 0 0\n"
    "cpu1 50 0 50 400 0 0 0 0 0 0\n"
    "MemTotal:       16777216 kB\n"
    "MemAvailable:    8388608 kB\n"
    "SwapTotal:       2097152 kB\n"
    "SwapFree:        1048576 kB\n"
    "0.50 0.40 0.30 1/123 4567\n"
    "remotehost\n"
)


def t_parse_host_text():
    p = dtop.parse_host_text(_FIXTURE)
    assert p["total"] is not None and len(p["cores"]) == 2, p
    assert p["mem"]["MemTotal"] == 16777216 * 1024
    assert p["load"] == (0.5, 0.4, 0.3), p
    assert p["hostname"] == "remotehost", p


def t_update_host_remote():
    reset_globals()
    orig_fetch = dtop.fetch_host_text
    dtop.fetch_host_text = lambda dest=None: _FIXTURE
    dtop.SSH_DESTS = ["srv1"]
    try:
        m = dtop.Model()
        dtop.update_host(m)
        dtop.update_host(m)
        e = m.host_stats["srv1"]
        assert e["hostname"] == "remotehost", e
        assert e["ncpu"] == 2
        assert abs(e["mem_pct"] - 50.0) < 0.01, e["mem_pct"]
        assert m.mem_pct == e["mem_pct"]  # legacy mirror (first host)
    finally:
        dtop.fetch_host_text = orig_fetch
        reset_globals()
check("parse_host_text", t_parse_host_text)
check("update_host_remote", t_update_host_remote)


# 9. preflight keeps reachable dests only
def t_preflight():
    reset_globals()
    orig = dtop.wrap_docker
    dtop.wrap_docker = lambda args, dest=None, tty=False: \
        ["true"] if dest == "good" else ["false"]
    try:
        assert dtop.preflight_dests(["good", "bad"]) == ["good"]
        assert dtop.preflight_dests([]) == []
    finally:
        dtop.wrap_docker = orig
check("preflight_dests", t_preflight)


# 10. picker options: local, each alias, then all-hosts when >1
def t_picker_options():
    entries = [("a", {"hostname": "10.0.0.1", "user": "ops", "port": "22"}),
               ("b", {})]
    opts = dtop.build_host_options(entries)
    assert opts[0] == ("local \u2014 this machine", []), opts
    assert opts[1] == ("a (ops@10.0.0.1:22)", ["a"]), opts
    assert opts[2] == ("b", ["b"]), opts
    assert opts[3][1] == ["a", "b"], opts
check("picker_options", t_picker_options)


# 11. multi-host model renders HOST column; header follows selected host
def t_multi_render():
    reset_globals()
    orig_logs = dtop.get_logs
    dtop.get_logs = lambda *a, **k: ["log line"]
    orig_save = dtop.save_config
    dtop.save_config = lambda *a, **k: None
    dtop.SSH_DESTS = ["srv-a", "srv-b"]
    try:
        m = dtop.Model()
        for dest, cname in (("srv-a", "web-a"), ("srv-b", "web-b")):
            c = dtop.Container("sameid000001")
            c.name = cname
            c.state = "running"
            c.ssh_dest = dest
            c.host_label = dest
            m.conts[c.key] = c
            m.order.append(c.key)
            e = m._entry(dest)
            e["hostname"] = dest + "-host"
            e["docker_ver"] = "29.0"
            e["ncpu"] = 4
        app = dtop.App(m)
        scr = app.render(170, 44)
        joined = "\n".join("".join(row) for row in scr.ch)
        assert "web-a" in joined and "web-b" in joined, "containers missing"
        assert "HOST" in joined, "no HOST column in multi-host mode"
        assert "srv-a" in joined and "srv-b" in joined, "host labels missing"
        assert "2 hosts" in joined, "header should announce host count"
    finally:
        dtop.get_logs = orig_logs
        dtop.save_config = orig_save
        reset_globals()
check("multi_host_render", t_multi_render)


# 12. end-to-end: fake ssh+docker shims, --ssh --selftest renders remote data
def t_e2e_fake_ssh():
    reset_globals()
    repo = os.path.dirname(os.path.abspath(__file__))
    with tempfile.TemporaryDirectory() as td:
        bindir = os.path.join(td, "bin")
        os.makedirs(bindir)
        docker_shim = textwrap.dedent("""\
            #!/usr/bin/env python3
            import json, sys
            a = sys.argv[1:]
            if a[:1] == ["ps"]:
                print(json.dumps({
                    "ID": "aaaa1111222233334444", "Names": "remote-canary",
                    "Image": "img:x", "State": "running", "Status": "Up",
                    "Command": "/bin/true", "Ports": "", "CreatedAt": "",
                    "Networks": "bridge", "HealthStatus": "", "Labels": ""}))
            elif a[:1] == ["stats"]:
                print(json.dumps({
                    "ID": "aaaa1111222233334444", "Name": "remote-canary",
                    "CPUPerc": "12.50%", "MemPerc": "25.00%",
                    "MemUsage": "512MiB / 2GiB", "NetIO": "1kB / 2kB",
                    "BlockIO": "0B / 0B", "PIDs": "7"}))
            elif a[:1] == ["version"]:
                print("29.fake")
            elif a[:1] == ["images"]:
                print("sha256:aaa\\nsha256:bbb")
            elif a[:1] == ["logs"]:
                print("canary log line")
            else:
                print(json.dumps([]))
            """)
        ssh_shim = textwrap.dedent("""\
            #!/bin/sh
            while [ $# -gt 0 ]; do
              case "$1" in
                -p|-o|-i|-J|-F|-l) shift 2 ;;
                -*) shift ;;
                *) break ;;
              esac
            done
            shift
            exec sh -c "$*"
            """)
        def _undent(body):
            # shim sources are indented to function level; strip exactly
            # that (dedent leaves the string's first line untouched)
            return "\n".join(
                ln[12:] if ln.startswith(" " * 12) else ln
                for ln in body.splitlines()) + "\n"

        for name, body in (("docker", docker_shim), ("ssh", ssh_shim)):
            p = os.path.join(bindir, name)
            with open(p, "w") as f:
                f.write(_undent(body))
            os.chmod(p, 0o755)
        env = dict(os.environ)
        env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
        env["HOME"] = td
        env["COLUMNS"] = "140"
        env["LINES"] = "44"
        env.pop("DTOP_SSH", None)
        _dbg = subprocess.run([os.path.join(bindir, "ssh"), "fakehost",
                                 "docker", "ps"],
                                capture_output=True, text=True, env=env)
        assert "remote-canary" in _dbg.stdout, (
            "shim broken rc=%s out=%r err=%r shim=%r"
            % (_dbg.returncode, _dbg.stdout[:400], _dbg.stderr[:800],
               open(os.path.join(bindir, "docker")).read()[:500]))
        r = subprocess.run(
            [sys.executable, os.path.join(repo, "dtop.py"),
             "--ssh", "fakehost", "--selftest"],
            capture_output=True, text=True, timeout=60, env=env, cwd=repo)
        assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
        plain = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout)
        assert "remote-canary" in plain, "fake remote container not rendered"
        assert "via ssh fakehost" in plain, "header should show ssh dest"
        assert "canary log line" in plain, "remote logs not fetched"
check("e2e_fake_ssh_selftest", t_e2e_fake_ssh)


# 13. in-TUI host picker (H): navigate + select sets a switchhost request
def t_hostpick():
    reset_globals()
    orig_entries = dtop.ssh_config_entries
    orig_logs = dtop.get_logs
    dtop.ssh_config_entries = lambda path=None: [
        ("srv1", {"hostname": "10.0.0.1"}), ("srv2", {})]
    dtop.get_logs = lambda *a, **k: ["log"]
    try:
        app = dtop.App(dtop.Model())
        app.handle("H")
        assert app.mode == "hostpick", app.mode
        assert app.host_options[0][1] == []
        assert app.host_sel == 0  # local is current (SSH_DESTS empty)
        scr = app.render(120, 40)
        joined = "\n".join("".join(row) for row in scr.ch)
        assert "select host" in joined and "srv1" in joined, joined[-500:]
        app.handle("j")
        app.handle("j")
        assert app.host_sel == 2
        label = app.host_options[2][0]
        app.handle("enter")
        assert app.mode == "normal", app.mode
        assert app.request == ("switchhost", ["srv2"], label), app.request
        # reopening with srv2 current preselects it; enter is a no-op
        dtop.SSH_DESTS = ["srv2"]
        app.request = None
        app.handle("H")
        assert app.host_options[app.host_sel][1] == ["srv2"], app.host_sel
        app.handle("enter")
        assert app.request is None, app.request
        assert app.mode == "normal"
    finally:
        dtop.ssh_config_entries = orig_entries
        dtop.get_logs = orig_logs
        reset_globals()
check("hostpick_in_tui", t_hostpick)


# 14. explicit CLI dest missing from ssh_config still appears in picker
def t_hostpick_extra_dest():
    reset_globals()
    orig_entries = dtop.ssh_config_entries
    dtop.ssh_config_entries = lambda path=None: [("cfg1", {})]
    dtop.SSH_DESTS = ["user@9.9.9.9:2222"]
    try:
        app = dtop.App(dtop.Model())
        app.open_hostpick()
        flat = [d for _, ds in app.host_options for d in ds]
        assert "user@9.9.9.9:2222" in flat, app.host_options
        assert app.host_options[app.host_sel][1] == ["user@9.9.9.9:2222"]
    finally:
        dtop.ssh_config_entries = orig_entries
        reset_globals()
check("hostpick_explicit_dest", t_hostpick_extra_dest)


# 15. reset_data clears containers/host stats; _dest_active follows SSH_DESTS
def t_reset_and_active():
    reset_globals()
    m = dtop.Model()
    c = dtop.Container("abc123456789")
    c.ssh_dest = "x"
    m.conts[c.key] = c
    m.order.append(c.key)
    m._entry("x")
    dtop.SSH_DESTS = ["x"]
    assert dtop._dest_active("x")
    assert not dtop._dest_active("y")
    assert not dtop._dest_active(None)
    m.reset_data()
    assert not m.conts and not m.order and not m.host_stats
    assert m.mem_pct == 0.0 and m.err == ""
    dtop.SSH_DESTS = []
    assert dtop._dest_active(None)
    assert not dtop._dest_active("x")
    reset_globals()
check("reset_data_and_dest_active", t_reset_and_active)


# 16. extra hotkeys: Space/a toggle, [ ] sort, r refresh, y yank, e/p aliases
def t_hotkeys():
    reset_globals()
    orig_action = dtop.docker_action
    calls = []
    dtop.docker_action = lambda *a, **k: calls.append(a)
    try:
        m = dtop.Model()
        run = dtop.Container("abc123456789")
        run.name = "runner"
        run.state = "running"
        dead = dtop.Container("def456789012")
        dead.name = "stopper"
        dead.state = "exited"
        for c in (run, dead):
            m.conts[c.id] = c
            m.order.append(c.id)
        app = dtop.App(m)
        app.show_all = True  # this check starts from the all-containers view
        app.compute_visible()
        assert len(app.visible) == 2
        app.handle(" ")
        app.compute_visible()
        assert len(app.visible) == 1 and app.visible[0].id == run.id
        app.handle("a")
        app.compute_visible()
        assert len(app.visible) == 2
        # sort prev/next with wraparound
        assert app.sort_i == 0
        app.handle("]")
        assert app.sort_i == 1
        app.handle("[")
        app.handle("[")
        assert app.sort_i == len(dtop.SORT_FIELDS) - 1
        app.handle("]")
        assert app.sort_i == 0
        # refresh wakes the collectors
        app.handle("r")
        assert m.refresh_evt.is_set()
        m.refresh_evt.clear()
        # select the running container for yank/shell/pause checks
        app.compute_visible()
        app.sel = [c.id for c in app.visible].index(run.id)
        buf = io.StringIO()
        old_out = sys.stdout
        sys.stdout = buf
        try:
            app.handle("y")
        finally:
            sys.stdout = old_out
        expect = "\x1b]52;c;" + dtop.base64.b64encode(
            b"abc123456789").decode() + "\x07"
        assert expect in buf.getvalue(), repr(buf.getvalue())
        app.handle("e")
        assert app.request == ("shell", run.id, run.name, None), app.request
        app.request = None
        app.handle("p")
        assert calls and calls[-1][0] == "pause", calls
        app.force_redraw = False
        app.handle("\x0c")
        assert app.force_redraw is True
        assert app.handle("Q") is False
    finally:
        dtop.docker_action = orig_action
        reset_globals()
check("extra_hotkeys", t_hotkeys)


# 17. default view is running-only; the a/Space toggle persists show_all
def t_show_all_default():
    reset_globals()
    orig_load = dtop.load_config_values
    orig_save = dtop.save_config
    captured = {}
    try:
        dtop.load_config_values = lambda: {}
        app = dtop.App(dtop.Model())
        assert app.show_all is False
        dtop.load_config_values = lambda: {"show_all": "1"}
        app = dtop.App(dtop.Model())
        assert app.show_all is True
        dtop.load_config_values = lambda: {"show_all": "0"}
        app = dtop.App(dtop.Model())
        assert app.show_all is False
        dtop.save_config = lambda **k: captured.update(k)
        app.handle("a")
        assert app.show_all is True and captured.get("show_all") == "1", captured
        app.handle(" ")
        assert app.show_all is False and captured.get("show_all") == "0", captured
    finally:
        dtop.load_config_values = orig_load
        dtop.save_config = orig_save
        reset_globals()
check("show_all_default_persisted", t_show_all_default)

reset_globals()
print()
if fails:
    print(f"FAILED: {len(fails)} -> {fails}")
    sys.exit(1)
print("ALL SSH TESTS PASSED")
