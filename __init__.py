"""vibe-delegate — délègue du code au CLI Mistral Vibe en sous-processus.

Vibe consomme son propre compte Mistral (clé lue depuis le pool Hermes `mistral-vibe`
ou depuis $MISTRAL_API_KEY) dans un VIBE_HOME isolé, sans toucher à ~/.vibe
(qui pointe sur LiteLLM/halogen local).

Feature set aligné sur la skill OpenCode : one-shot, review PR, sessions
(continue/resume), worktree isolé, parallèle, thinking, budget, usage.
"""
from __future__ import annotations

from typing import Any

try:  # paquet
    from .batch import batch_status, create_batch, list_batches, run_batch
    from .runner import DEFAULT_MODEL, PROFILE_DIR, _pool_api_key, run_vibe
    from .usage import read_usage
except ImportError:  # chargé comme module plat par le loader Hermes
    from batch import batch_status, create_batch, list_batches, run_batch
    from runner import DEFAULT_MODEL, PROFILE_DIR, _pool_api_key, run_vibe
    from usage import read_usage

DEFAULT_ROLE_MODELS = {
    "planner": "mistral-5-0-flash",
    "plan-checker": "mistral-5-0-flash",
    "executor": "mistral-5-0-nano",
    "fixer": "mistral-5-0-flash",
    "reviewer": "mistral-5-0-flash",
    "verifier": "mistral-5-0-nano",
}

ROLE_MODELS_ENV = "VIBE_DELEGATE_ROLE_MODELS"
ROLE_MODELS_FILE = PROFILE_DIR / "plugin-data" / "vibe-delegate" / "roles.json"


def _merge_role_models(merged: dict[str, str], data: object) -> None:
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        role = key.strip()
        model = value.strip()
        if role and model:
            merged[role] = model


def role_models() -> dict[str, str]:
    """Modèles par rôle : `<profile>/plugin-data/vibe-delegate/roles.json`.

    Le fichier est surchargé par l'env JSON `VIBE_DELEGATE_ROLE_MODELS`.
    Sans configuration, utilise les rôles par défaut. Les entrées vides ou
    invalides sont ignorées ; les clés inconnues restent autorisées.
    """
    import json
    import os
    merged = dict(DEFAULT_ROLE_MODELS)
    if ROLE_MODELS_FILE.is_file():
        try:
            data = json.loads(ROLE_MODELS_FILE.read_text())
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            _merge_role_models(merged, data)
    raw = os.environ.get(ROLE_MODELS_ENV, "").strip()
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        _merge_role_models(merged, data)
    return merged


def resolve_model(args: dict[str, Any]) -> str:
    """Priorité : `model` explicite > `role` configuré > défaut."""
    explicit = args.get("model")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    role = args.get("role")
    if isinstance(role, str) and role.strip():
        mapped = role_models().get(role.strip())
        if mapped:
            return mapped
    return DEFAULT_MODEL


_MODEL_DESC = (
    "Modèle Vibe. Défaut `mistral-5-0-flash`. Autres: mistral-large-4, "
    "mistral-5-0-nano, mistral-medium-latest, deepseek-v4-1-flash-1017, zai-glm-5-3."
)

