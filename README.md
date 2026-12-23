# sem-dev-container

Layered dev containers for agentic development. A single heavy **shared**
base image carries all compilers, runtimes, and tools; each agent harness
(pi, prime-agent, dsh, claude, codex) is a thin layer on top.

┌────────────────────────┐ ┌──────────────────────┐ ┌───────────────────────┐ ┌─────────────────────┐ ┌─────────────────────┐
│ pi (thin)              │ │ prime-agent (thin)   │ │ dsh (thin)            │ │ claude (thin)       │ │ codex (thin)        │
│ • pi coding agent      │ │ • prime-agent CLI    │ │ • dsh web + ACP (npm) │ │ • claude CLI (npm)  │ │ • codex CLI (npm)   │
│ • openspec CLI (shared)│ │ • IPython kernel venv│ │ • RPC + ACP clients   │ │ • claude-agent-acp  │ │ • codex-acp         │
├────────────────────────┴─┴──────────────────────┴─┴───────────────────────┴─┴─────────────────────┴─┴─────────────────────┤
│ shared (heavy, ~everything)                                                                                               │
│  Ubuntu 26.04 base                                                                                                        │
│  • build-essential, cmake, ninja, protoc, gdb (built from source)                                                         │
│  • Catch2 v3, clang-format, Boost.Graph; Apache Arrow apt source (no Arrow packages installed)                            │
│  • Java 8/11/17/21/25 (+use-java), sbt, Maven (cache → /cache)                                                            │
│  • Node 24, buf, uv + Python 3.10–3.15, poetry, pre-commit, openspec CLI                                                  │
│  • zig (cargo-zigbuild), Rust toolchain + rust-analyzer/clippy                                                            │
│  • Go + open-spdd, hardwood-cli (Parquet), AWS CLI v2                                                                     │
│  • emacs-nox (30.x) + gnuplot; fd/rg preinstalled so agents reuse them                                                    │
│  • openssh-client + rsync (push code/results to remote benchmark hosts)                                                   │
│  • shared caches under /cache for host bind-mounts                                                                        │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

## Build

```sh
make shared        # podman build -f shared/Dockerfile -t dev-shared .
make pi            # + pi agent
make prime-agent   # + prime-agent agent
make dsh           # + DeepSeek Harness (dsh web and acp profiles)
make claude        # + Claude Code (TUI + claude-agent-acp)
make codex         # + Codex (TUI + codex-acp)
make all           # all harnesses
```

Docker instead of podman: `make ENGINE=docker all`.

The shared base is reusable: a new harness is just a `FROM dev-shared`
Dockerfile in its own subfolder plus a `make` target.

## Run

```sh
# pi
podman run --rm -it -v "$PWD:/work" dev-pi

# prime-agent (run inside the project dir it should work on)
cd /path/to/project
podman run --rm -it -v "$PWD:/work" -w /work dev-prime-agent

# dsh — use run-dsh: it mounts caches/state and picks a free host port
cd /path/to/project
run-dsh

# dsh as an ACP stdio server for agent-shell/acp.el (no port, no URL)
run-dsh --acp

# Claude Code: TUI by default, ACP stdio server with --acp
run-claude
run-claude --acp

# Codex: TUI by default, ACP stdio server with --acp
run-codex
run-codex --acp
```

With `--acp` the container runs with `--log-driver none`: its stdout is the
ACP JSON-RPC stream, and the engine's default log driver (journald on
Fedora) would copy every prompt, reply and tool output into the user journal.
The ACP client already has the stream; `podman logs` shows nothing for these
containers.

## Layout

| Path | Role |
|------|------|
| `shared/Dockerfile`    | heavy base: compilers, runtimes, generic tools, caches, openspec CLI |
| `pi/Dockerfile`        | `FROM dev-shared` + pi coding agent |
| `prime-agent/Dockerfile` | `FROM dev-shared` + prime-agent + its IPython kernel venv |
| `bins/run-pi`          | run the `dev-pi` container with host caches/state mounted |
| `bins/run-pa`          | run the `dev-prime-agent` container with host caches/state mounted |
| `bins/run-dsh`         | run the `dev-dsh` container attached to its logs; publishes a free port from 30780–30789, or serves ACP over stdio with `--acp` |
| `bins/run-claude`      | run the `dev-claude` container: the `claude` TUI, or an ACP stdio server with `--acp`; per-project session state over-mounted from `<project>/.claude-container` |
| `bins/run-codex`       | run the `dev-codex` container: the `codex` TUI, or an ACP stdio server with `--acp`; per-project session state over-mounted from `<project>/.codex-container` |
| `bins/run-check`       | run a deterministic check (tests, lint) in `dev-shared`: no agent, no credentials, throwaway overlay of the project by default; exit status is the check's |
| `bins/devc_common.py`  | helpers shared by the `run-*` launchers (engine, cache mounts, `.git` ro remount, `/target` volume, env merge, the multi-agent options); found next to the symlink-resolved script |
| `dsh/Dockerfile`       | `FROM dev-shared` + dsh CLI (npm) + pnpm + both foreground wrappers |
| `dsh/dsh-web-entry`    | container-side web wrapper: binds the container IP; Ctrl-D/Ctrl-C stops the harness |
| `dsh/dsh-acp-entry`    | container-side ACP wrapper: foreground stdio, quiet profile preflight, execs `dsh --profile acp` |
| `dsh/project-workspace.mjs` | boot plugin: registers the project folder as the session Workspace |
| `dsh/project-workspace.patch.yml` | overlay: points sessions/storages/attachments at `<project>/.dsh` |
| `dsh/searxng-search.mjs` | native `web_search` provider backed by the host SearXNG instance |
| `dsh/searxng-search.patch.yml` | overlay: selects the SearXNG provider for `web_search` |
| `dsh/dev-container.mjs` | image-local policy plugin: container runtime context, access policy + git-write guard |
| `dsh/dev-container.patch.yml` | overlay: loads the dev-container policy plugin |
| `dsh/permission.patch.yml` | overlay: maps `DSH_PERMISSION_MODE` to the default permission preset |
| `dsh/acp-commands.mjs` | ACP tap: advertises user-invocable skills and host slash commands, executes host commands locally |
| `dsh/acp-commands.patch.yml` | overlay: replaces the stock `acp` row with the command-advertising tap |
| `dsh/dev-container.test.mjs` | unit tests for the policy parser and prompt text |
| `dsh/acp-commands.test.mjs` | unit tests for the ACP tap plus an upstream `dsh-acp` stream canary |
| `claude/Dockerfile`    | `FROM dev-shared` + Claude Code CLI + `claude-agent-acp` adapter (npm) + container policy |
| `claude/claude-dev-entry` | image ENTRYPOINT: renders the managed settings from `CLAUDE_PERMISSION_MODE`, adds a "This run" section to `CLAUDE.md` for multi-agent runs, then execs its arguments |
| `claude/claude-acp-entry` | container-side ACP wrapper: checks the per-project mounts, execs `claude-agent-acp` |
| `claude/managed-settings.template.json` | managed settings: initial permission mode + git-write deny rules |
| `codex/Dockerfile`     | `FROM dev-shared` + Codex CLI + `codex-acp` adapter (npm) + container policy |
| `codex/codex-dev-entry` | image ENTRYPOINT: validates `CODEX_PERMISSION_MODE`, renders `/etc/codex/managed_config.toml` (developer instructions with a "This run" section for multi-agent runs, project trust), then execs its arguments |
| `codex/codex-acp-entry` | container-side ACP wrapper: checks the per-project mounts, execs `codex-acp` |
| `codex/codex-wrapper`  | installed as `/usr/local/bin/codex`: maps `CODEX_PERMISSION_MODE` to sandbox/approval `-c` overrides, execs the real `codex` |
| `tests/test_run_dsh.py` | dry-run contract tests for `run-dsh` web/ACP modes |
| `tests/test_run_claude.py` | dry-run contract tests for `run-claude` TUI/ACP modes |
| `tests/test_run_codex.py` | dry-run contract tests for `run-codex` TUI/ACP modes |
| `tests/test_devc_common.py` | unit tests for `devc_common` plus the symlinked/copied launcher install check |
| `tests/test_golden_compat.py` | golden tests: every `run-*` launcher's `--dry-run` command stays byte-identical |
| `tests/test_run_check.py` | tests for `run-check`: mounts, no credentials, `--target-from`, exit status |
| `tests/test_roles.py` | `--role`: per-role state and volumes, labels, the role lock |
| `tests/test_mount_modes.py` | `--mount rw\|ro\|overlay`: mount specs, DSH state bind, docker refusal |
| `tests/test_outbox.py` | `--outbox`: validation, creation, mount order |
| `tests/test_identity.py` | `--label`, `--name`, `--timeout` |
| `tests/test_extra_mounts.py` | `--volume` and `--ssh-agent`: specs, every refusal, order before the `.git` remount, env vars, socket check, `known_hosts` |
| `tests/test_forward_ports.py` | `--forward-port`: pasta `-T` list per launcher and mode, dedup, port validation, docker refusal |
| `tests/test_claude_entry.py` | `claude-dev-entry`: `CLAUDE.md` untouched by default, "This run" section, no stdout |
| `tests/test_codex_entry.py` | `codex-dev-entry` and the `codex` wrapper: managed config, "This run" section identical to Claude's, mode mapping, no stdout |
| `tests/golden/` | expected `--dry-run` output per launcher and case (normalised paths/port), plus snapshots of the default DSH environment text |
| `.m2/settings.xml`     | global Maven settings, COPYed into the shared layer |
| `Makefile`             | image build targets (`make all`, `make dsh`, `make claude`, `make codex`, …) plus `make test-dsh` / `make test-bins` |

