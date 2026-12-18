"""Exécution du sous-processus Vibe pour le plugin vibe-delegate.

Feature set aligné sur la skill OpenCode : one-shot, review PR, sessions
(continue/resume), worktree isolé, parallélisme, thinking, modèle forcé,
budget (prix/tokens), et stats d'usage (tokens + coût via --output-dir).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent
PROFILE_DIR = PLUGIN_DIR.parent.parent  # .../profiles/<name>
VIBE_HOME = PROFILE_DIR / "vibe-mistral"
RUNS_DIR = VIBE_HOME / "runs"

DEFAULT_MODEL = "mistral-5-0-flash"
DEFAULT_TIMEOUT = 600


def _pool_api_key() -> str | None:
    """Clé Mistral : env d'abord, sinon pool Hermes (slice `mistral-vibe`)."""
    env = os.environ.get("MISTRAL_API_KEY") or os.environ.get("MISTRAL_VIBE_API_KEY")
    if env:
        return env.strip()
    auth = PROFILE_DIR / "auth.json"
    if not auth.is_file():
        return None
    try:
        data = json.loads(auth.read_text())
    except (OSError, ValueError):
        return None
    entries = data.get("credential_pool", {}).get("mistral-vibe") or []
    if isinstance(entries, dict):
        entries = [entries]
    for entry in entries:
        if isinstance(entry, dict):
            key = entry.get("access_token") or entry.get("api_key") or ""
            if key:
                return str(key).strip()
    return None


def _resolve_vibe() -> str | None:
    found = shutil.which("vibe")
    if found:
        return found
    for candidate in (Path.home() / ".local/bin/vibe", Path("/usr/local/bin/vibe")):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _prepare_home() -> Path:
    """VIBE_HOME isolé : provider Mistral, pas de MCP/connecteurs, pas de télémétrie."""
    VIBE_HOME.mkdir(parents=True, exist_ok=True)
    config = VIBE_HOME / "config.toml"
    if not config.is_file():
        config.write_text(
            f'active_model = "{DEFAULT_MODEL}"\n'
            "enable_telemetry = false\n"
            "enable_model_catalog = true\n"
            "enable_builtin_models = true\n"
            "enable_mcp = false\n"
            "enable_connectors = false\n"
            'default_approval_policy = "auto-approve"\n'
        )
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return VIBE_HOME


def _child_env(api_key: str) -> dict:
    """Env enfant : clé Mistral seule, aucune autre clé Hermes héritée."""
    env = {
        k: v for k, v in os.environ.items()
        if not k.endswith("_API_KEY") and k != "MISTRAL_VIBE_API_KEY"
    }
    env["VIBE_HOME"] = str(VIBE_HOME)
    env["MISTRAL_API_KEY"] = api_key
    local_bin = str(Path.home() / ".local/bin")
    # Déduplique en gardant l'ordre : l'environnement hérité peut déjà contenir
    # plusieurs fois le même répertoire (PATH de session re-composé).
    seen, parts = set(), []
    for part in [local_bin, *env.get("PATH", "").split(":")]:
        if part and part not in seen:
            seen.add(part)
            parts.append(part)
    env["PATH"] = ":".join(parts)
    return env