DELEGATE_SCHEMA = {
    "name": "vibe_delegate",
    "description": (
        "Délègue une tâche de code au CLI Mistral Vibe (headless). Vibe travaille dans son "
        "propre VIBE_HOME et consomme le compte Mistral. Pour écrire, refactorer, débugger, "
        "ou relire du code. Supporte worktree isolé, sessions, thinking et budget."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "La tâche de code, complète et explicite."},
            "workdir": {"type": "string", "description": "Répertoire de travail absolu."},
            "model": {"type": "string", "description": _MODEL_DESC},
            "role": {
                "type": "string",
                "description": "Rôle de délégation (planner, executor, reviewer, verifier...). "
                               "Choisit le modèle configuré si `model` n'est pas fourni.",
            },
            "max_turns": {"type": "integer", "description": "Tours assistant max (défaut 12, max 40)."},
            "time_limit": {"type": "integer", "description": "Délai max en secondes (défaut 600)."},
            "thinking": {
                "type": "string",
                "enum": ["off", "low", "medium", "high", "xhigh", "max"],
                "description": "Niveau de raisonnement (équivalent --thinking d'OpenCode).",
            },
            "worktree": {
                "type": "string",
                "description": "Nom du git worktree isolé (chaîne vide = nom auto). Isole les modifs.",
            },
            "add_dirs": {
                "type": "array", "items": {"type": "string"},
                "description": "Répertoires supplémentaires accessibles en lecture.",
            },
            "continue_session": {
                "type": "boolean",
                "description": "Reprend la dernière session Vibe de ce dossier.",
            },
            "resume_session": {"type": "string", "description": "ID de session à reprendre."},
            "session_id": {"type": "string", "description": "UUID pour nommer la nouvelle session."},
            "max_price": {"type": "number", "description": "Budget max en dollars pour ce run."},
            "max_tokens": {"type": "integer", "description": "Budget max en tokens cumulés."},
            "enabled_tools": {
                "type": "array", "items": {"type": "string"},
                "description": "Restreint Vibe à ces outils (les autres sont désactivés).",
            },
            "disabled_tools": {
                "type": "array", "items": {"type": "string"},
                "description": "Outils Vibe à désactiver.",
            },
            "approval": {
                "type": "string",
                "enum": ["auto-approve", "accept-edits", "smart-approve", "ask"],
                "description": "Politique d'approbation (défaut auto-approve).",
            },
            "output_format": {
                "type": "string", "enum": ["text", "json", "streaming"],
                "description": "Format de sortie (défaut text).",
            },
        },
        "required": ["task"],
    },
}

REVIEW_SCHEMA = {
    "name": "vibe_review",
    "description": (
        "Relit une PR ou un diff avec Vibe et rapporte bugs, risques de sécurité, "
        "trous de tests et problèmes de style. Équivalent de `opencode pr`."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": "Numéro de PR (gh) ou ref git à comparer (ex: origin/main).",
            },
            "workdir": {"type": "string", "description": "Dépôt git à examiner."},
            "model": {"type": "string", "description": _MODEL_DESC},
            "role": {
                "type": "string",
                "description": "Rôle de revue (reviewer, verifier...). Choisit le modèle configuré si `model` n'est pas fourni.",
            },
            "focus": {
                "type": "string",
                "description": "Angle de revue (ex: sécurité, perf, lisibilité).",
            },
            "time_limit": {"type": "integer", "description": "Délai max en secondes (défaut 600)."},
        },
        "required": ["target"],
    },
}

STRICT_REVIEW_PROMPT = (
    "Tu es relecteur de code senior. Examine le diff cible. Rapporte, par ordre de gravité :\n"
    "1. Bugs réels et cas limites non gérés\n"
    "2. Failles de sécurité (injection, secrets, permissions, désérialisation)\n"
    "3. Trous de couverture de tests\n"
    "4. Problèmes de conception et de style\n"
    "Cite fichier:ligne pour chaque point. Ne propose pas de réécriture complète. "
    "Si le diff est propre, dis-le. Sois concret et bref."
)


def _delegate(
    payload: dict[str, Any] | str,
    **kwargs: Any,
) -> str:
    """Hermes passes plugin arguments as one positional dict."""
    if isinstance(payload, str):
        args = {"task": payload, **kwargs}
    elif isinstance(payload, dict):
        args = payload
    else:
        return f"ERREUR: paramètres invalides pour vibe_delegate: {payload!r}"
    try:
        return run_vibe(
            task=str(args["task"]), workdir=args.get("workdir"),
            model=resolve_model(args),
            max_turns=int(args.get("max_turns", 12)),
            time_limit=int(args.get("time_limit", 600)),
            approval=str(args.get("approval", "auto-approve")),
            thinking=args.get("thinking"),
            worktree=args.get("worktree"),
            add_dirs=args.get("add_dirs"),
            continue_session=bool(args.get("continue_session", False)),
            resume_session=args.get("resume_session"),
            session_id=args.get("session_id"),
            max_price=args.get("max_price"),
            max_tokens=args.get("max_tokens"),
            enabled_tools=args.get("enabled_tools"),
            disabled_tools=args.get("disabled_tools"),
            output_format=str(args.get("output_format", "text")),
        )
    except (KeyError, TypeError, ValueError) as exc:
        return f"ERREUR: paramètres invalides pour vibe_delegate: {exc}"


