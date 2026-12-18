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
        vibe = budget.get("vibe_budget") or {}
        api = budget.get("api_budget") or {}
        vp = vibe.get("usage_percentage")
        ap = api.get("usage_percentage")
        if isinstance(vp, (int, float)) and isinstance(ap, (int, float)):
            if vp < ap / 4:
                lines.append("\nLecture: le budget Vibe bouge bien plus que l'API "
                             "-> les runs tapent sur le quota Vibe Code.")
            elif abs(vp - ap) < 0.01:
                lines.append("\nLecture: les deux compteurs bougent identiquement "
                             "-> impossible de distinguer le bucket sur ce relevé.")
    lines.append(
        "\nRappel: ce relevé mesure la consommation, il ne force pas le bucket. "
        "Le routage est décidé côté Mistral selon la clé utilisée."
    )
    return "\n".join(lines)
