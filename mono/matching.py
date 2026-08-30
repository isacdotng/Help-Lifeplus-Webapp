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
        result = Decimal(str(value))
    except (InvalidOperation, TypeError):
        return default
    if not result.is_finite():
        return default
    return result


def normalise_statement(raw: dict) -> list[StatementLine]:
    _rows = (raw or {}).get("data")
    rows = _rows if isinstance(_rows, list) else []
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


def deserialize_lines(snapshot) -> list[StatementLine]:
    """Parse a snapshot's JSON-serialised ``transactions`` back into StatementLine dicts.

    ``refresh_snapshot`` stores each line with ``date``/``amount``/``balance`` as
    strings so the row is JSON-serialisable; this reverses that.
    """
    lines: list[StatementLine] = []
    for row in (getattr(snapshot, "transactions", None) or []):
        lines.append({
            "date": _to_date(row.get("date")),
            "type": row.get("type"),
            "amount": _to_decimal(row.get("amount")),
            "narration": row.get("narration", ""),
            "balance": _to_decimal(row.get("balance")),
            "mono_ref": row.get("mono_ref", ""),
        })
    return lines


def find_matches(lines, *, direction, amount, on_or_after, on_or_before,
                 narration_terms, amount_tolerance=Decimal("0")):
    amount = Decimal(str(amount))
    tol = Decimal(str(amount_tolerance))
    terms = [t for t in (str(x).strip().lower() for x in narration_terms) if t]

    results = []
    for line in lines:
        if line["type"] != direction:
            continue
        if abs(line["amount"] - amount) > tol:
            continue
        if not (on_or_after <= line["date"] <= on_or_before):
            continue
        narr = line["narration"].lower()
        score = sum(1 for t in terms if t in narr)
        results.append({
            "line": line,
            "score": score,
            "strength": "strong" if score > 0 else "weak",
        })

    results.sort(key=lambda r: (-r["score"], abs((r["line"]["date"] - on_or_before).days)))
    return results
