"""Dry-run tests for --forward-port in every bins/run-* launcher.

Under podman each launcher forwards container 127.0.0.1:7331 to the host
(SearXNG) with `--network pasta:-T,7331`. --forward-port PORT adds one more
`-T,PORT` per distinct port, in the given order, after 7331; duplicates
(including 7331 itself) are dropped. Without the option the network value
is unchanged (tests/test_golden_compat.py). run-dsh web mode keeps
--host-lo-to-ns-lo in front. With docker the option is an error (exit 2).

Run with:  make test-bins
       or:  python3 -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BINS = Path(__file__).resolve().parents[1] / "bins"
LAUNCHERS = ("run-claude", "run-codex", "run-dsh", "run-pi", "run-pa")
ACP_LAUNCHERS = {"run-claude": "claude-acp-entry",
                 "run-codex": "codex-acp-entry",
                 "run-dsh": "dsh-acp-entry"}

PASSTHROUGH_KEYS = (
    "ZAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "XAI_API_KEY",
    "PRIME_API_KEY",
)


class ForwardPortTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(cls._tmp.name))
        home = root / "home"
        home.mkdir()
        cls.project = root / "project"
        cls.project.mkdir()
        (cls.project / ".git").mkdir()
        stubs = root / "stub-bin"
        stubs.mkdir()
        for engine in ("podman", "docker"):
            stub = stubs / engine
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        env = dict(os.environ, HOME=str(home))
        env["PATH"] = f"{stubs}{os.pathsep}{env.get('PATH', '')}"
        for key in PASSTHROUGH_KEYS:
            env.pop(key, None)
        cls.env = env

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def launch(self, launcher: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(BINS / launcher), "--dry-run", *args],
            cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
            text=True, capture_output=True)

    def tokens(self, launcher: str, *args: str) -> list[str]:
        proc = self.launch(launcher, *args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return shlex.split(proc.stdout)

    def network(self, launcher: str, *args: str) -> str:
        tokens = self.tokens(launcher, *args)
        values = [tokens[i + 1] for i, t in enumerate(tokens) if t == "--network"]
        self.assertEqual(len(values), 1, tokens)
        return values[0]

    def test_default_network_unchanged(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                args = ("--engine", "podman", "--shell")
                self.assertEqual(self.network(launcher, *args), "pasta:-T,7331")

    def test_one_extra_port(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                self.assertEqual(
                    self.network(launcher, "--engine", "podman", "--shell",
                                 "--forward-port", "7332"),
                    "pasta:-T,7331,-T,7332")

    def test_ports_deduplicated_in_order(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                self.assertEqual(
                    self.network(launcher, "--engine", "podman", "--shell",
                                 "--forward-port", "8080", "--forward-port", "7331",
                                 "--forward-port", "7332", "--forward-port", "8080"),
                    "pasta:-T,7331,-T,8080,-T,7332")

    def test_acp_mode_forwards_ports(self) -> None:
        for launcher, entry in ACP_LAUNCHERS.items():
            with self.subTest(launcher=launcher):
                tokens = self.tokens(launcher, "--engine", "podman", "--acp",
                                     "--forward-port", "7332")
                self.assertIn("pasta:-T,7331,-T,7332", tokens)
                self.assertEqual(tokens[-1], entry)
                self.assertNotIn("host-lo-to-ns-lo", " ".join(tokens))

    def test_acp_mode_with_account_style_args(self) -> None:
        # The order sysconfig's agent runner uses: options, then `--`.
        tokens = self.tokens("run-claude", "--engine", "podman", "--acp",
                             "--forward-port", "7332", "--", "--debug")
        self.assertIn("pasta:-T,7331,-T,7332", tokens)
        self.assertEqual(tokens[-2:], ["claude-acp-entry", "--debug"])

    def test_dsh_web_mode_keeps_host_lo_to_ns_lo_first(self) -> None:
        self.assertEqual(
            self.network("run-dsh", "--engine", "podman", "--forward-port", "7332"),
            "pasta:--host-lo-to-ns-lo,-T,7331,-T,7332")

    def test_invalid_ports_rejected(self) -> None:
        for launcher in LAUNCHERS:
            for bad in ("0", "65536", "-1", "abc", "80,81", ""):
                with self.subTest(launcher=launcher, port=bad):
                    proc = self.launch(launcher, "--engine", "podman",
                                       f"--forward-port={bad}")
                    self.assertEqual(proc.returncode, 2)
                    self.assertIn("--forward-port", proc.stderr)

    def test_bounds_accepted(self) -> None:
        self.assertEqual(
            self.network("run-pi", "--engine", "podman", "--forward-port", "1",
                         "--forward-port", "65535"),
            "pasta:-T,7331,-T,1,-T,65535")

    def test_docker_rejects_forward_port(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                proc = self.launch(launcher, "--engine", "docker",
                                   "--forward-port", "7332")
                self.assertEqual(proc.returncode, 2)
                self.assertIn("--forward-port needs podman", proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_docker_without_option_still_works(self) -> None:
        for launcher in LAUNCHERS:
            with self.subTest(launcher=launcher):
                self.assertNotIn("--network", self.tokens(launcher, "--engine", "docker"))


if __name__ == "__main__":
    unittest.main()
