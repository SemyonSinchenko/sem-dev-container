"""Dry-run tests for --volume and --ssh-agent (README: "Extra host mounts")
in every launcher that has them.

A --volume is an existing host path, bind-mounted at the same absolute path
(ro by default), after the project and state mounts and before the
read-only .git remount; DEVC_EXTRA_VOLUMES lists them. $HOME and its
ancestors, credential dirs, KeePassXC databases, the project and the state
dir are refused, and so are duplicates. --ssh-agent mounts a unix socket at
/run/devc/ssh-agent.sock (SSH_AUTH_SOCK) and, when it exists, the fake
HOME's ~/.ssh/known_hosts read-only.

Run with:  make test-bins
       or:  python3 -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import os
import shlex
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BINS = Path(__file__).resolve().parents[1] / "bins"
LAUNCHERS = ("run-claude", "run-codex", "run-dsh", "run-pi", "run-pa")
ACP_LAUNCHERS = (("run-claude", "claude-acp-entry"),
                 ("run-codex", "codex-acp-entry"),
                 ("run-dsh", "dsh-acp-entry"))
# Default host state dir (relative to $HOME) per launcher.
STATE_DIRS = {"run-claude": ".claude-personal", "run-codex": ".codex",
              "run-dsh": ".dsh", "run-pi": ".pi", "run-pa": ".prime"}

PASSTHROUGH_KEYS = (
    "ZAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "XAI_API_KEY",
    "PRIME_API_KEY",
    "SSH_AUTH_SOCK",
)

AGENT_SOCK = "/run/devc/ssh-agent.sock"


class ExtraMountsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._tmp.name))
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        self.data = self.root / "data"
        self.data.mkdir()
        self.src = self.home / "src"
        self.src.mkdir()
        stubs = self.root / "stub-bin"
        stubs.mkdir()
        for engine in ("podman", "docker"):
            stub = stubs / engine
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        env = dict(os.environ, HOME=str(self.home))
        env["PATH"] = f"{stubs}{os.pathsep}{env.get('PATH', '')}"
        for key in PASSTHROUGH_KEYS:
            env.pop(key, None)
        self.env = env

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def launch(self, launcher: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(BINS / launcher), "--dry-run", *args],
            cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
            text=True, capture_output=True)

    def tokens(self, launcher: str, *args: str) -> list[str]:
        proc = self.launch(launcher, *args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return shlex.split(proc.stdout)

    @staticmethod
    def values(tokens: list[str], option: str) -> list[str]:
        return [tokens[i + 1] for i, t in enumerate(tokens) if t == option]

    def make_socket(self) -> Path:
        # AF_UNIX paths are limited to ~108 bytes; keep it short.
        sock_dir = Path(tempfile.mkdtemp(prefix="devc-ssh-"))
        self.addCleanup(lambda: (sock_dir / "a").unlink(missing_ok=True) or sock_dir.rmdir())
        path = sock_dir / "a"
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(path))
        self.addCleanup(s.close)
        return Path(os.path.realpath(path))

    # --- --volume ---------------------------------------------------------

    def test_volume_specs_and_env(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher, "--volume", "../data",
                                     "--volume", "~/src:rw")
                mounts = self.values(tokens, "-v")
                self.assertIn(f"{self.data}:{self.data}:ro,z", mounts)
                self.assertIn(f"{self.src}:{self.src}:rw,z", mounts)
                self.assertIn(f"DEVC_EXTRA_VOLUMES={self.data}:ro,{self.src}:rw",
                              self.values(tokens, "-e"))

    def test_volume_explicit_ro_and_no_selinux(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher, "--no-selinux",
                                     "--volume", f"{self.data}:ro",
                                     "--volume", f"{self.src}:rw")
                mounts = self.values(tokens, "-v")
                self.assertIn(f"{self.data}:{self.data}:ro", mounts)
                self.assertIn(f"{self.src}:{self.src}:rw", mounts)

    def test_volume_symlink_is_resolved(self) -> None:
        (self.root / "link").symlink_to(self.data)
        mounts = self.values(self.tokens("run-claude", "--volume", str(self.root / "link")), "-v")
        self.assertIn(f"{self.data}:{self.data}:ro,z", mounts)

    def test_volume_single_file(self) -> None:
        f = self.root / "notes.txt"
        f.write_text("x")
        mounts = self.values(self.tokens("run-codex", "--volume", str(f)), "-v")
        self.assertIn(f"{f}:{f}:ro,z", mounts)

    def test_mount_order(self) -> None:
        git = self.project / ".git"
        for launcher in LAUNCHERS:
            modes = ("rw", "ro", "overlay") if launcher in ("run-claude", "run-codex", "run-dsh") else (None,)
            for mode in modes:
                with self.subTest(launcher=launcher, mode=mode):
                    extra = ["--mount", mode] if mode else []
                    sock = self.make_socket()
                    (self.home / ".ssh").mkdir(exist_ok=True)
                    (self.home / ".ssh" / "known_hosts").touch()
                    mounts = self.values(self.tokens(
                        launcher, *extra, "--volume", str(self.data),
                        "--ssh-agent", str(sock)), "-v")
                    i_vol = mounts.index(f"{self.data}:{self.data}:ro,z")
                    i_sock = mounts.index(f"{sock}:{AGENT_SOCK}:z")
                    i_git = mounts.index(f"{git}:{git}:ro,z")
                    state = self.home / STATE_DIRS[launcher]
                    i_state = next(i for i, m in enumerate(mounts)
                                   if m.startswith(f"{state}:"))
                    self.assertLess(i_state, i_vol)
                    self.assertLess(i_vol, i_sock)
                    self.assertLess(i_sock, i_git)
                    self.assertEqual(i_git, i_vol + 3)  # volume, socket, known_hosts
                    # Every project/state over-mount comes before the volumes.
                    project_like = [i for i, m in enumerate(mounts)
                                    if m.startswith(str(self.project))
                                    and not m.startswith(str(git))]
                    self.assertTrue(all(i < i_vol for i in project_like), mounts)

    def test_absent_without_flags(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher)
                envs = self.values(tokens, "-e")
                self.assertFalse(any(e.startswith(("DEVC_EXTRA_VOLUMES=", "SSH_AUTH_SOCK"))
                                     for e in envs))
                self.assertFalse(any(AGENT_SOCK in m or "known_hosts" in m
                                     for m in self.values(tokens, "-v")))

    def assert_refused(self, launcher: str, args: list[str], reason: str) -> None:
        proc = self.launch(launcher, *args)
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(proc.stdout, "")
        self.assertIn(f"{launcher}: ", proc.stderr)
        self.assertIn(reason, proc.stderr)

    def test_refused_volumes(self) -> None:
        for rel in (".ssh", ".gnupg", ".config/gh", ".aws", ".local/share/keyrings",
                    ".config/sem-dev-container", ".ssh/keys"):
            (self.home / rel).mkdir(parents=True, exist_ok=True)
        (self.root / "db.kdbx").write_text("")
        (self.root / "DB.KDBX").write_text("")
        (self.root / "to-ssh").symlink_to(self.home / ".ssh")
        cases = {
            "/": "refusing to mount /",
            str(self.home): "is $HOME or contains it",
            "~": "is $HOME or contains it",
            str(self.root): "is $HOME or contains it",
            str(self.home / ".ssh"): "holds credentials",
            "~/.ssh/keys": "holds credentials",
            "~/.gnupg": "holds credentials",
            "~/.config/gh": "holds credentials",
            "~/.config": "holds credentials",  # ancestor of ~/.config/gh
            "~/.aws:rw": "holds credentials",
            "~/.local/share/keyrings": "holds credentials",
            "~/.local/share": "holds credentials",
            "~/.config/sem-dev-container": "holds credentials",
            str(self.root / "to-ssh"): "holds credentials",
            str(self.root / "db.kdbx"): "KeePassXC",
            str(self.root / "DB.KDBX") + ":rw": "KeePassXC",
            ".": "overlaps the project dir",
            str(self.project): "overlaps the project dir",
            str(self.project / ".git"): "overlaps the project dir",
            str(self.root / "missing"): "does not exist",
            f"{self.data}:x": "must not contain ':'",
            f"{self.data},y": "must not contain ':'",
            ":ro": "missing host path",
        }
        for launcher in LAUNCHERS:
            for path, reason in cases.items():
                with self.subTest(launcher=launcher, path=path):
                    self.assert_refused(launcher, [f"--volume={path}"], reason)

    def test_refused_project_ancestor(self) -> None:
        # The project lives outside $HOME here, so only the overlap rule fires.
        outer = self.root / "outer"
        project = outer / "proj"
        project.mkdir(parents=True)
        proc = subprocess.run(
            [sys.executable, str(BINS / "run-claude"), "--dry-run", "--volume", str(outer)],
            cwd=project, env=self.env, stdin=subprocess.DEVNULL,
            text=True, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("overlaps the project dir", proc.stderr)

    def test_refused_state_dir(self) -> None:
        for launcher, rel in STATE_DIRS.items():
            state = self.home / rel
            (state / "sub").mkdir(parents=True, exist_ok=True)
            for path in (state, state / "sub"):
                with self.subTest(launcher=launcher, path=path):
                    self.assert_refused(launcher, ["--volume", str(path)],
                                        "overlaps the state dir")

    def test_refused_account_state_dir(self) -> None:
        cfg = self.home / ".config" / "sem-dev-container"
        cfg.mkdir(parents=True)
        state = self.root / "acct-state"
        state.mkdir()
        (cfg / "accounts.tsv").write_text(f"claude@work\tclaude\t{state}\tX\n")
        self.assert_refused("run-claude", ["--account", "work", "--volume", str(state)],
                            "overlaps the state dir")
        # The default state dir is not mounted with --account, so it is allowed.
        default = self.home / ".claude-personal"
        default.mkdir()
        mounts = self.values(self.tokens("run-claude", "--account", "work",
                                         "--volume", str(default)), "-v")
        self.assertIn(f"{default}:{default}:ro,z", mounts)

    def test_refused_duplicates(self) -> None:
        (self.root / "link").symlink_to(self.data)
        for args in ([str(self.data), str(self.data)],
                     [str(self.data), f"{self.data}:rw"],
                     [str(self.data), str(self.root / "link")]):
            with self.subTest(args=args):
                self.assert_refused(
                    "run-dsh", [a for v in args for a in ("--volume", v)], "is given twice")

    def test_refused_run_creates_nothing(self) -> None:
        proc = self.launch("run-claude", "--volume", "/")
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((self.project / ".claude-container").exists())
        self.assertFalse((self.home / ".claude-personal").exists())

    # --- --ssh-agent ------------------------------------------------------

    def test_ssh_agent_with_known_hosts(self) -> None:
        sock = self.make_socket()
        (self.home / ".ssh").mkdir()
        known = self.home / ".ssh" / "known_hosts"
        known.write_text("")
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher, "--ssh-agent", str(sock))
                mounts = self.values(tokens, "-v")
                self.assertIn(f"{sock}:{AGENT_SOCK}:z", mounts)
                self.assertIn(f"{known}:/root/.ssh/known_hosts:ro,z", mounts)
                envs = self.values(tokens, "-e")
                self.assertIn(f"SSH_AUTH_SOCK={AGENT_SOCK}", envs)
                self.assertFalse(any(e.startswith("DEVC_EXTRA_VOLUMES=") for e in envs))
                # Nothing else from ~/.ssh is mounted.
                self.assertEqual([m for m in mounts if "/.ssh" in m.split(":")[0]],
                                 [f"{known}:/root/.ssh/known_hosts:ro,z"])

    def test_ssh_agent_without_known_hosts(self) -> None:
        sock = self.make_socket()
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher, "--no-selinux", "--ssh-agent", str(sock))
                mounts = self.values(tokens, "-v")
                self.assertIn(f"{sock}:{AGENT_SOCK}", mounts)
                self.assertFalse(any("known_hosts" in m for m in mounts))
                self.assertIn(f"SSH_AUTH_SOCK={AGENT_SOCK}", self.values(tokens, "-e"))

    def test_ssh_agent_with_volume(self) -> None:
        sock = self.make_socket()
        tokens = self.tokens("run-codex", "--ssh-agent", str(sock), "--volume", str(self.data))
        envs = self.values(tokens, "-e")
        self.assertIn(f"SSH_AUTH_SOCK={AGENT_SOCK}", envs)
        self.assertIn(f"DEVC_EXTRA_VOLUMES={self.data}:ro", envs)

    def test_ssh_agent_env_override(self) -> None:
        sock = self.make_socket()
        envs = self.values(self.tokens("run-claude", "--ssh-agent", str(sock),
                                       "--env", "SSH_AUTH_SOCK=/x"), "-e")
        self.assertIn("SSH_AUTH_SOCK=/x", envs)
        self.assertNotIn(f"SSH_AUTH_SOCK={AGENT_SOCK}", envs)

    def test_ssh_agent_refused(self) -> None:
        regular = self.root / "not-a-socket"
        regular.write_text("")
        cases = {
            str(regular): "is not a unix socket",
            str(self.data): "is not a unix socket",
            str(self.root / "missing.sock"): "No such file or directory",
        }
        for launcher in LAUNCHERS:
            for path, reason in cases.items():
                with self.subTest(launcher=launcher, path=path):
                    self.assert_refused(launcher, ["--ssh-agent", path], reason)

    # --- ACP --------------------------------------------------------------

    def test_acp_mode(self) -> None:
        sock = self.make_socket()
        git = self.project / ".git"
        for launcher, entry in ACP_LAUNCHERS:
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher, "--acp", "--volume", str(self.data),
                                     "--ssh-agent", str(sock))
                self.assertEqual(tokens[:4], ["podman", "run", "--rm", "-i"])
                self.assertEqual(tokens[-1], entry)
                mounts = self.values(tokens, "-v")
                self.assertLess(mounts.index(f"{self.data}:{self.data}:ro,z"),
                                mounts.index(f"{git}:{git}:ro,z"))
                self.assertIn(f"{sock}:{AGENT_SOCK}:z", mounts)
                envs = self.values(tokens, "-e")
                self.assertIn(f"DEVC_EXTRA_VOLUMES={self.data}:ro", envs)
                self.assertIn(f"SSH_AUTH_SOCK={AGENT_SOCK}", envs)


if __name__ == "__main__":
    unittest.main()
