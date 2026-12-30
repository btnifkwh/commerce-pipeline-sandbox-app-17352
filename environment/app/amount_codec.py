"""Money amount parsing and formatting for the commerce pipeline.

Amounts cross every module boundary in this package: the schema
validator turns wire strings into cents, the order ledger compares
captures against totals, the refund reconciler caps refunds, and the
metrics exporter sums daily buckets.  Keeping the conversion in one
place means a parsing decision here changes behaviour everywhere,
which is exactly why the legacy float path below is dangerous: a
value such as a three decimal string is silently rounded instead of
rejected, and binary float drift can move a cent across a guard.
"""

import re

AMOUNT_PATTERN = re.compile(r"^-?\d+(\.\d+)?$")
CENTS_PER_UNIT = 100


def parse_amount_cents(value):
    """Convert a wire amount to integer cents.

    Legacy behaviour kept for compatibility with the first import
    job: numbers are accepted as well as strings, and the value is
    routed through float rounding.  Callers that need exact decimal
    semantics must not rely on this function yet.
    """
    if value is None:
        raise ValueError("amount is required")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("amount is empty")
        try:
            number = float(text)
        except ValueError:
            raise ValueError("amount is not numeric: %r" % value)
    elif isinstance(value, (int, float, bool)):
        number = float(value)
    else:
        raise ValueError("amount has unsupported type: %r" % type(value))
    return int(round(number * CENTS_PER_UNIT))


def format_cents(cents):
    """Render integer cents as a plain decimal string."""
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise ValueError("cents must be an integer")
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), CENTS_PER_UNIT)
    return "%s%d.%02d" % (sign, whole, frac)


def sum_cents(values):
    """Sum an iterable of cent values, rejecting non integers."""
    total = 0
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("cent values must be integers")
        total += value
    return total


def split_installments(total_cents, parts):
    """Split a total into near equal installments that sum exactly.

    The remainder cents go to the earliest installments so the plan
    is deterministic and never loses a cent to rounding.
    """
    if parts <= 0:
        raise ValueError("parts must be positive")
    if total_cents < 0:
        raise ValueError("total must not be negative")
    base, remainder = divmod(total_cents, parts)
    plan = []
    for index in range(parts):
        plan.append(base + (1 if index < remainder else 0))
    return plan


def allocate_pro_rata(total_cents, weights):
    """Allocate cents across weights with largest remainder rounding."""
    if total_cents < 0:
        raise ValueError("total must not be negative")
    cleaned = []
    for weight in weights:
        if isinstance(weight, bool) or not isinstance(weight, int):
            raise ValueError("weights must be integers")
        if weight < 0:
            raise ValueError("weights must not be negative")
        cleaned.append(weight)
    weight_sum = sum(cleaned)
    if weight_sum == 0:
        raise ValueError("at least one weight must be positive")
    shares = []
    remainders = []
    allocated = 0
    for index, weight in enumerate(cleaned):
        exact_numerator = total_cents * weight
        share, remainder = divmod(exact_numerator, weight_sum)
        shares.append(share)
        remainders.append((remainder, -index))
        allocated += share
    leftover = total_cents - allocated
    order = sorted(range(len(cleaned)),
                   key=lambda i: remainders[i], reverse=True)
    for index in order[:leftover]:
        shares[index] += 1
    return shares


def is_exact_amount_text(value):
    """Return True when a string already has at most two decimals."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not AMOUNT_PATTERN.match(text):
        return False
    if "." not in text:
        return True
    return len(text.split(".", 1)[1]) <= 2


def describe_amount(value):
    """Small diagnostic record used by import reports."""
    try:
        cents = parse_amount_cents(value)
    except ValueError as exc:
        return {"ok": False, "cents": None, "error": str(exc),
                "exact_text": is_exact_amount_text(value)}
    return {"ok": True, "cents": cents, "formatted": format_cents(cents),
            "exact_text": is_exact_amount_text(value)}
