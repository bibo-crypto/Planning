"""Local reference data store.

This is deliberately JSON-backed until the central database phase is approved.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from utility.utils import APP_DATA_DIR

PATH = APP_DATA_DIR / "settings" / "master_data.json"
DEFAULTS = {
    "customers": [],
    "machines": [
        {"code": "3305", "number": "4", "rocche": "672"},
        {"code": "3301", "number": "11", "rocche": "6"},
        {"code": "3310", "number": "12", "rocche": "24"},
        {"code": "3306", "number": "9", "rocche": "32"},
        {"code": "3302", "number": "10", "rocche": "56"},
        {"code": "3307", "number": "7", "rocche": "72"},
        {"code": "3303", "number": "8", "rocche": "128"},
        {"code": "3308", "number": "5", "rocche": "192"},
        {"code": "3304", "number": "6", "rocche": "384"},
        {"code": "3309", "number": "3", "rocche": "672"},
    ],
    # Delave colours (Colore starting with "#") get their own Articolo,
    # which is unrelated to the raw yarn's own Articolo -- unlike a normal
    # colour, where the raw yarn's Articolo is always the same digits with
    # "C" swapped for "G" (C010032S -> G010032S). Every place that resolves
    # a finished colour's Articolo back to its raw yarn (Show Orders'
    # PG-X/shortage matching, the Filato x Tinturia export, and the Edit
    # PG-X dialog) needs this table checked first, before falling back to
    # the plain C->G rule. One row per Delave Articolo actually seen.
    "delave_map": [],
    # Which customer an Articolo belongs to, by the start of the Articolo (Biglietti reads the customer of every Data
    # Biglietti row from here).  "Articolo" holds one or more prefixes separated by commas ("C010, C011"): an Articolo
    # that starts with one of them is that customer's.  Edit it in Master Data > Articolo -> Cliente.
    "articolo_clients": [
        {"articolo": "C010, C011", "cliente": "MED", "codice_cliente": "3004"},
        {"articolo": "C13", "cliente": "ELVY", "codice_cliente": "3009"},
        {"articolo": "C17", "cliente": "EL KAMAL", "codice_cliente": "3019"},
        {"articolo": "C15", "cliente": "SHARABATI", "codice_cliente": "3017"},
    ],
}


def load() -> dict[str, list[dict[str, Any]]]:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    # deep copy: callers edit the rows they get, and that must never reach DEFAULTS
    result = {key: copy.deepcopy(list(data.get(key, defaults))) for key, defaults in DEFAULTS.items()}
    # Drop the old, generic machine rows from the first prototype.
    result["machines"] = [m for m in result["machines"] if m.get("number") and m.get("rocche")]
    return result


def save(data: dict[str, list[dict[str, Any]]]) -> None:
    from utility.atomic import atomic_write_text
    atomic_write_text(PATH, json.dumps(data, ensure_ascii=False, indent=2))
    _delave_maps_cache.clear()
    try:   # a changed machine capacity must reach the calculations right away
        from calculate import constants
        constants.reload_machines()
    except Exception:  # noqa: BLE001 -- reference data is saved; a reload problem is only logged
        import logging
        logging.getLogger(__name__).exception("Could not reload the machine tables")


def validate_machine(item: dict[str, Any], existing: list[dict[str, Any]], editing_index: int | None = None) -> str | None:
    """Error text for a machine row that must not be saved, else None."""
    values: dict[str, int] = {}
    for field, label in (("code", "Code"), ("number", "Number"), ("rocche", "Rocche")):
        text = str(item.get(field, "")).strip()
        if not text.isdigit() or int(text) <= 0:
            return f"{label} must be a positive whole number."
        values[field] = int(text)
    for index, other in enumerate(existing):
        if index == editing_index:
            continue
        for field, label in (("code", "Code"), ("number", "Number")):
            if str(other.get(field, "")).strip() == str(values[field]):
                return f"{label} {values[field]} is already used by another machine."
    return None


def articolo_prefixes(cell: Any) -> list[str]:
    """The prefixes written in the Articolo cell of an Articolo -> Cliente row: 'C010, C011' -> ['C010', 'C011']."""
    return [part.strip().upper() for part in re.split(r"[,;\s]+", str(cell or "")) if part.strip()]


def validate_articolo_client(item: dict[str, Any], existing: list[dict[str, Any]], editing_index: int | None = None) -> str | None:
    """Error text for an Articolo -> Cliente row that must not be saved, else None."""
    prefixes = articolo_prefixes(item.get("articolo"))
    if not prefixes:
        return "Articolo is required (one or more starts of an Articolo, e.g. C010, C011)."
    if not str(item.get("cliente", "")).strip():
        return "Cliente is required."
    code = str(item.get("codice_cliente", "")).strip()
    if not code.isdigit():
        return "Codice Cliente must be the customer's ERP code (digits only), e.g. 3004."
    for index, other in enumerate(existing):
        if index == editing_index:
            continue
        clash = set(prefixes) & set(articolo_prefixes(other.get("articolo")))
        if clash:
            return f"{', '.join(sorted(clash))} already belongs to {other.get('cliente', '')} ({other.get('codice_cliente', '')})."
    return None


def customer_for_articolo(articolo: str) -> dict[str, str] | None:
    """The customer of *articolo* by Master Data > Articolo -> Cliente: ``{"cliente", "codice_cliente", "prefix"}``.

    The longest matching prefix wins; None when no row matches (the caller decides what an unknown Articolo means)."""
    value = str(articolo or "").strip().upper()
    if not value:
        return None
    best: tuple[int, dict[str, str]] | None = None
    for row in load().get("articolo_clients", []):
        for prefix in articolo_prefixes(row.get("articolo")):
            if value.startswith(prefix) and (best is None or len(prefix) > best[0]):
                best = (len(prefix), {"cliente": str(row.get("cliente", "")).strip(),
                                      "codice_cliente": str(row.get("codice_cliente", "")).strip(), "prefix": prefix})
    return best[1] if best else None


_delave_maps_cache: dict[str, dict[str, str]] = {}


def _delave_maps() -> tuple[dict[str, str], dict[str, str]]:
    """(delave Articolo -> raw Articolo, raw Articolo -> delave Articolo),
    rebuilt from disk only after the first call or after save() invalidates it."""
    if not _delave_maps_cache:
        forward: dict[str, str] = {}
        backward: dict[str, str] = {}
        for row in load().get("delave_map", []):
            delave = str(row.get("delave_articolo", "")).strip().upper()
            raw = str(row.get("raw_articolo", "")).strip().upper()
            if delave and raw:
                forward[delave] = raw
                backward.setdefault(raw, delave)
        _delave_maps_cache["forward"] = forward
        _delave_maps_cache["backward"] = backward
    return _delave_maps_cache["forward"], _delave_maps_cache["backward"]


def raw_articolo_for(articolo: str) -> str:
    """Resolve a finished colour's Articolo to its raw-yarn Articolo.

    Checks the Delave override table first (see DEFAULTS["delave_map"]),
    since a Delave colour's Articolo does not share its digits with the
    raw yarn's the way a normal colour's does. Falls back to the plain
    C -> G digit-preserving rule used everywhere else (C010032S ->
    G010032S) when there is no override, or the value is not C-prefixed.
    """
    a = str(articolo or "").strip().upper()
    if not a:
        return ""
    forward, _backward = _delave_maps()
    if a in forward:
        return forward[a]
    if a.startswith("C") and len(a) > 1:
        return "G" + a[1:]
    return a


def finished_articolo_for(raw_articolo: str) -> str:
    """Reverse of raw_articolo_for(): guess a finished colour's Articolo
    from a raw yarn's Articolo, e.g. for suggesting Articolo choices from
    Magazino Filato stock in the Edit PG-X dialog. Delave override first,
    then the plain G -> C rule."""
    a = str(raw_articolo or "").strip().upper()
    if not a:
        return ""
    _forward, backward = _delave_maps()
    if a in backward:
        return backward[a]
    if a.startswith("G") and len(a) > 1:
        return "C" + a[1:]
    return a
