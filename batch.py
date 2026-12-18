"""Mode batch : une file de tâches Vibe exécutée en série, avec état et reprise.

Chaque tâche est un dict `{"id", "task", "workdir", "model", "status", ...}`.
L'état vit dans un fichier JSON sous le VIBE_HOME isolé, donc un batch
interrompu (timeout, kill, nuit qui se termine) reprend là où il s'est arrêté.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

try:  # paquet
    from .runner import DEFAULT_MODEL, RUNS_DIR, run_vibe
except ImportError:  # module plat
    from runner import DEFAULT_MODEL, RUNS_DIR, run_vibe

BATCH_DIR = RUNS_DIR.parent / "batches"


def _batch_path(batch_id: str) -> Path:
    safe = "".join(c for c in batch_id if c.isalnum() or c in "-_") or "batch"
    return BATCH_DIR / f"{safe}.json"


def _load(batch_id: str) -> dict | None:
    path = _batch_path(batch_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save(state: dict) -> None:
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    path = _batch_path(state["id"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    tmp.replace(path)


def create_batch(
    tasks: list[dict],
    workdir: str | None = None,
    model: str | None = DEFAULT_MODEL,
    batch_id: str | None = None,
) -> dict:
    """Enregistre une file sans l'exécuter. Chaque item: {"task": "...", "workdir"?, "model"?}."""
    bid = batch_id or f"batch-{uuid.uuid4().hex[:10]}"
    items = []
    for i, item in enumerate(tasks):
        if isinstance(item, str):
            item = {"task": item}
        if not isinstance(item, dict) or not item.get("task"):
            raise ValueError(f"tâche #{i} invalide : {item!r}")
        items.append({
            "index": i,
            "id": item.get("id") or f"t{i}",
            "task": item["task"],
            "workdir": item.get("workdir") or workdir,
            "model": item.get("model") or model,
            "status": "pending",
            "attempts": 0,
            "result": "",
            "usage": None,
            "started_at": None,
            "ended_at": None,
        })
    state = {
        "id": bid, "created_at": time.time(), "model": model,
        "workdir": workdir, "items": items, "status": "pending",
    }
    _save(state)
    return state


def _summarize(state: dict) -> str:
    items = state.get("items", [])
    done = sum(1 for i in items if i.get("status") == "done")
    failed = sum(1 for i in items if i.get("status") == "failed")
    pending = sum(1 for i in items if i.get("status") == "pending")
    errors = [i for i in items if i.get("status") == "failed"]
    lines = [
        f"Batch {state['id']} — {done} réussie(s), {failed} échec(s), {pending} en attente",
    ]
    if errors:
        lines.append("Échecs : " + ", ".join(f"{e['id']} ({e.get('error', 'erreur')[:80]})" for e in errors[:8]))
    return "\n".join(lines)


def run_batch(
    batch_id: str,
    max_turns: int = 10,
    time_limit: int = 300,
    stop_on_error: bool = False,
    retry_failed: bool = False,
    max_items: int | None = None,
) -> str:
    """Exécute (ou reprend) une file. Idempotent : ne relance pas les items `done`."""
    state = _load(batch_id)
    if state is None:
        return f"ERREUR: batch inconnu: {batch_id}"

    state["status"] = "running"
    _save(state)

    processed = 0
    for item in state["items"]:
        if item.get("status") == "done":
            continue
        if item.get("status") == "failed" and not retry_failed:
            continue
        if max_items is not None and processed >= max_items:
            state["status"] = "paused"
            _save(state)
            return _summarize(state) + f"\nPause après {processed} item(s) (max_items={max_items})."

        item["status"] = "running"
        item["attempts"] = int(item.get("attempts") or 0) + 1
        item["started_at"] = time.time()
        _save(state)

        result = run_vibe(
            task=item["task"],
            workdir=item.get("workdir"),
            model=item.get("model"),
            max_turns=max_turns,
            time_limit=time_limit,
        )
        item["ended_at"] = time.time()
        failed = result.startswith("ERREUR")
        item["status"] = "failed" if failed else "done"
        item["result"] = result[-4000:]
        if failed:
            item["error"] = result.splitlines()[0][:200]
        _save(state)
        processed += 1

        if failed and stop_on_error:
            state["status"] = "stopped"
            _save(state)
            return _summarize(state) + "\nArrêt sur erreur (stop_on_error)."

    pending = [i for i in state["items"] if i.get("status") in {"pending", "running"}]
    state["status"] = "done" if not pending else "partial"
    _save(state)
    return _summarize(state) + _usage_details(state)


def _usage_details(state: dict) -> str:
    """Retourne le coût et les deltas de chaque tâche exécutée."""
    rows = []
    for item in state.get("items", []):
        result = item.get("result") or ""
        if not result:
            continue
        usage = next((line for line in result.splitlines() if line.startswith("[usage]")), "")
        budgets = "\n".join(
            line for line in result.splitlines()
            if line.startswith("[budgets]") or line.startswith("  ")
        )
        rows.append(f"\n[{item['id']}] {usage}\n{budgets}".rstrip())
    return "\n".join(rows) if rows else ""


def batch_status(batch_id: str) -> str:
    state = _load(batch_id)
    if state is None:
        return f"ERREUR: batch inconnu: {batch_id}"
    rows = [_summarize(state), ""]
    for item in state.get("items", []):
        rows.append(f"  [{item.get('status','?'):8}] {item['id']:6} {item['task'][:70]}")
    return "\n".join(rows)


def list_batches() -> str:
    if not BATCH_DIR.is_dir():
        return "Aucun batch."
    files = sorted(BATCH_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "Aucun batch."
    rows = []
    for f in files[:20]:
        try:
            s = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        n = len(s.get("items", []))
        d = sum(1 for i in s.get("items", []) if i.get("status") == "done")
        rows.append(f"{s.get('id')}\t{s.get('status')}\t{d}/{n} faites")
    return "\n".join(rows) if rows else "Aucun batch."
