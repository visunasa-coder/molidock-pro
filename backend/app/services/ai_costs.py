"""Cost estimates from explicitly configured provider token tariffs."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


MAX_TOKENS_PER_FIELD = 1_000_000
MAX_RATE_USD_PER_MILLION = Decimal("100000")
USD_QUANTUM = Decimal("0.00000001")


def estimate_request_cost(
    input_tokens: object,
    output_tokens: object,
    input_rate_usd_per_million: object,
    output_rate_usd_per_million: object,
) -> Decimal | None:
    """Return a rounded USD estimate only when both usage counts and rates are known and valid."""
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (input_tokens, output_tokens)):
        return None
    if not 0 <= input_tokens <= MAX_TOKENS_PER_FIELD or not 0 <= output_tokens <= MAX_TOKENS_PER_FIELD:
        return None
    try:
        input_rate = Decimal(str(input_rate_usd_per_million))
        output_rate = Decimal(str(output_rate_usd_per_million))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not input_rate.is_finite() or not output_rate.is_finite():
        return None
    if not (Decimal(0) <= input_rate <= MAX_RATE_USD_PER_MILLION):
        return None
    if not (Decimal(0) <= output_rate <= MAX_RATE_USD_PER_MILLION):
        return None
    total = (Decimal(input_tokens) * input_rate + Decimal(output_tokens) * output_rate) / Decimal(1_000_000)
    return total.quantize(USD_QUANTUM, rounding=ROUND_HALF_UP)
