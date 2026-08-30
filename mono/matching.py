from __future__ import annotations
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

StatementLine = dict


def _to_date(value):
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:len(fmt) + 4], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _to_decimal(value, default=Decimal("0")):
    if default is None and value in (None, ""):
        return default
    if value in (None, ""):
        return default
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return default


def normalise_statement(raw: dict) -> list[StatementLine]:
    rows = (raw or {}).get("data") or []
    lines: list[StatementLine] = []
    for row in rows:
        d = _to_date(row.get("date"))
        amount = _to_decimal(row.get("amount"), default=None)
        if d is None or amount is None or amount <= 0:
            continue
        kind = str(row.get("type", "")).lower()
        if kind not in ("credit", "debit"):
            continue
        lines.append({
            "date": d,
            "type": kind,
            "amount": amount,
            "narration": str(row.get("narration") or "").strip(),
            "balance": _to_decimal(row.get("balance")),
            "mono_ref": str(row.get("_id") or row.get("id") or ""),
        })
    lines.sort(key=lambda l: (l["date"], l["mono_ref"]))
    return lines
