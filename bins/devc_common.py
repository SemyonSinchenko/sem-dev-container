"""devc_common — helpers shared by the bins/run-* launchers.

Stdlib only (Python 3.10+). The launchers import it from the directory of
their real (symlink-resolved) path, so installing them as symlinks into
~/.local/bin keeps working; a copied script fails with a hint instead.

Only mechanics that are identical across launchers live here: engine
resolution, the cache bind mounts, the read-only .git remount, the /target
volume name, the env merge, and the multi-agent options (README: "Roles and
capability profiles"). Harness-specific parts (state mounts, passthrough key
lists, ports, entries) stay in the scripts.

The multi-agent options are opaque capabilities: a role name is only used
for paths, volume names and labels. Without them every launcher behaves
exactly as before (tests/test_golden_compat.py).
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import shutil
import stat
import sys
from pathlib import Path

# Host cache dirs (relative to $HOME) and where they are mounted, in the
# order every launcher emits them.
CACHES = [
    (".cargo/registry", "/usr/local/cargo/registry"),
    (".cache/coursier", "/cache/coursier"),
    (".ivy2", "/cache/ivy2"),
    (".cache/uv", "/cache/uv"),
    (".cache/pip", "/cache/pip"),
    (".cache/pypoetry", "/cache/poetry"),
    (".m2/repository", "/cache/maven"),
]

# Container loopback URL of the host SearXNG instance; podman forwards the
# port with `--network pasta:-T,7331`.
SEARXNG_URL = "http://127.0.0.1:7331"
SEARXNG_PORT = 7331


def resolve_engine(engine: str) -> str:
    """Pick a container engine: explicit choice, or auto (podman -> docker)."""
    if engine and engine != "auto":
        return engine
    for candidate in ("podman", "docker"):
        if shutil.which(candidate):
            return candidate
    sys.exit("error: no container engine found (tried podman, docker)")


def has_git_dir(pwd: Path) -> bool:
    """Whether the project has a .git to re-mount read-only (and report)."""
    return (pwd / ".git").exists()


def cache_dirs(home: Path) -> list[Path]:
    """Host cache dirs to create before launch (podman refuses to create them)."""
    return [home / rel for rel, _ in CACHES]


def cache_mounts(home: Path, z: str) -> list[str]:
    """-v specs for the shared build caches; z is ":z" or ""."""
    return [f"{home / rel}:{target}{z}" for rel, target in CACHES]


def git_ro_mount(pwd: Path, selinux: bool) -> list[str]:
    """-v spec re-mounting .git read-only over the project mount.

    The agent can read history and diffs, but every git write (commit, push,
    stash, checkout, rebase) fails inside the container -- commits belong on
    the host, signed with the operator's key. Empty for non-git projects:
    podman would create a stray .git/ dir in them.
    """
    if not has_git_dir(pwd):
        return []
    git_dir = pwd / ".git"
    return [f"{git_dir}:{git_dir}:{'ro,z' if selinux else 'ro'}"]


def target_volume(prefix: str, pwd: Path, role: str | None = None,
                  shared: bool = False) -> str:
    """Named volume for /target, one per host project dir (and role).

    Legacy: <prefix><escaped pwd>. With a role: <prefix>.<role><escaped pwd>.
    The escaped path always starts with "_" and role names contain neither
    "." nor "_", so no project/role pair can produce another pair's name.
    `shared` keeps the legacy name even with a role.
    """
    escaped = str(pwd).replace("/", "_")
    if role is None or shared:
        return prefix + escaped
    return f"{prefix}.{role}{escaped}"


def merge_envs(fixed: dict[str, str], passthrough_keys: list[str],
               extra: list[str], *, forward_searxng: bool = False) -> list[str]:
    """-e specs: fixed, SearXNG, passthrough keys set on the host, then extras.

    `fixed` maps names to KEY=VALUE specs. Kept in a dict keyed by variable
    name so a later entry replaces an earlier one of the same key (last one
    wins): an --env in `extra` overrides a fixed default or a passthrough.
    """
    envs = dict(fixed)
    if forward_searxng:
        envs["SEARXNG_URL"] = f"SEARXNG_URL={SEARXNG_URL}"
    for key in passthrough_keys:
        if os.environ.get(key) is not None:
            envs[key] = key  # bare KEY: container copies the host value
    for spec in extra:
        envs[spec.split("=", 1)[0]] = spec
    return list(envs.values())


# --- multi-agent options ----------------------------------------------------

# Role names end up in paths, volume names and label values.
ROLE_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")

# Label keys set automatically with --role.
LABEL_HARNESS = "sem.harness"
LABEL_PROJECT = "sem.project"
LABEL_ROLE = "sem.role"

# Exit status when the role lock is already held.
EXIT_ROLE_BUSY = 2


def role_name(value: str) -> str:
    """argparse type for --role."""
    if not ROLE_RE.match(value):
        raise argparse.ArgumentTypeError(
            f"invalid role {value!r}: use a lowercase letter followed by up to "
            "31 lowercase letters, digits or '-'")
    return value


def add_role_args(parser: argparse.ArgumentParser, *, lock: bool = True) -> None:
    """Register --role, --shared-target and (if the launcher locks roles)
    --allow-duplicate-role."""
    parser.add_argument("--role", type=role_name, metavar="NAME",
                        help="run as role NAME: per-role session state, per-role "
                             "/target volume, AGENT_ROLE and sem.* labels "
                             "(default: the legacy per-project layout)")
    parser.add_argument("--shared-target", action="store_true",
                        help="with --role: use the project's legacy /target volume "
                             "instead of the per-role one")
    if lock:
        parser.add_argument("--allow-duplicate-role", action="store_true",
                            help="with --role: start even if a container for this "
                                 "role and project is already running")


def check_role_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject role modifiers given without --role."""
    if args.role is not None:
        return
    if args.shared_target:
        parser.error("--shared-target requires --role")
    if getattr(args, "allow_duplicate_role", False):
        parser.error("--allow-duplicate-role requires --role")