def _read_usage(output_dir: Path) -> dict:
    """Lit export.json écrit par --output-dir (tokens, coût, raison d'arrêt)."""
    export = output_dir / "export.json"
    if not export.is_file():
        return {}
    try:
        data = json.loads(export.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    usage_data = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    keep = {}
    if usage_data:
        tokens = dict(usage_data)
        if "total_tokens" not in tokens:
            tokens["total_tokens"] = sum(
                value for key, value in tokens.items()
                if key in {"input_tokens", "output_tokens"} and isinstance(value, (int, float))
            )
        keep["tokens"] = tokens
    for src, dst in (
        ("tokenUsage", "tokens"), ("cost", "cost"), ("cost_usd", "cost_usd"),
        ("totalCost", "cost"), ("stopReason", "stop_reason"), ("outcome", "outcome"),
    ):
        if src in data and dst not in keep:
            keep[dst] = data[src]
    return keep


def run_vibe(
    task: str = "",
    workdir: str | None = None,
    model: str | None = DEFAULT_MODEL,
    max_turns: int = 12,
    time_limit: int = DEFAULT_TIMEOUT,
    approval: str = "auto-approve",
    thinking: str | None = None,
    continue_session: bool = False,
    resume_session: str | None = None,
    session_id: str | None = None,
    worktree: str | None = None,
    add_dirs: list[str] | None = None,
    max_price: float | None = None,
    max_tokens: int | None = None,
    enabled_tools: list[str] | None = None,
    disabled_tools: list[str] | None = None,
    output_format: str = "text",
    prompt_file: str | None = None,
    system_prompt_file: str | None = None,
    capture_usage: bool = True,
) -> str:
    vibe = _resolve_vibe()
    if not vibe:
        return "ERREUR: binaire `vibe` introuvable (attendu dans ~/.local/bin/vibe)."

    api_key = _pool_api_key()
    from usage import format_delta, read_budgets

    if not api_key:
        return (
            "ERREUR: aucune clé Mistral disponible. Ajoute-la avec "
            "`hermes auth add mistral-vibe`, ou exporte MISTRAL_API_KEY.\n\n"
            + format_delta(None, None)
        )
    before_budgets = read_budgets(api_key)

    _prepare_home()
    cwd = Path(workdir).expanduser() if workdir else Path.cwd()
    if not cwd.is_dir():
        return f"ERREUR: répertoire de travail introuvable: {cwd}"

    limit = max(10, min(int(time_limit), 1800))
    cmd = [vibe]

    # Session : resume explicite, sinon continue, sinon nouveau run.
    if resume_session:
        cmd += ["--resume", resume_session]
    elif continue_session:
        cmd += ["--continue"]
    elif session_id:
        cmd += ["--session-id", session_id]

    if prompt_file:
        cmd += ["--prompt-file", str(Path(prompt_file).expanduser())]
    else:
        cmd += ["-p", task]

    cmd += ["--output", output_format if output_format in {"text", "json", "streaming"} else "text"]
    cmd += ["--max-turns", str(max(1, min(int(max_turns), 40)))]
    cmd += ["--time-limit", str(limit)]

    if model and not (resume_session or continue_session):
        # --model ne s'applique qu'à une nouvelle session (Vibe refuse sinon).
        cmd += ["--model", model]
    if approval in {"ask", "accept-edits", "smart-approve", "auto-approve"}:
        if approval == "auto-approve":
            cmd += ["--auto-approve"]
        elif approval == "smart-approve":
            cmd += ["--smart-approve"]
        else:
            cmd += ["--approval-policy", approval]
    if thinking:
        cmd += ["--thinking", thinking]
    if worktree is not None:
        cmd += ["--worktree"] + ([worktree] if worktree else [])
    for d in add_dirs or []:
        cmd += ["--add-dir", str(Path(d).expanduser())]
    if max_price is not None:
        cmd += ["--max-price", str(max_price)]
    if max_tokens is not None:
        cmd += ["--max-tokens", str(int(max_tokens))]
    for t in enabled_tools or []:
        cmd += ["--enabled-tools", t]
    for t in disabled_tools or []:
        cmd += ["--disabled-tools", t]
    if system_prompt_file:
        cmd += ["--system-prompt-file", str(Path(system_prompt_file).expanduser())]

    out_dir: Path | None = None
    if capture_usage:
        out_dir = RUNS_DIR / f"run-{uuid.uuid4().hex[:12]}"
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd += ["--output-dir", str(out_dir)]

    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), env=_child_env(api_key), capture_output=True,
            text=True, timeout=limit + 30,
        )
    except subprocess.TimeoutExpired:
        return (
            f"ERREUR: Vibe a dépassé la limite de {limit}s.\n\n"
            + format_delta(before_budgets, read_budgets(api_key))
        )
    except OSError as exc:
        return (
            f"ERREUR: lancement de Vibe impossible: {exc}\n\n"
            + format_delta(before_budgets, read_budgets(api_key))
        )

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0 and not out:
        return (
            f"ERREUR Vibe (code {proc.returncode}):\n{err[-2000:]}\n\n"
            + format_delta(before_budgets, read_budgets(api_key))
        )

    if out_dir is not None:
        usage = _read_usage(out_dir)
        if usage:
            out = f"{out}\n\n[usage] {json.dumps(usage, ensure_ascii=False)}".strip()
        elif out_dir.is_dir() and not any(out_dir.iterdir()):
            shutil.rmtree(out_dir, ignore_errors=True)
    if err and "Reading API keys" not in err:
        out = f"{out}\n\n[stderr]\n{err[-1500:]}".strip()
    out = out or "(Vibe n'a produit aucune sortie)"
    return out + "\n\n" + format_delta(before_budgets, read_budgets(api_key))