BATCH_START_SCHEMA = {
    "name": "vibe_batch",
    "description": (
        "Exécute une file de tâches Vibe en série (mode batch/nocturne). Crée la file puis "
        "la déroule, en sauvegardant l'état après chaque tâche : une interruption reprend "
        "où elle s'est arrêtée (ne relance jamais une tâche réussie)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string", "description": "Tâche à exécuter."},
                        "id": {"type": "string", "description": "Identifiant court (défaut t0, t1...)."},
                        "workdir": {"type": "string", "description": "Répertoire propre à cette tâche."},
                        "model": {"type": "string", "description": "Modèle propre à cette tâche."},
                    },
                    "required": ["task"],
                },
                "description": "Liste des tâches (chaîne simple acceptée).",
            },
            "workdir": {"type": "string", "description": "Répertoire commun par défaut."},
            "model": {"type": "string", "description": _MODEL_DESC},
            "role": {
                "type": "string",
                "description": "Rôle par défaut pour les tâches sans `model` (executor, fixer...).",
            },
            "batch_id": {"type": "string", "description": "Nom de la file (défaut auto)."},
            "run_now": {
                "type": "boolean",
                "description": "Exécute la file immédiatement (défaut true). false = création seule.",
            },
            "max_turns": {"type": "integer", "description": "Tours max par tâche (défaut 10)."},
            "time_limit": {"type": "integer", "description": "Délai max par tâche en secondes (défaut 300)."},
            "stop_on_error": {
                "type": "boolean",
                "description": "Arrête la file à la première erreur.",
            },
            "retry_failed": {"type": "boolean", "description": "Relance aussi les tâches en échec."},
            "max_items": {
                "type": "integer",
                "description": "Exécute au plus N tâches puis pause (utile pour un run borné).",
            },
        },
        "required": ["tasks"],
    },
}

BATCH_STATUS_SCHEMA = {
    "name": "vibe_batch_status",
    "description": "État d'un batch Vibe (progression, échecs). Sans batch_id, liste les batches.",
    "parameters": {
        "type": "object",
        "properties": {
            "batch_id": {"type": "string", "description": "ID du batch. Omis = liste tous les batches."},
        },
        "required": [],
    },
}