def role_labels(harness: str, pwd: Path, role: str | None) -> list[str]:
    """`--label` options identifying a role container (none without a role)."""
    if role is None:
        return []
    labels = [f"{LABEL_HARNESS}={harness}", f"{LABEL_PROJECT}={pwd}",
              f"{LABEL_ROLE}={role}"]
    return [opt for label in labels for opt in ("--label", label)]


def acquire_role_lock(lock_path: Path, role: str, prog: str) -> int:
    """Take the one-container-per-role lock, or exit EXIT_ROLE_BUSY.

    An exclusive, non-blocking flock on `lock_path`, held in an inheritable
    fd so it survives os.execvp into podman/docker (ACP mode). In the other
    modes the launcher itself waits for the container client, so it holds
    the lock. Either way the lock lives exactly as long as the foreground
    container client. The kernel releases it when the last holder exits,
    even on a crash, so there is no stale-lock cleanup. The fd is
    deliberately never closed by the caller.
    """
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        print(f"{prog}: role {role} is already running for this project "
              "(use --allow-duplicate-role to override)", file=sys.stderr)
        sys.exit(EXIT_ROLE_BUSY)
    os.set_inheritable(fd, True)
    return fd


# How the project dir is mounted. rw is today's behaviour; ro makes every
# project write fail; overlay (podman `:O`) lets the agent edit, build and
# test, but discards every project change when the container stops.
MOUNT_MODES = ("rw", "ro", "overlay")


def add_mount_args(parser: argparse.ArgumentParser) -> None:
    """Register --mount. Its default is None so an explicit `--mount rw` can
    be told apart from no flag (only the former exports AGENT_MOUNT_MODE)."""
    parser.add_argument("--mount", choices=MOUNT_MODES, metavar="MODE",
                        help="how the project dir is mounted: rw (default), ro, "
                             "or overlay (throwaway writes; podman only)")


def mount_mode(args: argparse.Namespace) -> str:
    """Effective mount mode (rw when --mount was not given)."""
    return getattr(args, "mount", None) or "rw"


