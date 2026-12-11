from fractions import Fraction
from math import gcd

from app import releases
from app.errors import Conflict

EVENTS = ("completed", "opened", "rejected", "selected")


def _invalid(generation):
    return Conflict("Stored observations failed validation", details={"generation": generation})


def _exact(numerator, denominator):
    return Fraction(numerator, denominator) if denominator else None


def _ratio(numerator, denominator):
    """Return a proportion without rounding away small differences.

    A shift report is checked against receipts recomputed as exact proportions, so a
    rounded decimal would flatten 1/12000 and 1/12001 into the same figure.  The float
    keeps the full binary value; the companion ratio carries the exact rational value.
    """
    exact = _exact(numerator, denominator)
    if exact is None:
        return None, None
    return float(exact), {"numerator": exact.numerator, "denominator": exact.denominator}


def _exact_json(value):
    if value is None:
        return None
    divisor = gcd(abs(value.numerator), value.denominator) or 1
    return {"numerator": value.numerator // divisor, "denominator": value.denominator // divisor}


def _counter_totals(db, table, generation):
    return {row["event"]: row["count"] for row in db.execute(
        f"SELECT event, count FROM {table} WHERE generation=?", (generation,))}


def _counters(db, generation):
    row = db.execute("SELECT * FROM observation_stats WHERE generation=?", (generation,)).fetchone()
    if row is None:
        return {"generation": generation, "impressions": 0, "nonempty_impressions": 0, "exposures": 0,
                "distinct_exposed_items": 0, "events": {event: 0 for event in EVENTS},
                "event_impressions": {event: 0 for event in EVENTS}}
    counters = dict(row)
    # Recompute both receipt totals from the raw receipt rows (the small table), so the
    # report's counts and delta are checkable against exactly what was recorded.  One
    # indexed pass confirms the exposure totals and that every stored exposure is a JSON
    # string array.  The counters are also maintained by triggers inside the write
    # transaction that records the exposure or receipt, so this read sees one instant.
    total, malformed = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN json_valid(ids) "
        "AND json_type(ids)='array' THEN 0 ELSE 1 END), 0) "
        "FROM impressions WHERE generation=?", (generation,)).fetchone()
    if malformed or total != counters["impressions"]:
        raise _invalid(generation)
    receipts = {event: 0 for event in EVENTS}
    impressions = {event: 0 for event in EVENTS}
    for event, rows, responders in db.execute(
            "SELECT responses.event, COUNT(*), COUNT(DISTINCT responses.impression) "
            "FROM responses JOIN impressions ON impressions.id=responses.impression "
            "WHERE impressions.generation=? GROUP BY responses.event", (generation,)):
        if event not in receipts:
            raise _invalid(generation)
        receipts[event] = rows
        impressions[event] = responders
    if {event: count for event, count in receipts.items() if count} \
            != _counter_totals(db, "receipt_counts", generation):
        raise _invalid(generation)
    if {event: count for event, count in impressions.items() if count} \
            != _counter_totals(db, "event_impression_counts", generation):
        raise _invalid(generation)
    raw_items = db.execute(
        "SELECT COUNT(*) FROM item_counts WHERE generation=?", (generation,)).fetchone()[0]
    if raw_items != counters["distinct_items"]:
        raise _invalid(generation)
    return {"generation": generation, "impressions": counters["impressions"],
            "nonempty_impressions": counters["nonempty"], "exposures": counters["exposures"],
            "distinct_exposed_items": counters["distinct_items"],
            "events": receipts,
            "event_impressions": impressions}


def _summarize(db, release):
    counters = _counters(db, release["generation"])
    denominator = counters["nonempty_impressions"]
    rates, ratios = {}, {}
    for event in EVENTS:
        rates[event], ratios[event] = _ratio(counters["event_impressions"][event], denominator)
    empty_rate, empty_ratio = _ratio(counters["impressions"] - denominator, counters["impressions"])
    receipts = counters["events"]
    return {
        "generation": counters["generation"],
        "impressions": counters["impressions"],
        # Sparse for backward compatibility; the explicit receipt counters below make
        # each version's rejected volume (including a zero) unambiguous.
        "events": {event: count for event, count in receipts.items() if count},
        "receipt_counts": {event: receipts[event] for event in EVENTS},
        "event_impression_counts": {event: counters["event_impressions"][event] for event in EVENTS},
        "rejected_receipts": receipts["rejected"],
        "rejected_impressions": counters["event_impressions"]["rejected"],
        "exposures": counters["exposures"],
        "nonempty_impressions": denominator,
        "distinct_exposed_items": counters["distinct_exposed_items"],
        "event_impression_rates": rates,
        "event_impression_ratios": ratios,
        "empty_result_rate": empty_rate,
        "empty_result_ratio": empty_ratio,
        "completion_rate": rates["completed"],
        "completion_ratio": ratios["completed"],
    }


def _delta(current, previous):
    rates, ratios = {}, {}
    for event in EVENTS:
        new = _exact(current["event_impression_counts"][event], current["nonempty_impressions"])
        old = _exact(previous["event_impression_counts"][event], previous["nonempty_impressions"])
        difference = new - old if new is not None and old is not None else None
        rates[event] = float(difference) if difference is not None else None
        ratios[event] = _exact_json(difference)
    empty_new = _exact(current["impressions"] - current["nonempty_impressions"], current["impressions"])
    empty_old = _exact(previous["impressions"] - previous["nonempty_impressions"], previous["impressions"])
    empty = empty_new - empty_old if empty_new is not None and empty_old is not None else None
    receipts = {event: current["receipt_counts"][event] - previous["receipt_counts"][event]
                for event in EVENTS}
    return {
        "impressions": current["impressions"] - previous["impressions"],
        "nonempty_impressions":
            current["nonempty_impressions"] - previous["nonempty_impressions"],
        "exposures": current["exposures"] - previous["exposures"],
        # Dense, including zeros, so every version's rejected volume is stated explicitly.
        "events": dict(receipts),
        "receipt_counts": receipts,
        "event_impression_counts": {
            event: current["event_impression_counts"][event] - previous["event_impression_counts"][event]
            for event in EVENTS},
        "rejected_receipts": receipts["rejected"],
        "rejected_impressions": (current["event_impression_counts"]["rejected"]
                                 - previous["event_impression_counts"]["rejected"]),
        "event_impression_rates": rates,
        "event_impression_ratios": ratios,
        "empty_result_rate": float(empty) if empty is not None else None,
        "empty_result_ratio": _exact_json(empty),
        "completion_rate": rates["completed"],
        "completion_ratio": ratios["completed"],
    }


def measurements(db, generation):
    release = releases.get_release(db, generation)
    current = _summarize(db, release)
    parent = release["parent"]
    previous = _summarize(db, releases.get_release(db, parent)) if parent is not None else None
    return {**current, "previous": previous,
            "delta": _delta(current, previous) if previous is not None else None}