USAGE_SCHEMA = {
    "name": "vibe_usage",
    "description": (
        "Lit les compteurs de facturation Mistral du compte : budget Vibe Code et "
        "allocation API, avec pourcentage consommé, montants, devise, date de reset "
        "et état pay-as-you-go. C'est ce qu'affiche `/usage` dans le TUI Vibe. "
        "Sert à vérifier QUEL bucket une série de runs a consommé."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}


def _review(
    payload: dict[str, Any] | str,
    **kwargs: Any,
) -> str:
    """Hermes passes plugin arguments as one positional dict."""
    if isinstance(payload, str):
        args = {"target": payload, **kwargs}
    elif isinstance(payload, dict):
        args = payload
    else:
        return f"ERREUR: paramètres invalides pour vibe_review: {payload!r}"
    target = args.get("target")
    if not isinstance(target, str) or not target:
        return "ERREUR: vibe_review attend un target non vide."
    workdir = args.get("workdir")
    model = resolve_model(args)
    focus = args.get("focus")
    try:
        time_limit = int(args.get("time_limit", 600))
    except (TypeError, ValueError):
        return "ERREUR: time_limit doit être un entier pour vibe_review."
    """Revue de PR/diff : construit le diff en amont, ne laisse pas Vibe le deviner."""
    import subprocess
    from pathlib import Path

    cwd = Path(workdir).expanduser() if workdir else Path.cwd()

    def git(*args: str) -> str:
        try:
            proc = subprocess.run(
                ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=60,
            )
            return proc.stdout.strip() if proc.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""

    diff = ""
    label = target.strip()
    if label.isdigit():
        # `gh pr diff` d'abord : c'est le SEUL qui rende le diff de la PR demandée.
        # Ne jamais retomber sur `origin/main...HEAD` : ça relirait la branche locale,
        # pas la PR #N, et donnerait une revue silencieusement fausse.
        try:
            fetched = subprocess.run(
                ["gh", "pr", "diff", label], cwd=str(cwd),
                capture_output=True, text=True, timeout=120,
            )
            diff = fetched.stdout if fetched.returncode == 0 else ""
            gh_error = fetched.stderr.strip() if fetched.returncode != 0 else ""
        except FileNotFoundError:
            return (
                "ERREUR: `gh` introuvable. Installe gh ou fournis une ref git "
                "(ex: origin/main) au lieu d'un numéro de PR."
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"ERREUR: `gh pr diff {label}` a échoué: {exc}"
        if not diff:
            return (
                f"ERREUR: aucun diff pour la PR #{label} "
                f"({gh_error[:200] or 'réponse vide de gh'}). "
                "Vérifie le numéro, le dépôt, et `gh auth status`."
            )
        label = f"PR #{label}"
    else:
        diff = git("diff", label)

    if not diff.strip():
        return f"ERREUR: aucun diff récupérable pour « {target} » dans {cwd}."

    if len(diff) > 120_000:
        diff = diff[:120_000] + "\n\n[diff tronqué à 120k caractères]"

    focus_line = f"\nAngle demandé : {focus}.\n" if focus else ""
    task = (
        f"Voici le diff de {label}.\n{focus_line}\n"
        f"{STRICT_REVIEW_PROMPT}\n\n--- DIFF ---\n{diff}"
    )
    return run_vibe(
        task=task, workdir=str(cwd), model=model, max_turns=4,
        time_limit=time_limit, approval="auto-approve", capture_usage=True,
    )


def _batch(
    payload: dict[str, Any] | list[Any],
    **kwargs: Any,
) -> str:
    """Hermes passes plugin arguments as one positional dict."""
    if isinstance(payload, list):
        args = {"tasks": payload, **kwargs}
    elif isinstance(payload, dict):
        args = payload
    else:
        return f"ERREUR: paramètres invalides pour vibe_batch: {payload!r}"
    try:
        state = create_batch(
            args["tasks"], workdir=args.get("workdir"),
            model=resolve_model(args), batch_id=args.get("batch_id"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        return f"ERREUR: {exc}"
    if not bool(args.get("run_now", True)):
        return (
            f"Batch {state['id']} créé avec {len(state['items'])} tâche(s). "
            "Lance-le avec vibe_batch_status(batch_id=...) puis run."
        )
    try:
        max_items = args.get("max_items")
        return run_batch(
            state["id"], max_turns=int(args.get("max_turns", 10)),
            time_limit=int(args.get("time_limit", 300)),
            stop_on_error=bool(args.get("stop_on_error", False)),
            retry_failed=bool(args.get("retry_failed", False)),
            max_items=int(max_items) if max_items is not None else None,
        )
    except (KeyError, TypeError, ValueError) as exc:
        return f"ERREUR: paramètres invalides pour vibe_batch: {exc}"


def _batch_status(payload: dict[str, Any] | str | None = None, **_: Any) -> str:
    if isinstance(payload, dict):
        batch_id = payload.get("batch_id")
    else:
        batch_id = payload
    return batch_status(batch_id) if batch_id else list_batches()


def _usage(*_a: object, **_: object) -> str:
    return read_usage(_pool_api_key())


def register(ctx) -> None:
    ctx.register_tool(
        name="vibe_delegate", toolset="vibe_delegate", schema=DELEGATE_SCHEMA,
        handler=_delegate,
        description="Délègue du code au CLI Mistral Vibe (compte Mistral, VIBE_HOME isolé).",
        emoji="🌬️", default_platforms=("cli", "desktop", "tui"),
    )
    ctx.register_tool(
        name="vibe_review", toolset="vibe_delegate", schema=REVIEW_SCHEMA,
        handler=_review,
        description="Relit une PR ou un diff avec Vibe (bugs, sécurité, tests, style).",
        emoji="🔍", default_platforms=("cli", "desktop", "tui"),
    )
    ctx.register_tool(
        name="vibe_batch", toolset="vibe_delegate", schema=BATCH_START_SCHEMA,
        handler=_batch,
        description="Exécute une file de tâches Vibe en série, avec reprise après interruption.",
        emoji="🌙", default_platforms=("cli", "desktop", "tui"),
    )
    ctx.register_tool(
        name="vibe_batch_status", toolset="vibe_delegate", schema=BATCH_STATUS_SCHEMA,
        handler=_batch_status,
        description="État d'un batch Vibe, ou liste des batches.",
        emoji="📊", default_platforms=("cli", "desktop", "tui"),
    )
    ctx.register_tool(
        name="vibe_usage", toolset="vibe_delegate", schema=USAGE_SCHEMA,
        handler=_usage,
        description="Compteurs de facturation Mistral : budget Vibe Code vs allocation API.",
        emoji="📈", default_platforms=("cli", "desktop", "tui"),
    )