def check_engine_support(args: argparse.Namespace, engine: str, prog: str) -> None:
    """Exit 2 for options the resolved engine cannot honour. Never fall back."""
    if mount_mode(args) == "overlay" and engine != "podman":
        print(f"{prog}: error: --mount overlay needs podman "
              f"({engine} has no :O overlay mounts)", file=sys.stderr)
        sys.exit(2)
    if getattr(args, "timeout", None) is not None and engine != "podman":
        print(f"{prog}: error: --timeout needs podman "
              f"({engine} run has no --timeout)", file=sys.stderr)
        sys.exit(2)
    if getattr(args, "forward_port", None) and engine != "podman":
        print(f"{prog}: error: --forward-port needs podman "
              f"({engine} has no pasta loopback forwarding)", file=sys.stderr)
        sys.exit(2)


def project_mount(pwd: Path, mode: str, selinux: bool) -> str:
    """-v spec for the project dir itself (always the first -v).

    podman rejects :O combined with :z, and the §4 spike showed :O works on
    never-labelled projects, so overlay carries no SELinux suffix.
    """
    if mode == "overlay":
        return f"{pwd}:{pwd}:O"
    if mode == "ro":
        return f"{pwd}:{pwd}:{'ro,z' if selinux else 'ro'}"
    return f"{pwd}:{pwd}{':z' if selinux else ''}"


def mount_envs(args: argparse.Namespace) -> list[str]:
    """AGENT_MOUNT_MODE, only when --mount was given explicitly."""
    return [] if args.mount is None else [f"AGENT_MOUNT_MODE={args.mount}"]


# Project subdirs an outbox must never be inside: git state (mounted
# read-only) and the launchers' own per-project session state.
OUTBOX_FORBIDDEN = (".git", ".claude-container", ".codex-container", ".dsh")


def add_outbox_args(parser: argparse.ArgumentParser) -> None:
    """Register --outbox."""
    parser.add_argument("--outbox", metavar="PATH",
                        help="directory inside the project (relative to it, or "
                             "absolute) bind-mounted rw at the same path on top of "
                             "the project mount: the one persistent writable place "
                             "under ro/overlay; exported as AGENT_OUTBOX")


def resolve_outbox(pwd: Path, value: str | None, prog: str) -> Path | None:
    """Canonical outbox path, or exit 2 if it is not a safe dir in the project.

    Resolving first makes a symlink that points outside the project fail the
    containment check like any other outside path.
    """
    if value is None:
        return None

    def reject(reason: str) -> None:
        print(f"{prog}: error: --outbox {value}: {reason}", file=sys.stderr)
        sys.exit(2)

    out = (pwd / value).resolve()
    if out == pwd:
        reject("must be a directory inside the project, not the project itself")
    if pwd not in out.parents:
        reject(f"resolves to {out}, outside the project {pwd}")
    for name in OUTBOX_FORBIDDEN:
        forbidden = pwd / name
        if out == forbidden or forbidden in out.parents:
            reject(f"must not be inside {forbidden}")
    if out.exists() and not out.is_dir():
        reject(f"{out} exists and is not a directory")
    return out


def ensure_outbox(out: Path | None) -> None:
    """Create the outbox on the host (podman refuses to create bind sources).
    Its contents are never touched: the orchestrator owns them."""
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)


def outbox_mount(out: Path | None, selinux: bool) -> list[str]:
    """-v spec for the outbox: rw at the same absolute path. Mounted in every
    mode when given (redundant but harmless under rw)."""
    if out is None:
        return []
    return [f"{out}:{out}{':z' if selinux else ''}"]


def outbox_envs(out: Path | None) -> list[str]:
    """AGENT_OUTBOX, only when --outbox was given."""
    return [] if out is None else [f"AGENT_OUTBOX={out}"]


# Label keys accepted by --label (podman/docker accept more; this keeps keys
# predictable for `podman ps --filter label=...`).
LABEL_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def label_spec(value: str) -> str:
    """argparse type for --label KEY=VALUE."""
    key, sep, _ = value.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError(f"invalid label {value!r}: expected KEY=VALUE")
    if not LABEL_KEY_RE.match(key):
        raise argparse.ArgumentTypeError(
            f"invalid label key {key!r}: use lowercase letters, digits, '.', '_' "
            "or '-', starting with a letter or digit")
    return value


