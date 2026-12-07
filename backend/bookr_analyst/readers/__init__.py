"""Home readers, ported from the Bookkr Ops board's SQL (ops-dashboard/src/queries). Each takes a `db.Con` inside
`live.transaction()` and the excluded user ids, binds `$start`/`$end` (or `$now`) and `$excluded` as naive UTC, and
returns snake_case numbers. Keep the SQL as close to Ops as possible: only the placeholders and aliases differ."""
import math


def rupees(value) -> float:
    """Rupees, to the paisa (rounds half up, like JavaScript's Math.round). None (no amount) is 0, as on Ops."""
    return 0.0 if value is None else math.floor(float(value) * 100 + 0.5) / 100
