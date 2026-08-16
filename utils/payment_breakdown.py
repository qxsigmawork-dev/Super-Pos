from __future__ import annotations

from typing import Any


def resolve_payment_breakdown(grand_total: Any, paid_amount: Any = None, credit_amount: Any = None) -> dict[str, float | str]:
    """Resolve grand total, paid amount, credit amount and payment status."""
    try:
        grand_total_value = float(grand_total or 0.0)
    except (TypeError, ValueError):
        grand_total_value = 0.0

    try:
        paid_value = float(paid_amount or 0.0)
    except (TypeError, ValueError):
        paid_value = 0.0

    if credit_amount is None:
        credit_value = max(0.0, grand_total_value - paid_value)
    else:
        try:
            credit_value = float(credit_amount or 0.0)
        except (TypeError, ValueError):
            credit_value = 0.0

    if credit_value > 0 and paid_value <= 0:
        status = "KHATA"
    elif credit_value <= 0 and paid_value >= grand_total_value:
        status = "FULL CASH"
    else:
        status = "PARTIAL PAYMENT"

    return {
        "grand_total": grand_total_value,
        "paid_amount": paid_value,
        "credit_amount": credit_value,
        "payment_status": status,
    }