def positive_seconds(value: str) -> int:
    """argparse type for --timeout SECONDS."""
    try:
        seconds = int(value, 10)
    except ValueError:
        seconds = 0
    if seconds <= 0:
        raise argparse.ArgumentTypeError(
            f"invalid timeout {value!r}: expected a positive number of seconds")
    return seconds


def add_identity_args(parser: argparse.ArgumentParser) -> None:
    """Register --label, --name and --timeout."""
    parser.add_argument("--label", action="append", default=[], type=label_spec,
                        metavar="KEY=VALUE",
                        help="container label (repeatable); overrides an automatic "
                             "sem.* label with the same key")
    parser.add_argument("--name", metavar="NAME",
                        help="container name (the engine rejects a name in use)")
    parser.add_argument("--timeout", type=positive_seconds, metavar="SECONDS",
                        help="hard stop: the engine kills the container after SECONDS "
                             "(podman only; `podman run` then exits 255)")


# `--acp`: the container's stdout is the ACP JSON-RPC stream (prompts,
# replies, tool output).  The engine's default log driver (journald on
# Fedora) would copy all of it into the user journal, line by line, under the
# container name.  The ACP client already has the stream; keep no copy.
# docker and podman both accept `none`.
ACP_LOG_OPTIONS = ["--log-driver", "none"]


def engine_run_options(harness: str, pwd: Path, args: argparse.Namespace) -> list[str]:
    """Options placed right after `run --rm -i/-it`: labels, --name, --timeout.

    Automatic role labels come first, then --label in the given order. A user
    label replaces an automatic one with the same key, so only the user's is
    emitted. Empty without the multi-agent options.
    """
    user = getattr(args, "label", [])
    user_keys = {spec.partition("=")[0] for spec in user}
    auto = role_labels(harness, pwd, getattr(args, "role", None))
    opts = []
    for flag, spec in zip(auto[::2], auto[1::2]):
        if spec.partition("=")[0] not in user_keys:
            opts += [flag, spec]
    for spec in user:
        opts += ["--label", spec]
    if getattr(args, "name", None) is not None:
        opts += ["--name", args.name]
    if getattr(args, "timeout", None) is not None:
        opts += ["--timeout", str(args.timeout)]
    return opts


# --- sysconfig: --account and --guix ----------------------------------------
#
# Both are opt-in: without them every launcher emits exactly what it did
# before (tests/test_golden_compat.py). See README: "Accounts and Guix".

# Generated by sysconfig (home/secrets.scm) from secrets/registry.sexp:
# "<tool>@<profile>\t<tool>\t<state dir>\t<config var>", `#` comments,
# "$HOME/" prefix allowed in the state dir.
ACCOUNTS_FILE = Path(".config/sem-dev-container/accounts.tsv")
ACCOUNT_RE = re.compile(r"^[a-z][a-z0-9-]*(@[a-z][a-z0-9-]*)?$")


def add_account_args(parser: argparse.ArgumentParser) -> None:
    """Register --account."""
    parser.add_argument("--account", metavar="NAME",
                        help="mount the state dir of account NAME (`work`, or the full "
                             "`<tool>@work`) from ~/" + str(ACCOUNTS_FILE) +
                             " instead of the launcher's default state dir")


def account_state_dir(home: Path, tool: str, account: str | None,
                      prog: str) -> tuple[str, Path] | None:
    """(full account name, host state dir) for --account, or None without it.

    Only that account's dir is mounted: other accounts of the same tool and
    other tools' dirs stay outside the container. Exits with a message when
    the account is unknown or belongs to another tool.
    """
    if account is None:
        return None
    if not ACCOUNT_RE.match(account):
        sys.exit(f"{prog}: invalid --account {account!r}")
    name = account if "@" in account else f"{tool}@{account}"
    table = home / ACCOUNTS_FILE
    try:
        lines = table.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        sys.exit(f"{prog}: --account needs {table} (generated by sysconfig): {exc}")
    for line in lines:
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) < 3 or fields[0] != name:
            continue
        if fields[1] != tool:
            sys.exit(f"{prog}: account {name} belongs to {fields[1]}, not {tool}")
        raw = fields[2]
        if raw.startswith("$HOME/"):
            path = home / raw[len("$HOME/"):]
        elif raw.startswith("~/"):
            path = home / raw[2:]
        else:
            path = Path(raw)
        if not path.is_absolute():
            sys.exit(f"{prog}: account {name}: state dir {raw!r} is not absolute")
        return name, path
    known = sorted(l.split("\t", 1)[0] for l in lines
                   if l.strip() and not l.startswith("#")
                   and l.split("\t", 1)[0].startswith(tool + "@"))
    sys.exit(f"{prog}: unknown account {name}; {table} has: {', '.join(known) or 'none'}")


