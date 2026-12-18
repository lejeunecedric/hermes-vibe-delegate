"""Lecture des compteurs de facturation Mistral : budget Vibe vs allocation API.

Vibe nouvelle génération publie ces compteurs sur l'API publique. C'est ce que
la slash-command `/usage` du TUI affiche, et c'est le seul moyen de savoir
LEQUEL des deux buckets une requête a consommé.

  GET https://api.mistral.ai/v1/billing/subscription  -> plan, payg
  GET https://api.mistral.ai/v1/billing/budget        -> vibe_budget + api_budget

Les deux peuvent être absents (plateforme self-hosted, ou permission
`see_org_inference_usage` manquante) : on renvoie alors None sans échouer.
"""
from __future__ import annotations

import json
import math
from typing import Any

API_BASE = "https://api.mistral.ai/v1"
TIMEOUT = 20


def _get(api_key: str, path: str) -> dict[str, Any] | None:
    """GET JSON sur l'API Mistral. None si indisponible, jamais d'exception."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        f"{API_BASE}/{path}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "hermes-vibe-delegate",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
            return data if isinstance(data, dict) else None
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError):
        return None


def _bucket(entry: dict[str, Any] | None, label: str) -> str:
    if not isinstance(entry, dict):
        return f"  {label}: indisponible"
    pct = entry.get("usage_percentage")
    total = entry.get("initial_budget")
    currency = entry.get("currency", "")
    used = None
    for window in entry.get("windows") or []:
        if isinstance(window, dict) and window.get("used") is not None:
            used = window.get("used")
            break
    reset = entry.get("reset_at") or ""
    payg = entry.get("payg_enabled")
    bits = [f"  {label}: {pct:.2f}%" if isinstance(pct, (int, float)) else f"  {label}: ?"]
    if used is not None and total is not None:
        bits.append(f"{used:.2f} / {total:.2f} {currency}".strip())
    elif total is not None:
        bits.append(f"plafond {total:.2f} {currency}".strip())
    if reset:
        bits.append(f"reset {reset[:10]}")
    if payg is True:
        bits.append("PAYG ACTIVÉ (dépassement facturé)")
    return " | ".join(bits)


def _used(entry: dict[str, Any] | None) -> tuple[float | None, str]:
    if not isinstance(entry, dict):
        return None, ""
    currency = str(entry.get("currency", ""))
    for window in entry.get("windows") or []:
        if isinstance(window, dict) and isinstance(window.get("used"), (int, float)):
            return float(window["used"]), currency
    if isinstance(entry.get("used"), (int, float)):
        return float(entry["used"]), currency
    return None, currency


def read_budgets(api_key: str | None) -> dict[str, Any] | None:
    """Instantané brut des deux compteurs, sans déduction sur le bucket utilisé."""
    if not api_key:
        return None
    return _get(api_key, "billing/budget")


MIN_VISIBLE_DELTA = 0.0000001


def _delta_decimals(delta: float) -> int:
    """Deux décimales pour les montants courants ; jamais masquer un delta non nul."""
    if delta == 0 or abs(delta) >= 0.005:
        return 2
    decimals = max(6, 1 - math.floor(math.log10(abs(delta))))
    return min(12, decimals)


def format_delta(before: dict[str, Any] | None, after: dict[str, Any] | None) -> str:
    """Montre uniquement les deltas observés ; ne prétend pas identifier la clé."""
    lines = ["[budgets]"]
    deltas: dict[str, float] = {}
    for key, label in (("vibe_budget", "Vibe Code"), ("api_budget", "Allocation API")):
        old = _used(before.get(key) if before else None)[0]
        new, currency = _used(after.get(key) if after else None)
        if old is None or new is None:
            lines.append(f"  {label}: indisponible (avant/après non lisible)")
            continue
        delta = new - old
        deltas[key] = delta
        decimals = _delta_decimals(delta)
        formatted = f"{delta:+.{decimals}f}".replace(".", ",", 1)
        if decimals > 2:
            formatted = formatted.rstrip("0").rstrip(",")
        lines.append(f"  {label}: {formatted} {currency}")
    api_delta = deltas.get("api_budget")
    vibe_delta = deltas.get("vibe_budget")
    if (
        api_delta is not None
        and api_delta > MIN_VISIBLE_DELTA
        and vibe_delta is not None
        and abs(vibe_delta) <= MIN_VISIBLE_DELTA
    ):
        lines.append(
            "  WARNING: Allocation API augmentée au lieu du budget Vibe Code.\n"
            "  Vérifier la connexion Vibe / la clé API : ce run semble utiliser l’allocation API."
        )
    elif (
        vibe_delta is not None
        and vibe_delta > MIN_VISIBLE_DELTA
        and (api_delta is None or abs(api_delta) <= MIN_VISIBLE_DELTA)
    ):
        lines.append("  Vibe Code a augmenté ; Allocation API est inchangée sur ce relevé.")
    elif len(deltas) == 2 and all(value > MIN_VISIBLE_DELTA for value in deltas.values()):
        lines.append("  Les deux compteurs ont augmenté ; le bucket exact reste déterminé côté Mistral.")
    elif len(deltas) == 2:
        lines.append("  Aucun changement mesurable sur les deux compteurs.")
    return "\n".join(lines)


def read_usage(api_key: str | None) -> str:
    """Rapport lisible des deux budgets. Ne lève jamais."""
    if not api_key:
        return (
            "ERREUR: aucune clé Mistral disponible. "
            "Utilise `hermes auth add mistral-vibe` ou exporte MISTRAL_API_KEY."
        )

    subscription = _get(api_key, "billing/subscription")
    budget = _get(api_key, "billing/budget")

    if subscription is None and budget is None:
        return (
            "ERREUR: compteurs de facturation illisibles. Causes possibles : "
            "clé invalide/expirée, ou permission `see_org_inference_usage` absente."
        )

    lines: list[str] = []
    if subscription:
        plan = subscription.get("plan_name", "?")
        payg = subscription.get("vibe_payg_enabled")
        lines.append(f"Plan: {plan}" + (" | Vibe PAYG activé" if payg else ""))

    if isinstance(budget, dict):
        lines.append(_bucket(budget.get("vibe_budget"), "Budget Vibe Code"))
        lines.append(_bucket(budget.get("api_budget"), "Allocation API"))
    lines.append(
        "\nCes montants sont des relevés ; le bucket d'un run se vérifie avec son delta avant/après."
    )
    return "\n".join(lines)
