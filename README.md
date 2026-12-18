# Mistral Vibe CLI task delegation for Hermes Agent

Use [Mistral Vibe](https://mistral.ai/products/vibe) as an autonomous coding worker orchestrated by Hermes tools. Vibe is Mistral's provider-hosted AI coding agent with a TUI and a headless CLI.

This plugin exposes it as four first-class Hermes tools, so the agent can delegate work instead of shelling out by hand.

> **Community plugin.** Unofficial, not affiliated with Mistral or Nous Research. Vibe is installed and authenticated separately; the plugin bundles no binaries.

## When to Use

- The user explicitly asks to use Vibe / Mistral Vibe
- You want an external coding agent to implement / refactor / review code
- You need long-running coding sessions with progress checks
- You want parallel task execution in isolated worktrees
- You want a queue of tasks to grind through unattended, resumable after a kill

## Prerequisites

- **Linux.** The CLI and the paths it uses are POSIX.
- Vibe installed and signed in: `uv tool install mistral-vibe && vibe --setup`
- A Mistral key, read in this order:
  1. `MISTRAL_API_KEY` / `MISTRAL_VIBE_API_KEY` in the environment
  2. the Hermes `mistral-vibe` credential pool (`hermes auth add mistral-vibe`)
- For PR review by number: `gh`, authenticated (`gh auth login`)
- A git repository for code tasks (recommended)

## Installation

```bash
hermes plugins install lejeunecedric/hermes-vibe-delegate --enable
```

Tools become available on the next session.

## Binary Resolution (Important)

The plugin resolves `vibe` from `PATH`, then falls back to `~/.local/bin/vibe` and `/usr/local/bin/vibe`. If behaviour differs between your terminal and Hermes, check which binary each one finds:

```bash
which -a vibe
vibe --version
```

The child process always gets `~/.local/bin` on its `PATH`, deduplicated — a session `PATH` that already repeats the directory will not multiply it.

## Isolation

The plugin does **not** reuse your `~/.vibe`. It sets a dedicated `VIBE_HOME` (`<profile>/vibe-mistral/`) with its own `config.toml`, MCP and connectors disabled, telemetry off. A local Vibe configuration — a LiteLLM backend, an on-device model — is therefore neither read nor modified.

The child environment is filtered: every Hermes `*_API_KEY` is stripped, and only the Mistral key is injected.

## One-Shot Tasks

Use `vibe_delegate` for bounded, non-interactive tasks:

```python
vibe_delegate(task="Add retry logic to API calls and update the tests", workdir="/repo")
```

Attach extra context directories, show model thinking, or force a model:

```python
vibe_delegate(task="Review this config for security issues", workdir="/repo",
              add_dirs=["/repo/config"], thinking="high")

vibe_delegate(task="Refactor the auth module", workdir="/repo",
              model="mistral-large-4")
```

Budget a run in dollars or tokens:

```python
vibe_delegate(task="Port the parser to Rust", workdir="/repo",
              max_price=2.0, max_tokens=200_000)
```

## Interactive Sessions

Vibe has no Hermes-side TUI. For iterative work, keep the session on the CLI side and drive it through the tool:

```python
# open a session under a known id
vibe_delegate(task="Set up the test harness", workdir="/repo",
              session_id="11111111-2222-3333-4444-555555555555")

# continue it later — conversation state carries over
vibe_delegate(task="Now add error handling for token expiry", workdir="/repo",
              continue_session=True)

# or resume an explicit id
vibe_delegate(task="Continue", workdir="/repo", resume_session="1111...")
```

For a raw interactive TUI, run `vibe` yourself in a `pty=true` terminal outside the plugin.

### Session Model Caveat

`model` is ignored on `continue_session` / `resume_session`: the Vibe CLI refuses it there (`--model only applies to a new session`). Set the model when the session starts.

## Common Flags

| Parameter | Use |
|---|---|
| `task` | the prompt; one-shot execution |
| `workdir` | scope the run to a directory |
| `model` | force a model (`mistral-large-4` by default) |
| `thinking` | reasoning effort: `off` / `low` / `medium` / `high` / `xhigh` / `max` |
| `continue_session` / `resume_session` | continue the last session, or a specific id |
| `session_id` | name a new session for later resume |
| `add_dirs` | additional readable directories |
| `worktree` | run inside an isolated git worktree |
| `max_price` / `max_tokens` | cost / token ceiling for the run |
| `approval` | `auto-approve` (default), `accept-edits`, `smart-approve`, `ask` |
| `output_format` | `text` (default), `json`, `streaming` |

## Procedure

1. Verify readiness: `vibe --version`, and that a Mistral key resolves.
2. For bounded tasks, call `vibe_delegate` with an explicit `workdir`.
3. For iterative work, open a session with `session_id`, then `continue_session`.
4. For long tasks, raise `time_limit` and `max_turns` rather than retrying blind.
5. **Verify the result on disk yourself.** The CLI's self-report is not evidence.
6. Summarise files changed, tests run, and remaining risks back to the user.

## PR Review Workflow

`vibe_review` accepts a PR number or any git ref:

```python
vibe_review(target="42", workdir="/repo")                 # PR via gh
vibe_review(target="origin/main", workdir="/repo")        # git diff
vibe_review(target="42", focus="security", workdir="/repo")
```

The review reports, in severity order: real bugs and unhandled edge cases, security flaws (injection, secrets, permissions, deserialisation), test coverage gaps, and design/style issues — each cited as `file:line`.

**A PR number always resolves through `gh pr diff`.** It never falls back to a local branch diff: doing so would review the developer's branch instead of the PR, and produce a review that looks plausible and is wrong.

## Parallel Work Pattern

Use separate workdirs or worktrees to avoid collisions:

```python
vibe_delegate(task="Fix issue #101 and commit", workdir="/repo-a")
vibe_delegate(task="Add parser regression tests", workdir="/repo-b")
```

Or hand the isolation to Vibe itself:

```python
vibe_delegate(task="Fix issue #101", workdir="/repo", worktree="issue-101")
```

## Batch (Night Shift)

`vibe_batch` runs a queue of tasks in series and keeps its state:

```python
vibe_batch(tasks=[{"task": "Fix the lint"}, {"task": "Add the type hints"}],
           workdir="/repo", batch_id="night-1")
```

State is written atomically after **each** task (`<VIBE_HOME>/batches/<id>.json`), so a kill, a timeout or a power cut resumes where it stopped — a `done` task is never re-run.

| Parameter | Effect |
|---|---|
| `max_items` | run N tasks then pause; re-issuing the call resumes |
| `stop_on_error` | halt the queue at the first failure |
| `retry_failed` | on resume, retry failed tasks too |
| `run_now` | `false` = create the queue without running it |

Check on it with `vibe_batch_status(batch_id=...)`, or omit the id to list all batches.

## Session & Cost Management

Every call appends a `[usage]` block parsed from the CLI's `export.json`:

```
[usage] {"tokens": {"input_tokens": 8541, "output_tokens": 37,
                    "cached_input_tokens": 8192, "total_tokens": 8578},
         "outcome": "finished"}
```

Cost and tokens are **not** aggregated across a batch; read each task's `[usage]`.

## Pitfalls

- **Linux only.** No Windows or macOS support.
- `model` is silently useless on resumed sessions — see the caveat above.
- `worktree` creates the worktree inside the isolated `VIBE_HOME` (`vibe-mistral/worktrees/...`), not in your repository.
- PR review needs `gh` authenticated; without it you get an actionable error, not a review.
- A reviewer's verdict is not a merge. Read the files it claims to have changed.
- Avoid sharing one working directory across parallel runs.
- Telemetry is off and the plugin never self-updates.

## Verification

Smoke test:

```python
vibe_delegate(task="Respond with exactly: VIBE_SMOKE_OK", max_turns=1)
```

Success criteria:

- Output contains `VIBE_SMOKE_OK`
- A `[usage]` block is present
- No authentication or model errors

For code tasks: expected files changed, and the relevant tests pass when you run them.

## Rules

1. Prefer one-shot `vibe_delegate` for automation; it is simpler and bounded.
2. Always scope a run to a single repo or workdir.
3. Verify on disk — never accept the CLI's self-report as proof.
4. For long tasks, report progress from the `[usage]` block and elapsed time.
5. Report concrete outcomes: files changed, tests, remaining risks.
6. Never reintroduce a local-branch fallback into `vibe_review`.

## Limitations

- **Linux only.**
- `requires_hermes: ">=0.23.4"`.
- Batch cost/tokens are not aggregated.
- **Billing is not guaranteed.** Vibe handles authentication and inference. Mistral subscription coverage of these calls is not guaranteed and may bill as pay-as-you-go.

## License

MIT — see [LICENSE](LICENSE).
