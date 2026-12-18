# Mistral Vibe Delegate — plugin Hermes Agent

Délègue du code au CLI [Mistral Vibe](https://mistral.ai/products/vibe) depuis Hermes,
en sous-processus. Quatre outils : délégation de tâche, revue de PR/diff, et files
batch avec reprise après interruption.

> **Plugin communautaire.** Non affilié à Mistral ni à Nous Research. Vibe est
> installé et authentifié séparément ; le plugin ne l'embarque pas.

## Ce que ça fait

| Outil | Rôle |
|---|---|
| `vibe_delegate` | écriture, refactor, debug, scaffold |
| `vibe_review` | revue de PR GitHub ou de diff git |
| `vibe_batch` | file de tâches en série |
| `vibe_batch_status` | progression / liste des batches |

## Prérequis

- **Linux** (le CLI Vibe et les chemins sont POSIX).
- `vibe` installé et authentifié : `uv tool install mistral-vibe && vibe --setup`
- Une clé Mistral, lue dans cet ordre :
  1. `MISTRAL_API_KEY` / `MISTRAL_VIBE_API_KEY` dans l'environnement
  2. le pool Hermes `mistral-vibe` (`hermes auth add mistral-vibe`)
- Pour `vibe_review` par numéro de PR : `gh`, authentifié (`gh auth login`).

## Installation

```bash
hermes plugins install lejeunecedric/hermes-vibe-delegate --enable
```

Les outils apparaissent à la session suivante.

## Isolation

Le plugin ne réutilise pas votre `~/.vibe` : il pose un `VIBE_HOME` dédié
(`<profil>/vibe-mistral/`) avec son propre `config.toml`, MCP et connecteurs
désactivés, télémétrie off. Votre configuration Vibe locale — par exemple un
backend LiteLLM ou un modèle local — n'est donc ni lue ni modifiée.

L'environnement du sous-processus est filtré : toutes les `*_API_KEY` de Hermes
sont retirées, seule la clé Mistral est injectée.

## Exemples

```python
# délégation simple
vibe_delegate(task="Ajoute des tests pour le module auth", workdir="/repo")

# avec raisonnement et worktree isolé
vibe_delegate(task="Refactor le parseur", workdir="/repo",
              thinking="high", worktree="refactor-parser")

# revue d'une PR
vibe_review(target="42", workdir="/repo")
vibe_review(target="origin/main", focus="sécurité")

# file de tâches, bornée, reprenable
vibe_batch(tasks=[{"task": "Corrige le lint"}, {"task": "Ajoute les types"}],
           workdir="/repo", batch_id="nuit-1", max_items=2)
```

## Paramètres principaux

| Paramètre | Effet |
|---|---|
| `model` | défaut `mistral-large-4` ; aussi `mistral-5-0-flash`, `mistral-5-0-nano`, `mistral-medium-latest`, `deepseek-v4-1-flash-1017`, `zai-glm-5-3` |
| `thinking` | `off`/`low`/`medium`/`high`/`xhigh`/`max` |
| `continue_session` / `resume_session` | reprend une session Vibe |
| `worktree` | exécute dans un git worktree isolé |
| `add_dirs` | répertoires accessibles en plus |
| `max_price` / `max_tokens` | budget du run |
| `stop_on_error` / `retry_failed` / `max_items` | comportement du batch |

## Behaviour du batch

L'état est écrit de façon atomique après **chaque** tâche
(`<VIBE_HOME>/batches/<id>.json`). Un kill, un timeout ou une coupure reprend
où il s'est arrêté : une tâche `done` n'est jamais relancée.

## Limites connues

- **Linux uniquement.** Pas de support Windows/macOS.
- `--model` est ignoré sur `continue_session`/`resume_session` : le CLI Vibe le
  refuse (« --model only applies to a new session »).
- Le coût/tokens n'est pas agrégé sur l'ensemble d'un batch ; chaque tâche
  rapporte son bloc `[usage]`.
- La couverture de ces appels par un abonnement Mistral **n'est pas garantie**
  et peut être facturée au tarif API.

## Licence

MIT — voir [LICENSE](LICENSE).
