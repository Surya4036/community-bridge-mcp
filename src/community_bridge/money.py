"""Money helpers. All amounts are integer cents in USD (NFR-1); floats are never used."""

MAX_AMOUNT_CENTS = 100_000_000  # $1,000,000.00 per request (SPEC A3)


def is_valid_amount(value: object) -> bool:
    """True for a plain int (not bool) from 1 to MAX_AMOUNT_CENTS."""
    return type(value) is int and 1 <= value <= MAX_AMOUNT_CENTS


def format_cents(cents: int) -> str:
    """Format integer cents as a USD display string, for example 970000 -> "$9,700.00"."""
    if type(cents) is not int:
        raise TypeError("cents must be an int")
    sign = "-" if cents < 0 else ""
    dollars, rem = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rem:02d}"