def account_envs(account: tuple[str, Path] | None) -> list[str]:
    """SEM_AGENT_ACCOUNT=<name> for --account; empty without it."""
    return [] if account is None else [f"SEM_AGENT_ACCOUNT={account[0]}"]


GUIX_MODES = ("volume", "host")
# Same named volumes as sysconfig's bin/guix-sandbox.sh, so an existing
# sandbox store carries over and that script is no longer needed.
GUIX_VOLUME_PREFIX = "guix-sandbox"
GUIX_VOLUMES = [("gnu", "/gnu"), ("var-guix", "/var/guix"),
                ("etc-guix", "/etc/guix"), ("root-config-guix", "/root/.config/guix")]
# `nested` privileges of guix-sandbox.sh: chroot builds of a guix-daemon
# inside rootless podman (user namespace of the invoking user).
GUIX_NESTED_OPTIONS = ["--cap-add=SYS_ADMIN", "--cap-add=NET_ADMIN",
                       "--security-opt", "label=disable",
                       "--security-opt", "seccomp=unconfined",
                       "--security-opt", "unmask=ALL", "--device", "/dev/fuse"]
GUIX_HOST_STORE = "/gnu/store"
GUIX_HOST_SOCKET = "/var/guix/daemon-socket/socket"


def add_guix_args(parser: argparse.ArgumentParser) -> None:
    """Register --guix."""
    parser.add_argument("--guix", choices=GUIX_MODES, metavar="MODE",
                        help="Guix in the container: `volume` (own store and daemon in "
                             "named volumes, nested privileges) or `host` (host /gnu/store "
                             "read-only + host daemon socket); see README")


def host_guix_client(prog: str) -> str:
    """The host's `guix` resolved into /gnu/store (visible read-only inside)."""
    found = shutil.which("guix")
    if found is None:
        sys.exit(f"{prog}: --guix host needs `guix` on the host PATH")
    real = os.path.realpath(found)
    if not real.startswith(GUIX_HOST_STORE + "/"):
        sys.exit(f"{prog}: --guix host: {found} resolves to {real}, not into "
                 f"{GUIX_HOST_STORE}")
    return real


def guix_run_options(mode: str | None) -> list[str]:
    """Extra `run` options: nested privileges for `volume`; for `host`, no
    SELinux relabel (a :z on the host store would relabel it)."""
    if mode == "volume":
        return list(GUIX_NESTED_OPTIONS)
    if mode == "host":
        return ["--security-opt", "label=disable"]
    return []


def guix_mounts(mode: str | None) -> list[str]:
    """-v specs. `host` deliberately mounts neither /var/guix/profiles nor
    ~/.guix-home: the agent can build, but cannot switch the human's
    profiles."""
    if mode == "volume":
        return [f"{GUIX_VOLUME_PREFIX}-{name}:{target}" for name, target in GUIX_VOLUMES]
    if mode == "host":
        return [f"{GUIX_HOST_STORE}:{GUIX_HOST_STORE}:ro",
                f"{GUIX_HOST_SOCKET}:{GUIX_HOST_SOCKET}"]
    return []


def guix_envs(mode: str | None, prog: str) -> list[str]:
    if mode == "volume":
        # The store lives in the volumes; the daemon is started by
        # sysconfig's sandbox/bootstrap-guix.sh (idempotent).
        return ["SEM_GUIX=volume"]
    if mode == "host":
        return ["SEM_GUIX=host",
                f"GUIX_DAEMON_SOCKET={GUIX_HOST_SOCKET}",
                f"SEM_GUIX_CLIENT={host_guix_client(prog)}"]
    return []