## Running: bins/run-pi, run-pa, run-dsh, run-claude, run-codex, and run-check

The old `run-pi` bash function in `.bashrc` is replaced by standalone
Python 3 scripts (stdlib only, Python 3.10+), one per harness. Symlink them
into `~/.local/bin` (or anywhere on `$PATH`):

```sh
ln -s ~/sem-dev-container/bins/run-pi ~/.local/bin/run-pi
ln -s ~/sem-dev-container/bins/run-pa ~/.local/bin/run-pa
ln -s ~/sem-dev-container/bins/run-dsh ~/.local/bin/run-dsh
ln -s ~/sem-dev-container/bins/run-claude ~/.local/bin/run-claude
ln -s ~/sem-dev-container/bins/run-codex ~/.local/bin/run-codex
ln -s ~/sem-dev-container/bins/run-check ~/.local/bin/run-check
```

The scripts do what the bash function did: `mkdir -p` the host cache dirs,
mount them into `/cache/*` and `/usr/local/cargo/registry`, mount the agent
state dir (`~/.pi` for pi, `~/.prime` for prime-agent, `~/.dsh` for dsh) to
`/root`, mount the current dir at the same path with `.git` layered over it
read-only (git writes fail inside the container; commit on the host), attach
a per-project named volume for `/target`, and pass through API keys that are
set on the host.

```sh
run-pi                       # start the pi agent in $PWD
run-pi -- --resume <sess>    # flags after -- go to the agent binary
run-pi --shell               # drop into bash in the container (resume/manage sessions)
run-pi --exec ls /work       # run an arbitrary command instead of the agent

run-pa                       # start prime-agent in $PWD
run-pa agents                # browse sessions (=> prime-agent agents)
run-pa status                # inspect background services
run-pa attach <agent>        # reattach to a running session
run-pa --shell               # drop into bash in the container

run-pi --engine docker       # docker instead of podman (default: auto-detect)
run-pi --no-selinux          # drop the :z suffix on bind mounts
run-pi --env FOO=bar         # extra env var; KEY alone passes the host value
run-pi --dry-run             # print the podman/docker command without running
run-pi --volume ~/ref        # extra host path at the same path, ro (`:rw` to write)
run-pi --ssh-agent "$SSH_AUTH_SOCK"  # host ssh-agent + known_hosts (ro)
run-pi --forward-port 7332   # container 127.0.0.1:7332 -> host 127.0.0.1:7332 (podman)
```

`--volume` and `--ssh-agent` work in every launcher except run-check; see
"Extra host mounts" below. `--forward-port` works in the same launchers; see
"Host loopback ports" under "Web search (SearXNG)".

> Script options must come before `--` or `--exec`; everything after is
> container-side.

### DeepSeek Harness: bins/run-dsh

`run-dsh` starts the dsh web profile (server + web UI) on the current
project folder and attaches to its logs; `run-dsh --acp` instead serves ACP
over stdio (see the ACP mode subsection below):

```sh
cd /path/to/project
run-dsh                        # foreground: logs stream; Ctrl-D or Ctrl-C stops it
run-dsh -- --verbose           # flags after -- go to `dsh web` (container side)
run-dsh --shell                # bash in the container instead of the server
run-dsh --dry-run              # print the podman command
```

After the server prints its own `dsh web: …` line, `run-dsh` adds three
lines for the host side: the complete clickable URL with the token, the
published host port, and the token. The last two are raw values intended for
monitoring scripts; the logs continue streaming normally.

```text
http://127.0.0.1:30781/?token=…
30781
…
```