# --- extra host mounts: --volume and --ssh-agent ----------------------------
#
# Both are opt-in: without them every launcher emits exactly what it did
# before (tests/test_golden_compat.py). See README: "Extra host mounts".

VOLUME_MODES = ("ro", "rw")
# Host dirs (relative to $HOME) that hold credentials or the launchers' own
# config. A --volume may be neither inside nor equal to one of them, nor an
# ancestor of one (mounting ~/.config would expose ~/.config/gh).
VOLUME_FORBIDDEN = (".ssh", ".gnupg", ".config/gh", ".aws",
                    ".local/share/keyrings", ".config/sem-dev-container")
# Where --ssh-agent puts the host agent socket, and SSH_AUTH_SOCK with it.
SSH_AGENT_TARGET = "/run/devc/ssh-agent.sock"
# Mounted read-only with --ssh-agent when it exists on the host, so the
# agent's ssh can verify host keys; its contents are never read here.
KNOWN_HOSTS = Path(".ssh/known_hosts")
KNOWN_HOSTS_TARGET = "/root/.ssh/known_hosts"


def add_extra_mount_args(parser: argparse.ArgumentParser) -> None:
    """Register --volume and --ssh-agent."""
    parser.add_argument("--volume", action="append", default=[],
                        metavar="HOST[:ro|:rw]",
                        help="bind-mount the existing host path HOST at the same "
                             "absolute path (repeatable; mode ro by default); "
                             "listed in DEVC_EXTRA_VOLUMES")
    parser.add_argument("--ssh-agent", metavar="SOCKET",
                        help="mount the host ssh-agent unix socket SOCKET at "
                             f"{SSH_AGENT_TARGET} (SSH_AUTH_SOCK), plus "
                             f"~/{KNOWN_HOSTS} read-only when it exists")


def _forms(path: Path) -> set[Path]:
    """A path as given and with symlinks resolved, so either spelling of
    $HOME or the project (e.g. /home vs /var/home) is caught."""
    return {path, path.resolve()}


def _overlaps(a: Path, b: Path) -> bool:
    """a and b are the same path, or one contains the other."""
    return a == b or a in b.parents or b in a.parents


def resolve_volumes(values: list[str], home: Path, pwd: Path, state: Path,
                    prog: str) -> list[tuple[Path, str]]:
    """(canonical host path, mode) per --volume, or exit with a message.

    The path is expanded (`~`), made absolute against the project dir and
    resolved, so a symlink is judged by where it points. `state` is the host
    state dir the launcher mounts (the default one, or the --account one).
    """
    homes = _forms(home)
    projects = _forms(pwd)
    states = _forms(state)
    forbidden = {f for rel in VOLUME_FORBIDDEN for h in homes for f in _forms(h / rel)}
    seen: dict[Path, str] = {}
    out: list[tuple[Path, str]] = []
    for value in values:
        def reject(reason: str) -> None:
            sys.exit(f"{prog}: --volume {value}: {reason}")

        raw, mode = value, "ro"
        for m in VOLUME_MODES:
            if value.endswith(":" + m):
                raw, mode = value[:-len(m) - 1], m
                break
        if not raw:
            reject("missing host path")
        if ":" in raw or "," in raw:
            reject("the path must not contain ':' or ',' (mode is :ro or :rw)")
        path = (pwd / Path(raw).expanduser()).resolve()
        if not path.exists():
            reject(f"{path} does not exist")
        if path == Path("/"):
            reject("refusing to mount /")
        if any(path == h or path in h.parents for h in homes):
            reject(f"{path} is $HOME or contains it")
        for f in sorted(forbidden):
            if _overlaps(path, f):
                reject(f"{path} overlaps {f}, which holds credentials or launcher config")
        if path.name.lower().endswith(".kdbx") or raw.lower().endswith(".kdbx"):
            reject("refusing to mount a KeePassXC database")
        for p in sorted(projects):
            if _overlaps(path, p):
                reject(f"{path} overlaps the project dir {p} (already mounted)")
        for s in sorted(states):
            if _overlaps(path, s):
                reject(f"{path} overlaps the state dir {s} (already mounted)")
        if path in seen:
            reject(f"{path} is given twice")
        seen[path] = mode
        out.append((path, mode))
    return out


def ssh_agent_socket(value: str | None, prog: str) -> Path | None:
    """Canonical host ssh-agent socket for --ssh-agent, or exit with a message."""
    if value is None:
        return None
    path = Path(value).expanduser().resolve()
    try:
        st = os.stat(path)
    except OSError as exc:
        sys.exit(f"{prog}: --ssh-agent {value}: {exc.strerror}")
    if not stat.S_ISSOCK(st.st_mode):
        sys.exit(f"{prog}: --ssh-agent {value}: {path} is not a unix socket")
    if ":" in str(path) or "," in str(path):
        sys.exit(f"{prog}: --ssh-agent {value}: the path must not contain ':' or ','")
    return path


def extra_mounts(volumes: list[tuple[Path, str]], ssh_sock: Path | None,
                 home: Path, selinux: bool) -> list[str]:
    """-v specs for --volume (same path in the container) and --ssh-agent.

    The launchers place them after the project and state mounts and before
    the read-only .git remount, so nothing here can undo that remount.
    """
    z = ",z" if selinux else ""
    specs = [f"{path}:{path}:{mode}{z}" for path, mode in volumes]
    if ssh_sock is not None:
        specs.append(f"{ssh_sock}:{SSH_AGENT_TARGET}{':z' if selinux else ''}")
        known_hosts = home / KNOWN_HOSTS
        if known_hosts.exists():
            specs.append(f"{known_hosts}:{KNOWN_HOSTS_TARGET}:ro{z}")
    return specs


def extra_mount_envs(volumes: list[tuple[Path, str]], ssh_sock: Path | None) -> list[str]:
    """DEVC_EXTRA_VOLUMES (comma-separated PATH:MODE) with --volume, and
    SSH_AUTH_SOCK with --ssh-agent; empty without them."""
    envs = []
    if volumes:
        envs.append("DEVC_EXTRA_VOLUMES=" +
                    ",".join(f"{path}:{mode}" for path, mode in volumes))
    if ssh_sock is not None:
        envs.append(f"SSH_AUTH_SOCK={SSH_AGENT_TARGET}")
    return envs


# --- --forward-port: more host loopback ports ------------------------------
#
# Under podman the container's network is pasta, and `-T PORT` forwards
# connections to container 127.0.0.1:PORT to host 127.0.0.1:PORT (outbound
# only: nothing on the host can reach the container through it). SearXNG's
# port is always forwarded; --forward-port adds more, e.g. a host-side MCP
# server. Podman splits the `pasta:` option string on commas into separate
# pasta arguments, so a port list cannot be one comma-separated `-T` value:
# every port gets its own `-T` (pasta accepts the option repeatedly).


def tcp_port(value: str) -> int:
    """argparse type for --forward-port PORT."""
    try:
        port = int(value, 10)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(
            f"invalid port {value!r}: expected an integer from 1 to 65535")
    return port


def add_forward_port_args(parser: argparse.ArgumentParser) -> None:
    """Register --forward-port."""
    parser.add_argument("--forward-port", action="append", default=[], type=tcp_port,
                        metavar="PORT",
                        help="also forward container 127.0.0.1:PORT to host "
                             f"127.0.0.1:PORT, like SearXNG's {SEARXNG_PORT} "
                             "(repeatable; duplicates ignored; podman only)")


def forwarded_ports(args: argparse.Namespace) -> list[int]:
    """SearXNG's port, then the --forward-port ports in order, without
    duplicates."""
    ports = [SEARXNG_PORT]
    for port in getattr(args, "forward_port", []):
        if port not in ports:
            ports.append(port)
    return ports


def pasta_network(args: argparse.Namespace, *pre: str) -> str:
    """The `--network` value for podman: `pasta:` + PRE options + one
    `-T,PORT` per forwarded port. Without --forward-port this is exactly
    `pasta:[PRE,]-T,7331`."""
    opts = list(pre)
    for port in forwarded_ports(args):
        opts += ["-T", str(port)]
    return "pasta:" + ",".join(opts)