Port: the container serves on 3080; `run-dsh` publishes it on
`127.0.0.1:<port>` with a free port picked from the rare range
**30780–30789**, so up to 10 sessions can run in parallel (different
project folders; each project's data is isolated under its own `.dsh`).
It also passes `--trusted-host`, so the server admits the mapped
`127.0.0.1:<port>` authority. The server's own `dsh web:` line uses the
container-side port **3080**; the three-line block above is the host-ready
form.

Connect Emacs ([dsh-emacs](https://github.com/vritser/dsh-emacs)) to the
printed URL:

```emacs-lisp
(add-to-list 'load-path (expand-file-name "~/dsh-emacs"))
(require 'dsh-emacs)
(setq dsh-emacs-server-auto-start nil)  ; never spawn a host dsh behind the container
;; M-x dsh-emacs-edit-config, then paste the URL run-dsh printed, e.g.
;;   http://127.0.0.1:30781/?token=...      (token changes every run)
```

The same URL opens the Web UI in a host browser for the initial
provider/model setup (Settings → Models); the key persists in `~/.dsh`
across runs. Ctrl-D (stdin EOF) and Ctrl-C (SIGINT) both stop the harness
gracefully and remove the container.

#### ACP mode: `run-dsh --acp`

`run-dsh --acp` starts the same `dev-dsh` container — same project mount at
the same absolute path, same `~/.dsh`/`~/.agents`/cache mounts, working
directory, environment, and `<project>/.dsh` isolation — but runs
`dsh-acp-entry` → `dsh --profile acp` as a foreground
[Agent Client Protocol](https://agentclientprotocol.com) stdio server:

```sh
cd /path/to/project
run-dsh --acp                  # ACP on stdin/stdout: no port, URL, or token
run-dsh --acp --dry-run        # print the podman/docker command
run-dsh --acp --env DSH_PERMISSION_MODE=workspace-write   # per-run policy
```

The launcher `exec`s podman/docker, so the ACP client owns stdin/stdout, the
client's signals reach the container engine, and the exit status is the
container's. ACP mode forces `-i` and never allocates a pseudo-TTY (`-t`),
even when started from a terminal: terminal echo and CR/LF translation corrupt
ACP framing. It publishes no port, adds no `--trusted-host`, prints no web
banner, and runs no log streaming or URL/port parsing. It accepts the same
`--engine`, `--image`, `--env`, `--no-selinux`, and `--dry-run` options as web
mode, is mutually exclusive with `--shell` and `--exec`, and forwards trailing
arguments after `--` to `dsh --profile acp`.

**stdout is a protocol socket.** Every stdout byte is ACP JSON-RPC (ndjson);
diagnostics, warnings, and first-run profile initialization go to stderr. If
stdin is a terminal, `run-dsh` warns on stderr and continues (dry runs do not
warn) because a human cannot usefully type JSON-RPC there. Do not merge any
other output into stdout.

**agent-shell integration.**
[agent-shell](https://github.com/xenodium/agent-shell) starts the command from
the client buffer's `default-directory`, so start it from the project root:

```emacs-lisp
(setq agent-shell-deepseek-acp-command '("run-dsh" "--acp"))
;; Optional: choose defaults at session start; the ACP profile does not
;; inherit the web profile's provider/model settings.
;; (setq agent-shell-deepseek-default-config-options
;;       '(("model" . "deepseek-v4-flash")
;;         ("reasoning_effort" . "high")))
```

Then `M-x agent-shell-deepseek-start-agent` from a buffer in the project. No
port/token parsing and no environment injection from `acp-make-client` are
needed: `run-dsh` owns the container environment and passes provider API keys
through from Emacs's environment (or `~/.dsh/.credentials.yaml`). Closing the
agent-shell buffer closes stdin; the ACP server exits and `--rm` removes the
container.

**Slash commands.** The image-local `acp-commands` overlay advertises the
user-invocable DSH skills and the host slash commands (`/compact`, `/goal`,
`/plan`, `/permission`, `/feedback`) through ACP, so agent-shell's
“Available /commands” menu is populated. Skills work exactly as typed text:
DSH injects the skill body before the model call. Host commands are executed
by the host registry and never reach the model. `/session` is not advertised:
ACP session switching is client-owned, so use `M-x agent-shell-resume-session`
or the session picker when starting a shell.

**Profiles and models.** The `acp` profile lives in `~/.dsh/profiles/acp`,
separate from `~/.dsh/profiles/web`. Its shipped default is
`provider: deepseek-official`, `model: deepseek-v4-flash`; model and reasoning
effort are chosen by the client at session start. Web UI model/provider
settings and edits to `~/.dsh/profiles/web/cordis.patch.yml` do **not**
automatically carry over. To align them, copy the relevant model/provider rows
(for example `llm-*` and `agent-default-model`) into
`~/.dsh/profiles/acp/cordis.patch.yml`, or set defaults through
`agent-shell-deepseek-default-config-options`. The command overlay disables
the stock `acp` row and re-inserts the bridge as `id: acp-commands`; its
initial `provider`/`model` are image-owned. Override those two defaults with
`run-dsh --acp --env DSH_ACP_PROVIDER=... --env DSH_ACP_MODEL=...`, or choose
a route per session through the client's config options.

**Isolation and lifecycle.** `dsh-acp-entry` loads the same overlays as the
web entry in the same order: `project-workspace.patch.yml` (required when
`DSH_PROJECT_HOME` is set), then `searxng-search`, `dev-container`,
`permission`, and `acp-commands`. Sessions, storages, and attachments therefore
stay in `<project>/.dsh`, and `session/list` does not show another project's
sessions.
The dev-container prompt policy, git-write guard, and
`DSH_PERMISSION_MODE` default (`danger-full-access` unless overridden) match
web mode. SearXNG forwarding is identical under podman (`pasta:-T,7331` plus
`SEARXNG_URL`); ACP adds no published port or `--host-lo-to-ns-lo`. Each
invocation is one ephemeral container; the first run initializes
`~/.dsh/profiles/acp` with its output kept off stdout. ACP sessions take their
cwd from the client rather than from the Web UI Workspace registry, so the
`project-workspace` insert can stay pending in this composition (dsh reports
it on stderr); the overlay's persistence/storage/attachment redirects still
apply to `<project>/.dsh`.

Closing the client closes stdin, which is the normal shutdown path. SIGTERM
(what `acp.el` sends first to the process group) reaches podman/docker and
stops the `--rm` container. An uncatchable SIGKILL can leave the container
running after its engine client dies; remove it with
`podman ps` / `podman rm -f` (or the docker equivalents).

Only one dsh mode per project at a time is supported: web and ACP write the
same `<project>/.dsh` store. Do not run both against one project concurrently.
The dry-run command shape is covered by `make test-run-dsh`.

#### Container policy: runtime context and git guard

Both entrypoints load `dsh/dev-container.patch.yml` unconditionally. Its
plugin (`dsh/dev-container.mjs`) adds a runtime-context snapshot to every
session, alongside DSH's own sandbox/approval facts:

- the access policy: the container is a disposable isolation boundary, so the
  agent acts freely and never asks for permission (DSH's file sandbox is off
  and approvals never fire; see the next subsection);
- the project is a host bind mount; the OS is disposable (apt/pip/npm
  installs, `/etc`, `/usr`, `/tmp`, services vanish when the container stops);
- the container runs as root, `sudo` is not installed, so use `apt-get`/`apt`
  directly; there is no systemd;
- `CARGO_TARGET_DIR=/target` is a per-project named volume; the project's
  `./target` is not the build output and may contain host binaries — a
  `GLIBC_… not found` error there is an ABI mismatch, not a bug to debug;
- `.git` is mounted read-only; commits are the operator's job on the host,
  signed with their key. The agent reports a `git diff` plus commit message.

The plugin also installs a `tools.guard` that denies git write commands
(`commit`, `push`, `stash`, `checkout`, …) with that policy message instead
of a raw read-only-filesystem error. The read-only mount enforces local git
state; the guard adds a clear denial and also covers remote writes such as
`push`, which a read-only local `.git` does not necessarily prevent. The
guard is best-effort UX (aliases, heredocs and subprocesses can evade shell
parsing). A failed command that ran a project-relative `target/debug`
or `target/release` binary gets a short `tools/post-execute` hint pointing
at `/target`.

`bins/run-dsh` exports `DSH_DEV_CONTAINER=1` as a launch marker,
`DSH_PERMISSION_MODE=danger-full-access` (the permission policy described
below) and, when the project has a `.git`, `DSH_GIT_READ_ONLY=1`; the plugin
renders the project path, target path and git mode from the environment.
Because this is an image-local deployment policy (not project configuration),
it applies to every project and is not written into the shared `~/.dsh` or the
project's `AGENTS.md`. `dsh` does not read `APPEND_SYSTEM.md`; this plugin is
the dsh equivalent. Put project-specific build/test rules in the project's
`AGENTS.md` instead.

Disable the guard for one run (debugging) with
`run-dsh --env DSH_CONTAINER_GIT_GUARD=0`; the read-only `.git` mount and the
context are unaffected. Rebuild the image after editing the plugin
(`make dsh`) and run its tests with:

```sh
make test-dsh
```

#### Permissions: sandbox, approvals, and the freedom mandate

`run-dsh` starts every session with DSH's permissions wide open. The launcher
exports `DSH_PERMISSION_MODE=danger-full-access`, which the shipped base
profile maps to:

- **file policy `danger-full-access`** — `@deepseek-ai/dsh-bash-sandbox` runs
  commands unwrapped (no bwrap/Landlock) and `@deepseek-ai/dsh-fs-sandbox`
  delegates file mutations unfenced;
- **approval policy `never`** — no approval prompt can appear and the
  fail-closed approval path is out of the picture (there is nothing to
  escalate when the sandbox is already off).

DSH has **no** `IS_SANDBOX` / `--dangerously-skip-permissions` /
`allow-dangerous-actions` switch. Permissions are a **permission preset**: a
sandbox mode plus an approval policy, and every surface writes the same
session events. The knobs, weakest to strongest:

| Where | Knob | Scope |
|-------|------|-------|
| environment | `DSH_PERMISSION_MODE` (`read-only`, `workspace-write`, `danger-full-access`; base default `workspace-write`) | deployment default: `sandbox-policy.mode`, and `approval.policy=never` iff `danger-full-access` |
| `$DSH_HOME/profiles/<name>/cordis.patch.yml` | `sandbox-policy.mode`, `approval.policy`, `permission.presets`, `permission.defaultPreset` | profile/deployment |
| any `dsh --patch` overlay (applied after the profile) | the same rows; `dsh/permission.patch.yml` does this for the container | image-local override |
| Web UI permission selector or `/permission <preset>` | session events `permission/preset`, `sandbox/mode`, `approval/policy` | one live session; survives reload by replay |

`permission.defaultPreset` is what pins a fresh session, and the image-local
`dsh/permission.patch.yml` overlay (loaded after the profile) sets it from
`DSH_PERMISSION_MODE` with a `danger-full-access` fallback. The launcher knob
is therefore authoritative for new sessions, replacing whatever
`defaultPreset` the shared `~/.dsh` profile carries. Per-session switches are
stronger still: the Web UI selector and `/permission <preset>` append
`sandbox/mode`/`approval/policy` events that win over the initial pin.
Because the overlay replaces the whole `permission` row, presets added to
the shared profile do not reach the container; the three standard presets
remain available to `/permission`.

Override one run without editing anything:

```sh
run-dsh --env DSH_PERMISSION_MODE=workspace-write   # or read-only
```

and switch a single session back from the Web UI (or `/permission
danger-full-access`). The dev-container context now states the policy
explicitly: inside the container the agent is meant to act, not ask;
`ask_user_question` is for user-owned decisions, not for permission to run a
command or edit a file.

Only what the container physically cannot do still constrains it:

- **git writes** — `.git` is a read-only bind mount (see above), so commits and
  other ref/index writes fail; the guard turns that into a clear message;
- **read-before-write** — DSH's `fs-observation-policy` row requires a `read`
  of a file before `edit` or an overwriting `write`. It is a clobber guard, not
  a security boundary; remove the row in a patch to allow blind writes;
- **command deadline** — `bash` uses the `bash-sandbox` row's 60 s default
  (capped at 600 s); on expiry the command is promoted to a background job
  rather than killed. Pass `timeoutMs` or `run_in_background` for long builds.

Other environment variables that matter for capability, not permission:
`DSH_WEB_SEARCH_PROVIDER` / `DSH_WEB_FETCH_PROVIDER` (which web backend to
use), `DSH_TOOLS_MODE` (`native` or `ptc`), `DSH_TELEMETRY_DISABLED`, and, for
the SDK profile only, `DSH_CONTEXT_WINDOW` and `DSH_SYSTEM_PROMPT`.

#### Project-local state

`run-dsh` keeps project data inside the project folder, so different
projects cannot see each other's sessions or Workspace registry:

```text
<project>/.dsh/
  sessions/      # session logs (session.v4.jsonl.zstd)
  storages/      # Workspace registry, projection caches
  attachments/   # image/attachment objects
  skills/        # optional project-local skills (DSH already scans this)
```

Add `.dsh/` to the project's `.gitignore` (this repository already does).
DSH's project-data roots are redirected there by
`dsh/project-workspace.patch.yml`; `bins/run-dsh` exports the paths as
`DSH_PROJECT_DIR` / `DSH_PROJECT_HOME` / `DSH_PROJECT_SESSIONS` /
`DSH_PROJECT_STORAGES`, and both entrypoints load the overlay. The
`project-workspace` plugin registers `$PWD` as the one session Workspace at
boot, so the first blank session starts in the project instead of DSH's
first-use `default-workspace`.

`~/.dsh` remains the shared **config** home: profiles, installed plugins,
model/provider settings, `.credentials.yaml`, global `AGENTS.md`/skills,
and startup-failure diagnostics. It no longer receives project sessions,
Workspace registries, or attachments from `run-dsh`. The old
`~/.dsh/sessions` / `storages` / `attachments` trees are left untouched for
non-`run-dsh` use; they are not consulted by a `run-dsh` container.

To start a project with existing history, move that project's old session
directory into the new root before the first run:

```sh
mkdir -p .dsh/sessions
mv ~/.dsh/sessions/--var-home-sem-...-- .dsh/sessions/
```

The next boot bootstraps the project Workspace from those session headers.
Image attachments referenced by migrated sessions must be copied from
`~/.dsh/attachments` separately (new sessions store attachments in
`<project>/.dsh/attachments`).

Rebuild the image after changing the overlay or plugin:

```sh
make dsh
```

### Claude Code: bins/run-claude

`run-claude` runs the `dev-claude` image: Claude Code (`@anthropic-ai/claude-code`)
plus the ACP adapter [`@agentclientprotocol/claude-agent-acp`](https://github.com/agentclientprotocol/claude-agent-acp),
both pinned in `claude/Dockerfile` and bumped together (the adapter's Claude
Agent SDK targets one Claude Code release; `CLAUDE_CODE_EXECUTABLE` points
the adapter at the image's own `claude`, so the TUI and ACP run one binary).
It uses the same project mount, caches, read-only `.git`, `/target` volume and
SearXNG forwarding as the other launchers.

```sh
cd /path/to/project
run-claude                     # the claude TUI
run-claude -- --continue       # flags after -- go to `claude`
run-claude --acp               # ACP over stdio for agent-shell/acp.el
run-claude --shell             # bash in the container
run-claude --exec claude doctor
run-claude --acp --dry-run     # print the podman/docker command
```

`--acp` follows the `run-dsh --acp` contract: the launcher `exec`s
podman/docker, forces `-i` and never `-t`, publishes no port, keeps stdout
protocol-only (the adapter sends its own logs to stderr), exits on stdin EOF,
is mutually exclusive with `--shell`/`--exec`, and forwards arguments after
`--` to `claude-agent-acp`.

**agent-shell integration.** Start it from a buffer in the project root:

```emacs-lisp
(setq agent-shell-anthropic-claude-acp-command '("run-claude" "--acp"))
;; Optional: (setq agent-shell-anthropic-default-session-mode-id "bypassPermissions")
```

Then `M-x agent-shell-anthropic-start-claude-code`. The adapter advertises
Claude Code's slash commands and the global skills, and its session
list/resume works on the per-project transcripts.

**Authentication.** Claude Code uses the subscription login in the host's
`~/.claude-personal/.credentials.json`; log in once inside the container
(`run-claude --shell`, then `claude /login`). The host's own `~/.claude` and
`~/.claude.json` are never mounted: they belong to Claude Desktop and the host
`claude` CLI, which can be signed in to another account (e.g. a work account
with its own settings, skills and Slack/Jira connectors) without touching the
containers. Moving an existing setup over is a one-time
`cp -a ~/.claude ~/.claude-personal` on the host.
`ANTHROPIC_API_KEY` is deliberately **not** passed through, so a key set on
the host for other tools never switches billing to the API; opt in for one
run with `run-claude --env ANTHROPIC_API_KEY`.

#### Project-local state

The split mirrors `run-dsh`. The host's `~/.claude-personal` is mounted at
`/root/.claude` (`CLAUDE_CONFIG_DIR`) as the shared home: credentials,
`settings.json`, global `CLAUDE.md`, skills, agents, commands and plugins.
The per-session entries are over-mounted on top of it from the project:

```text
<project>/.claude-container/
  projects/        # transcripts (session/list, --resume, --continue)
  sessions/ session-env/ file-history/ shell-snapshots/
  plans/ todos/ tasks/ paste-cache/ debug/
  history.jsonl    # prompt history
```

Add `.claude-container/` to the project's `.gitignore` (this repository
already does). The shared home stays a directory mount because Claude Code
rewrites credentials by rename, which a single-file bind mount cannot
survive. Because `CLAUDE_CONFIG_DIR` is set, the container keeps its global
state file in `~/.claude-personal/.claude.json`, separate from the host
CLI's `~/.claude.json`. The list of over-mounted entries is `PROJECT_STATE_DIRS` in
`bins/run-claude`; if a future Claude Code release adds a new per-session
directory, it lands in the shared home until it is added there.
`claude-acp-entry` refuses to start when the launcher expects the
over-mounts (`CLAUDE_PROJECT_HOME` is set) but `~/.claude/projects` is not a
mount, so sessions of different projects never mix.

#### Container policy and permissions

Claude Code loads managed policy from `/etc/claude-code` for every session,
on top of the user and project settings, so the policy lives in the image
and is never written into the shared `~/.claude-personal`:

- `/etc/claude-code/CLAUDE.md` is `APPEND_SYSTEM.md` (root, disposable OS,
  `CARGO_TARGET_DIR=/target`, read-only `.git`, commits on the host);
- `/etc/claude-code/managed-settings.json` is rendered at container start by
  `claude-dev-entry` from `claude/managed-settings.template.json`: the
  initial permission mode plus `Bash(git <write>:*)` deny rules, which apply
  even in bypass mode. Like the dsh guard they are best-effort (the
  read-only `.git` mount is the enforcement).

`run-claude` exports `CLAUDE_PERMISSION_MODE=bypassPermissions` (the image
sets `IS_SANDBOX=1`, which Claude Code requires before it allows bypass as
root), so sessions start without permission prompts and the container is the
isolation boundary. Override one run with
`run-claude --env CLAUDE_PERMISSION_MODE=default` (also `acceptEdits`,
`plan`, `auto`, `dontAsk`); the mode can still be switched inside a session.
The launcher also exports `CLAUDE_DEV_CONTAINER=1` and, for git projects,
`CLAUDE_GIT_READ_ONLY=1`.

Rebuild the image after changing anything under `claude/` or
`APPEND_SYSTEM.md`, and run the launcher tests:

```sh
make claude
make test-bins
```

### Codex: bins/run-codex

`run-codex` runs the `dev-codex` image: Codex (`@openai/codex`) plus the ACP
adapter [`@agentclientprotocol/codex-acp`](https://github.com/agentclientprotocol/codex-acp),
both pinned in `codex/Dockerfile` and bumped together (the adapter depends on
one `@openai/codex` minor release; `CODEX_PATH` points the adapter at the
image's own `codex`, so the TUI and ACP run one binary). It is `run-claude`'s
twin: same project mount, caches, read-only `.git`, `/target` volume, SearXNG
forwarding and multi-agent options.

```sh
cd /path/to/project
run-codex                      # the codex TUI
run-codex -- resume --last     # args after -- go to `codex`
run-codex --acp                # ACP over stdio for agent-shell/acp.el
run-codex --shell              # bash in the container
run-codex --exec codex login --device-auth
run-codex --acp --dry-run      # print the podman/docker command
```

`--acp` follows the same contract as `run-claude --acp` (exec, `-i` and never
`-t`, protocol-only stdout, exits on stdin EOF, no `--shell`/`--exec`, args
after `--` go to `codex-acp`).

**agent-shell integration.** Start it from a buffer in the project root:

```emacs-lisp
(setq agent-shell-openai-codex-acp-command '("run-codex" "--acp"))
;; Optional: (setq agent-shell-openai-default-session-mode-id "agent-full-access")
```

Then `M-x agent-shell-openai-start-codex`. Session list/resume works on the
per-project rollouts; the mode selector offers `read-only`,
`workspace-write`, `agent` and `agent-full-access`. agent-shell's
`DEFAULT_AUTH_REQUEST` / empty `OPENAI_API_KEY` are set on the launcher's
host process and do not reach the container, so log in (below) before the
first ACP session.

**Authentication.** Codex uses the ChatGPT login in the host's
`~/.codex/auth.json`. Log in once inside the container
(`run-codex --exec codex login --device-auth`; device-code login must be
enabled in your ChatGPT security settings) or on the host with file storage
(`codex login -c cli_auth_credentials_store='"file"'`); the container has no
OS keyring, so the image forces file storage. ACP clients that support URL
elicitation are also offered a device-code ChatGPT login; the browser login
is hidden (`NO_BROWSER=1`) because its localhost callback cannot reach the
container. `OPENAI_API_KEY` is deliberately **not** passed through; opt in
for one run with `run-codex --env OPENAI_API_KEY` (then pick the API-key
method in the client).

#### Project-local state

The host's `~/.codex` is mounted at `/root/.codex` (`CODEX_HOME`) as the
shared home: `auth.json`, `config.toml`, global `AGENTS.md`, skills, rules
and plugins. The per-session entries are over-mounted on top of it from the
project:

```text
<project>/.codex-container/
  sessions/            # rollouts (session/list, resume)
  sqlite/              # CODEX_SQLITE_HOME: thread index, logs, memories, goals, queue DBs
  archived_sessions/ memories/ shell_snapshots/ thread-writer-locks/ log/
  history.jsonl        # prompt history
```

`CODEX_SQLITE_HOME=/root/.codex/sqlite` is set in the image, so Codex's
SQLite state (including the thread index behind `session/list`) never
lands in the shared home. Add `.codex-container/` to the project's
`.gitignore` (this repository already does). The list is
`PROJECT_STATE_DIRS` in `bins/run-codex`; a new per-session entry in a
future Codex release lands in the shared home until it is added there.
`codex-acp-entry` refuses to start when the launcher expects the
over-mounts (`CODEX_PROJECT_HOME` is set) but `~/.codex/sessions` or the
SQLite home is not a mount, so sessions of different projects never mix.

#### Container policy and permissions

- `/etc/codex/managed_config.toml` is rendered at container start by
  `codex-dev-entry`. Codex layers it **over** `~/.codex/config.toml`, so
  the policy never touches the shared home. It sets
  `developer_instructions` to `APPEND_SYSTEM.md` (plus the multi-agent
  "This run" section), trusts the working directory (project `.codex/`
  layers load, no onboarding prompt), disables the update check (the image
  is the pin) and forces file-based auth. Because it wins over the user
  config, a `developer_instructions` key in `~/.codex/config.toml` is
  ignored in the container: put personal instructions in
  `~/.codex/AGENTS.md`, which still loads. Instructions an ACP client sends
  as a system prompt are appended to it.
- `/usr/local/bin/codex` is a wrapper ahead of the real binary. It turns
  `CODEX_PERMISSION_MODE` into `-c sandbox_mode=… -c approval_policy=… -c
  approvals_reviewer=…` for every invocation (TUI, `--shell`, and the
  `app-server` the adapter spawns); the entry also exports it as the
  adapter's `INITIAL_AGENT_MODE`. Sandbox and approval keys are kept out of
  `managed_config.toml` on purpose: Codex turns them into requirements that
  would lock the mode, while CLI overrides still let `/permissions` or the
  ACP mode selector switch it inside a session.

`run-codex` exports `CODEX_PERMISSION_MODE=agent-full-access`
(`danger-full-access`, approvals `never`), the counterpart of Claude's
`bypassPermissions`: the container is the isolation boundary. Codex's own
Linux sandbox (bubblewrap) cannot create its namespaces inside the
container, so in `read-only`, `workspace-write` and `agent` (auto-review)
every sandboxed command fails; use them only for sessions that should not
run commands at all. Override one run with
`run-codex --env CODEX_PERMISSION_MODE=read-only`; an unknown value falls
back to `read-only` with a warning. There is no Codex equivalent of Claude's
git-write deny rules in a system location; the read-only `.git` mount is the
enforcement. The launcher also exports `CODEX_DEV_CONTAINER=1` and, for git
projects, `CODEX_GIT_READ_ONLY=1`.

Rebuild the image after changing anything under `codex/` or
`APPEND_SYSTEM.md`, and run the launcher tests:

```sh
make codex
make test-bins
```

### Deterministic checks: bins/run-check

`run-check` runs one check command (tests, lint, `openspec validate`, …) in
the `dev-shared` image, with no agent. A check runs code an agent just
wrote, so it sees **no** harness state and **no** credentials: no
`~/.claude-personal`, `~/.codex`, `~/.dsh` or `~/.agents`, no provider API keys, no SearXNG. It
gets the project, the read-only `.git`, the build caches and a `/target`
volume.

```sh
run-check -- make test                       # throwaway overlay of the project
run-check --mount ro --offline -- make lint  # read-only, no network
run-check --role impl --target-from claude -- cargo test   # reuse the agent's build
run-check --outbox .loop/chg-17 --timeout 600 -- ./ci.sh
```

- The project is mounted as a podman overlay (`:O`) by default: the check
  can build and write files, but nothing reaches the host. Pass
  `--mount ro` or `--mount rw` to change that, and always with docker
  (no overlay mounts there). `AGENT_MOUNT_MODE` is always exported.
- `/target` is `check-target<escaped pwd>` (or `check-target.<role>…` with
  `--role`). `--target-from claude|codex|dsh` mounts that harness's volume for the
  project instead, with the same `--role`/`--shared-target` rules, so a
  Rust check doesn't rebuild from scratch.
- `--offline` runs with `--network none`.
- `--outbox`, `--label`, `--name`, `--timeout` and `--role` work as for the
  agent launchers, but there is no role lock: parallel checks are fine.
- The command goes after `--` (or `--exec CMD…`); `--shell` opens bash.
  stdout/stderr pass through, and the exit status is the container's
  (255 when `--timeout` expires), so an orchestrator can use it as the
  verdict. `--env KEY` still opts one variable in on purpose.

### Golden launcher tests

`make test-bins` also runs `tests/test_golden_compat.py`, which compares
each launcher's `--dry-run` command (`run-claude`, `run-codex`, `run-dsh`, `run-pi`,
`run-pa`, across their modes and common flags) byte for byte with
`tests/golden/<launcher>-<case>.txt`. Temp paths and the picked `run-dsh`
web port are normalised, and stub `podman`/`docker` executables are put on
`PATH`, so the tests need no container engine. Golden files change only
deliberately, in a commit that explains why. Re-capture them with:

```sh
UPDATE_GOLDEN=1 python3 -m unittest tests.test_golden_compat
```

## Roles and capability profiles (multi-agent)

Multi-agent loops (implementer + reviewer, designer + critic, …) are driven
by an external orchestrator that starts one container per agent. The
launchers only provide **capabilities and runtime facts**: separate state
per role, how the project is mounted, one writable outbox, honest prompt
text, labels and time bounds, and credential-free checks (`run-check`).
They know nothing about what a "reviewer" is: role names are opaque
strings used for paths, volumes and labels. Personas, prompts and verdicts
live in the orchestrator.

**Without any of the options below, every launcher behaves exactly as
before**: same command, mounts, env, prompt text and on-disk layout
(enforced by `tests/test_golden_compat.py`).

### Options

`run-claude`, `run-codex`, `run-dsh` and `run-check`:

| Option | Values | Default | Effect |
|---|---|---|---|
| `--role NAME` | `^[a-z][a-z0-9-]{0,31}$` | none (legacy layout) | per-role session state + per-role `/target` volume + `AGENT_ROLE` + `sem.*` labels |
| `--shared-target` | flag | off | with `--role`: keep the project's legacy `/target` volume |
| `--allow-duplicate-role` | flag | off | with `--role`: skip the one-container-per-role lock (not in `run-check`) |
| `--mount MODE` | `rw` \| `ro` \| `overlay` | `rw` (`overlay` for `run-check`) | how the project dir is mounted |
| `--outbox PATH` | dir inside the project | none | rw bind of that dir at the same path on top of the project mount; `AGENT_OUTBOX` |
| `--label KEY=VALUE` | repeatable; key `^[a-z0-9][a-z0-9._-]*$` | none | `podman run --label` |
| `--name NAME` | string | none | `podman run --name` |
| `--timeout SECONDS` | positive integer | none | `podman run --timeout` (podman only) |

`run-check` only: `--offline` (`--network none`) and `--target-from
claude|codex|dsh` (see [Deterministic checks](#deterministic-checks-binsrun-check)).

Env vars inside the container, set only when the matching option is given
(`run-check` always sets `AGENT_MOUNT_MODE`):

| Var | Set by | Meaning |
|---|---|---|
| `AGENT_ROLE` | `--role` | the role name (informational) |
| `AGENT_MOUNT_MODE` | `--mount` (even `--mount rw`) | `rw` / `ro` / `overlay` |
| `AGENT_OUTBOX` | `--outbox` | absolute outbox path (same on host and in container) |

Examples:

```sh
# implementer: today's behaviour plus its own state and target
run-claude --acp --role impl --label sem.instance=chg-17

# reviewer: throwaway project view, one writable outbox, 30-minute cap
run-dsh --acp --role review --mount overlay \
        --outbox .loop/chg-17 --label sem.instance=chg-17 --timeout 1800

# second opinion from another model family, read-only
run-codex --acp --role critic --mount ro \
          --outbox .loop/chg-17 --label sem.instance=chg-17

# check: no agent, no credentials, exit status is the verdict
run-check --outbox .loop/chg-17 --role impl --target-from claude -- make test

# find the reviewer while it runs
podman ps --filter label=sem.role=review --filter label=sem.instance=chg-17
```

A **role is a stable slot** (`impl`, `review`, `critic`), not a per-run
instance: each role gets a permanent state dir and `/target` volume, so a
role per run (`review-chg17`) would pile them up. Put instance IDs in
`--label`.

### State, volumes and the role lock

With `--role NAME` the per-session state moves into a role dir; without it,
nothing moves and existing sessions stay resumable:

```text
<project>/.claude-container/            # legacy run-claude state (no --role)
<project>/.claude-container/roles/NAME/ # run-claude --role NAME: projects/, sessions/, …, history.jsonl
<project>/.codex-container/             # legacy run-codex state (no --role)
<project>/.codex-container/roles/NAME/  # run-codex --role NAME: sessions/, sqlite/, …, history.jsonl
<project>/.dsh/                         # legacy run-dsh state (no --role)
<project>/.dsh/roles/NAME/              # run-dsh --role NAME: sessions/, storages/, …
```

`CLAUDE_PROJECT_HOME` / `CODEX_PROJECT_HOME` / `DSH_PROJECT_HOME` (and
DSH's sessions/storages vars) point at the role dir; the DSH workspace stays the project.

`/target` volumes: `<prefix><escaped pwd>` without a role (unchanged),
`<prefix>.<role><escaped pwd>` with one, e.g.
`claude-target.review_home_me_proj`. Prefixes: `claude-target`,
`codex-target`, `dsh-target`, `check-target`. Role names contain neither `.` nor `_`, so no
project/role pair can produce another pair's name. `--shared-target` keeps
the legacy volume when two roles should share build output on purpose.

**One container per role and project.** `run-claude`, `run-codex` and `run-dsh` take an
exclusive `flock` on `<role dir>/.lock` and hold it for the life of the
container (the lock fd survives the `exec` into podman). A second launch of
the same role on the same project exits **2** with `role NAME is already
running for this project`; other roles and the legacy layout are not
affected. The kernel drops the lock when the container client exits, also
after `--timeout`, `podman stop` or a crash, so there is nothing to clean
up. `--allow-duplicate-role` skips it. `run-check` takes no lock.

### Mount modes

| Mode | Project mount | Agent edits under the project | What persists in the project |
|---|---|---|---|
| `rw` (default) | `{pwd}:{pwd}:z` | real host files | everything |
| `ro` | `{pwd}:{pwd}:ro,z` | fail with `Read-only file system` | the outbox, DSH state |
| `overlay` | `{pwd}:{pwd}:O` (podman only) | work, then are discarded at container exit | the outbox, DSH state |

- The read-only `.git` remount applies in every mode.
- `overlay` with docker (explicit or picked by `--engine auto`) is an error;
  there is no silent fallback to `rw`.
- DSH keeps its project data inside the project, so under `ro`/`overlay`
  `run-dsh` bind-mounts `<project>/.dsh` (or the role dir) rw on top, and
  sessions persist. Claude's and Codex's state mounts target
  `/root/.claude` / `/root/.codex`, outside the project, and persist in
  every mode.
- An overlay is **not a snapshot**: host changes to files the container
  hasn't touched show up inside. Start an `overlay` container only after
  `rw` writers on the same project have finished, and keep it to one step.
  The orchestrator has to enforce this; the launcher can't.
- `-v` order: project, shared harness state / `~/.agents` / caches, Claude
  or Codex state over-mounts, DSH state bind (`ro`/`overlay`), `.git`, outbox,
  `/target`.

### Outbox

`--outbox PATH` (relative to the project, or absolute) is resolved first,
so a symlink that leads outside the project is rejected like any outside
path. It must be strictly inside the project and not inside `.git`,
`.claude-container`, `.codex-container` or `.dsh`; otherwise the launcher exits 2. It is
created on the host before launch (also with `--dry-run`), mounted rw at the
same absolute path in every mode, and its contents are never touched: the
orchestrator owns them. Target projects should gitignore the outbox root
(e.g. `.loop/`) unless the results are meant to be committed.

### What the agent is told

The prompt text changes only when the `AGENT_*` vars are set:

- **Claude:** `claude-dev-entry` rewrites `/etc/claude-code/CLAUDE.md` as
  the image's base copy (`/usr/local/share/claude/CLAUDE.base.md`) plus a
  short "This run" section: the role, a read-only or throwaway-overlay
  project, and the outbox as the place for results. Without the vars the
  file is left as shipped, so an old launcher with a new image behaves as
  before.
- **Codex:** `codex-dev-entry` renders the same base text and the same
  "This run" section (a test keeps them identical to Claude's) into
  `developer_instructions` in `/etc/codex/managed_config.toml`.
- **DSH:** the `dev-container` plugin's environment context replaces the
  "files you edit are real host files and persist" paragraph for `ro` and
  `overlay`, drops the "Destructive edits" paragraph there, adds an outbox
  paragraph and a `Role for this run:` line. The default text is
  snapshot-tested (`tests/golden/dsh-environment-*.txt`).

Rebuild the images (`make claude codex dsh`) after changing any of them.

### Time bounds and exit codes

`--timeout N` makes podman kill the container after N seconds; `podman run`
(and so the launcher) then exits **255**, also in ACP mode with stdin held
open. A command that itself exits 255 looks the same, so an orchestrator
that must be certain also compares the elapsed time. `podman stop` that
escalates to SIGKILL gives 137. Launcher-side errors (invalid options, a
busy role, a rejected outbox, an option the engine can't honour) exit 2
before anything starts.

### Known limits

- **Network:** agents always need model-API egress; per-role isolation would
  need an egress proxy with an allowlist. Only `run-check --offline` gets
  `--network none`.
- **Shared Claude home:** parallel Claude containers share `~/.claude-personal`.
  Concurrent OAuth refreshes may race on `.credentials.json` (the first
  suspect for unexplained logouts), and every role on one project reads and
  rewrites the same `.claude.json` project entry (trust, onboarding,
  last-session bookkeeping). Transcripts are per role and unaffected.
- **Shared Codex home:** likewise parallel Codex containers share
  `~/.codex` (`auth.json` token refreshes, `config.toml`). Rollouts, the
  thread index and memories are per role and unaffected.
- **Docker:** no `overlay` and no `--timeout`; those combinations error out.
- **`run-pi` / `run-pa`:** no roles or mount modes yet.
- **Abbreviations:** the new options make some argparse abbreviations
  ambiguous (`--s`/`--sh`, `--n`, `--a`); full option names all still work.

## Accounts and Guix (sysconfig)

Two opt-in options for working on a Guix-managed host configuration
(`~/sysconfig`) from these containers. Without them every launcher emits
exactly the command it did before (`tests/test_golden_compat.py`); with them
the exact commands are pinned in `tests/golden/sysconfig-*.txt`
(`tests/test_sysconfig.py`).

### `--account NAME` (run-claude, run-codex, run-dsh, run-pi, run-pa)

Mounts the state dir of one account instead of the launcher's default
(`~/.claude-personal`, `~/.codex`, …). Accounts are read from
`~/.config/sem-dev-container/accounts.tsv`, which sysconfig generates from its
secrets registry (`<tool>@<profile> TAB <tool> TAB <state dir> TAB <var>`).
`NAME` is `work` (expands to `<tool>@work`) or the full `claude@work`.

* only that dir is mounted: `run-claude --account work` sees neither
  `~/.claude-personal` nor any codex/dsh state;
* an account of another tool is refused (`run-claude --account codex@work`);
* the container gets `SEM_AGENT_ACCOUNT=<tool>@<profile>`;
* per-project session over-mounts, roles and the /target volume are unchanged.

API keys are not part of the account: they still come from the launcher's
environment (sysconfig wraps `run-*` to supply them per process).

### `--guix volume|host` (all launchers, including run-check)

`--guix volume` — an own store and daemon in the named volumes
`guix-sandbox-{gnu,var-guix,etc-guix,root-config-guix}` (the same volumes as
sysconfig's `bin/guix-sandbox.sh`, so an existing store carries over), with
the `nested` privileges a guix-daemon needs for chroot builds in rootless
podman: `--cap-add=SYS_ADMIN --cap-add=NET_ADMIN`, `seccomp=unconfined`,
`unmask=ALL`, `label=disable`, `/dev/fuse`. These stay inside your user
namespace but drop SELinux separation between the container and your
processes. The daemon is started inside by sysconfig's
`sandbox/bootstrap-guix.sh` (idempotent; first run installs Guix into the
volumes). Env: `SEM_GUIX=volume`.

`--guix host` — the host's `/gnu/store` read-only plus the host daemon socket
`/var/guix/daemon-socket/socket`; the client is the host's `guix` resolved
into the store (`SEM_GUIX_CLIENT=/gnu/store/…/bin/guix`,
`GUIX_DAEMON_SOCKET`, `SEM_GUIX=host`). Runs with `label=disable` (a `:z` on
the host store would relabel it). Not mounted: `/var/guix/profiles`,
`~/.guix-home`, `~/.guix-profile`, `~/.config/guix`.

What an agent **can** do with `--guix host`: build anything (`guix build`,
`guix home build`, `guix time-machine`), which grows the host store; register
temporary GC roots for its own builds; run `guix gc` (the daemon lets any
user collect *dead* store items — never live profiles); talk to the
substitute servers the host daemon trusts.

What it **cannot** do: switch or roll back the human's profiles (`guix home
reconfigure`, `guix package`, `guix pull` need `/var/guix/profiles` and
`~/.guix-home`, which are not mounted), write to `/gnu/store` directly (it is
read-only; only the daemon writes), import archives signed by keys the host
does not authorize, or change the daemon's configuration.

Checks: `run-check --guix volume -- bin/sysconfig-check.sh` (in the sysconfig
repo) builds the home environment, lints the channel, smoke-tests `guix home
container`, runs the `sem-secrets` ERT suite and flags changes to secrets,
activation gexps and new download URLs.

## Extra host mounts

Two opt-in options in run-claude, run-codex, run-dsh, run-pi and run-pa (TUI,
web and `--acp` alike). Without them every launcher emits exactly the command
it did before (`tests/test_golden_compat.py`); with them the behaviour is
pinned by `tests/test_extra_mounts.py`.

### `--volume HOST[:ro|:rw]` (repeatable)

Bind-mounts an existing host file or dir at the **same absolute path** in the
container, read-only unless `:rw` is given:

```sh
run-claude --volume ~/src/other-repo --volume ~/scratch:rw
# -v /home/me/src/other-repo:/home/me/src/other-repo:ro,z
# -v /home/me/scratch:/home/me/scratch:rw,z
# -e DEVC_EXTRA_VOLUMES=/home/me/src/other-repo:ro,/home/me/scratch:rw
```

`HOST` is expanded (`~`), made absolute against the current dir and resolved
(a symlink is judged by its target). `,z` is added unless `--no-selinux`; it
relabels the host path for containers, like every other bind mount here. The
mounts come after the project and state mounts and before the read-only
`.git` remount, so they cannot undo it. `DEVC_EXTRA_VOLUMES` (comma-separated
`PATH:MODE`) tells the agent what it got; it is set only with `--volume`.

Refused, with a message and a non-zero exit, before anything is created:

* `/`, `$HOME`, or any ancestor of `$HOME`;
* anything equal to, inside, or an ancestor of `~/.ssh`, `~/.gnupg`,
  `~/.config/gh`, `~/.aws`, `~/.local/share/keyrings` or
  `~/.config/sem-dev-container` (so `~/.config` and `~/.local/share` are
  refused too);
* a path ending in `.kdbx` (KeePassXC database);
* a path overlapping the project dir (equal, ancestor or inside: it is
  already mounted) or the state dir the launcher mounts (the default one, or
  the `--account` one);
* a path that does not exist, or contains `:` or `,` (they would break the
  `-v` spec);
* the same resolved path twice.

### `--ssh-agent SOCKET`

Gives the agent the host's ssh-agent without any key file: `SOCKET` must be
an existing unix socket (typically `"$SSH_AUTH_SOCK"`). It is mounted at
`/run/devc/ssh-agent.sock` (`:z` unless `--no-selinux`) and
`SSH_AUTH_SOCK=/run/devc/ssh-agent.sock` is set (a later `--env` wins). When
`~/.ssh/known_hosts` exists on the host it is mounted read-only at
`/root/.ssh/known_hosts` so host keys can be verified; the launcher only
checks that it exists and never reads it. Nothing else from `~/.ssh` is
mounted.

The agent can then use every key the ssh-agent holds (sign, not export) for
as long as the container runs. Prefer an agent that holds only the keys the
task needs, or one that confirms each use (`ssh-add -c`).

**SELinux: UNVERIFIED.** Connecting from a `container_t` process to a
host-side socket owned by another domain may be denied by policy even with
`:z` (which relabels the socket file, not the listening process), and `:z`
also relabels the host's `~/.ssh/known_hosts`. This has not been tested on a
Fedora (SELinux enforcing) host. If `ssh-add -l` fails in the container, check
`ausearch -m avc -ts recent` on the host; the launcher deliberately does not
add `--security-opt label=disable`.

## Web search (SearXNG)

The host runs SearXNG 24/7 (quadlet
`~/.config/containers/systemd/searxng.container`, published on host
`127.0.0.1:7331`). The Podman launchers use `--network pasta:-T,7331` to
forward only container `127.0.0.1:7331` to host `127.0.0.1:7331`, and set
`SEARXNG_URL=http://127.0.0.1:7331` in the container. This avoids depending
on the container's dynamic gateway or Podman's `host.containers.internal`
address.

For DSH, `web_search` stays the native model-facing tool: the
`searxng-search` overlay (`dsh/searxng-search.patch.yml`) registers a
SearXNG provider (`dsh/searxng-search.mjs`) and selects it in the `web`
service. The provider queries `$SEARXNG_URL/search?format=json` and returns
normalized titles, URLs and snippets, so no skill, API key or Python kernel
is involved. `web_fetch` remains the anonymous HTTP provider.

Overrides (environment):

- `SEARXNG_URL` — base URL, default `http://127.0.0.1:7331`; an explicit
  `--env SEARXNG_URL=...` still overrides the launcher default.
- `SEARXNG_TIMEOUT_MS` — HTTP timeout, default `30000`.

If `web_search` reports the SearXNG provider unreachable:

- the container must be (re)started by an updated `run-dsh` (the pasta
  flag and `SEARXNG_URL` are part of the launch), or
- the host SearXNG quadlet must be running
  (`systemctl --user status searxng.service`), or
- the instance must allow the JSON API (SearXNG `search.formats` includes
  `json`), or
- under Docker, publish the port and pass
  `--env SEARXNG_URL=http://<host>:7331`.

prime-agent gets the matching `searxng` skill from the host state dir
(`~/.prime/agent/skills/searxng`), not from the image.

Docker has no pasta port-forwarding equivalent: publish the SearXNG port on
a host-reachable address in the quadlet (`PublishPort=`) and run with
`--env SEARXNG_URL=http://<host>:7331`.

### Host loopback ports: `--forward-port PORT` (repeatable)

Other host services can be reached the same way as SearXNG. Every launcher
except run-check accepts `--forward-port PORT` (an integer from 1 to 65535,
repeatable, in every mode including `--acp`, `--shell` and `--exec`): the
container's `127.0.0.1:PORT` is forwarded to the host's `127.0.0.1:PORT`.
7331 is always forwarded first; the extra ports follow in the given order and
duplicates (7331 included) are dropped.

```sh
run-claude --acp --forward-port 7332
# --network pasta:-T,7331,-T,7332
run-dsh --forward-port 7332 --forward-port 9000      # web mode
# --network pasta:--host-lo-to-ns-lo,-T,7331,-T,7332,-T,9000
```

Each port gets its own `-T`: podman splits the `pasta:` option string on
commas into separate pasta arguments, so pasta's own comma-separated port
list (`-T 7331,7332`) cannot be written there, while repeated `-T` options
add up. The forwarding is outbound only: the host service sees a connection
from its own loopback, and nothing on the host can reach the container
through it. A port nobody listens on simply refuses connections.

No environment variable is set; tell the agent the URL (or configure the
client, e.g. an MCP server entry) yourself. With docker `--forward-port` is
an error (exit 2), like `--timeout`: docker has no equivalent, so publish the
service on a host-reachable address instead. Without the option the command
is unchanged.

## Notes

- Base is Ubuntu 26.04 (emacs-nox ships Emacs 30.x). To share a compiled cache (e.g. cargo `target/`)
  with your host, match the base to your host distro/glibc.
- Prime agent's kernel venv is prebuilt at `/opt/prime-agent/kernel-venv`
  (world-writable) during the image build, so it works under any runtime
  UID incl. `--userns=keep-id`. Bump `PRIME_AGENT_VERSION` in
  `prime-agent/Dockerfile` to upgrade.
- Concurrent `run-pa` containers (different project folders) are safe. The
  daemon supervisor registry is moved to the container-private
  `/tmp/prime-agent-supervisor-owners` via
  `PRIME_AGENT_INTERNAL_DAEMON_SUPERVISOR_REGISTRY_DIR` (set in both
  `prime-agent/Dockerfile` and `bins/run-pa`). The default location,
  `~/.prime/supervisor-owners`, is "global per user, one machine" state whose
  records arbitrate local daemons by socket-path string + pid — both
  meaningless across containers, so a shared registry let the second
  container's daemon steal the first one's entry and killed its daemon with
  "supervisor generation ... no longer owns its registry entry". `run-pa`
  also overlays the host-mounted `~/.prime/agent/daemon-workers` with a tmpfs:
  worker descriptors use that same default socket-path string but refer to
  processes and worker sockets in a container-private `/tmp`; keeping them
  would make a later container try to adopt dead workers. Sessions, auth, and
  config still live in the shared host `~/.prime`; only daemon-lifetime
  ownership and worker state are per-container. Container `/tmp` needs no
  mount — it is private per container.
- Bind-mount host caches onto `/cache/*` to share downloads across runs
  (see `shared/Dockerfile` step 7b for the full list).
- dsh containers share the host `~/.dsh` for **config only**: profiles,
  installed plugins, model/provider settings and provider keys. The web and
  acp profiles initialize on first use into that directory — the first
  web-mode `run-dsh` on a machine runs pnpm once (the image installs pnpm 11
  for it; the dsh npm package resolves pnpm from PATH), later runs start
  instantly; the acp profile has no external dependencies to install.
  Project data (sessions, Workspace registry, attachments) lives in
  `<project>/.dsh`; parallel `run-dsh` containers in different project
  folders are isolated. Web and ACP against the *same* project share one
  `.dsh` store and are not a supported shape. dsh rejects wildcard bind
  addresses by design, so web mode's `dsh/dsh-web-entry` binds the container's
  own IP and `run-dsh` publishes the port on `127.0.0.1` only — dsh-emacs and
  the browser are expected on the same machine. ACP mode publishes nothing;
  its client speaks over stdin/stdout.
- **Podman behaviour the multi-agent mount modes rely on** (checked on
  podman 5.8.9, rootless, Fedora, SELinux enforcing, 2026-11-02; see
  [Roles and capability profiles](#roles-and-capability-profiles-multi-agent)):
  - `:O` (overlay) works on a project never labelled for containers
    (`cache_home_t`) as well as on one labelled by an earlier `:z` run, so
    no relabel preflight is needed. podman rejects `:O,z` ("can only
    specify 1 'z', 'Z', or 'O' option").
  - A nested rw bind (`-v <dir>:<dir>:z`) over an `:O` or `:ro,z` project
    mount reaches the host; every other project write is discarded (`:O`)
    or fails with `Read-only file system` (`:ro`).
  - The read-only `.git` remount holds over `:O` and `:ro`: `git status` /
    `git diff` work, writes into `.git` and `git commit` fail.
  - `podman run --timeout N` kills the container after N seconds and exits
    **255**, also with `-i` and stdin held open (ACP mode). `podman stop`
    that has to escalate to SIGKILL exits 137.
  - The overlay's upper layer is removed with `--rm` (`podman system df`
    unchanged after writing 200 MB inside).
  - An `:O` mount is **not a snapshot**: host changes to files the
    container hasn't touched show up inside within about a second (edits,
    new files, deletions), while files the container wrote keep its
    version. No errors were seen, but the kernel documents this as
    undefined. Start overlay containers after `rw` writers on the same
    project have finished.
  - A `flock` taken by the launcher in an inheritable fd and `execvp`'d into
    `podman run` is held until the container exits and released on normal
    exit, `--timeout` and `podman stop`. The fd isn't visible inside the
    container.
