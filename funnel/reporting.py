"""
Recording not just what was decided, but how close the call was.

This is the single most valuable thing taken from the skills-dashboard
project, and it is taken almost unchanged.

WHY IT MATTERS
"Yes, this belongs in the military category" tells you nothing about
whether it scraped in by a hair or sailed past. Those two need completely
different treatment: one should be double-checked, the other should not
waste anyone's time. Without recording the distance, they look identical.

So every decision here carries:

    what was compared        which measurement actually decided it
    what it was measured against    the cut-off
    how far over or under    positive means cleared, negative means missed
    was it a near-miss       small margins are not decisions to build on

The near-misses are the whole point. They are what gets a second opinion
from the more expensive checker or from a person, instead of being
settled silently by a rounding error.

A SECOND THING WORTH KNOWING
When a decision rests on something somebody established -- a person
confirmed it, or the AI checked and reported back -- there is NO margin,
and this records nothing rather than inventing a number. A confirmed fact
did not come within 0.03 of anything. Putting a made-up distance in the
one field people use to judge reliability would be worse than leaving it
empty, and it would let a fact be labelled a near-miss for a reason that
does not exist.
"""

import config


def compare(name: str, measured, cutoff) -> dict:
    """One comparison, carrying the distance that decided it."""
    measured_value = 0.0 if measured is None else float(measured)
    cutoff_value = float(cutoff)
    return {
        "name": name,
        "measured": measured_value,
        "cutoff": cutoff_value,
        "margin": measured_value - cutoff_value,
        "cleared": measured_value >= cutoff_value,
    }


def established_fact(name: str, was_established: bool) -> dict:
    """Something somebody confirmed, rather than something measured.

    Carries no margin at all, on purpose -- see the note at the top of
    this file. There is no cut-off it came close to.
    """
    return {
        "name": name,
        "measured": bool(was_established),
        "cutoff": None,
        "margin": None,
        "cleared": bool(was_established),
    }


def best_of(comparisons: list) -> dict:
    """The comparison that decides an "either of these will do".

    Returns the one with the largest margin, whether or not anything
    cleared. If something did clear, this is the one that won by the
    most, which is the honest thing to report. If nothing cleared, it is
    the one that came closest -- which is exactly what the near-miss
    check needs to know about.
    """
    return max(comparisons, key=lambda c: c["margin"])


def binding_one(comparisons: list) -> dict:
    """The comparison that decides an "all of these must hold".

    Returns the one with the SMALLEST margin, because a set of
    requirements is only as satisfied as its weakest one. Reporting the
    comfortable one instead would hide the fact that the decision hangs
    by a thread somewhere else.
    """
    return min(comparisons, key=lambda c: c["margin"])


def record(outcome: str, comparison: dict, extra: dict = None) -> dict:
    """Turns a comparison into the decision record we save.

    The shape this returns is what goes into the `decisions` table and
    into an entry's decision_record.
    """
    if comparison["margin"] is None:
        # An established fact. Never labelled a near-miss: there is no
        # threshold it came close to, and "somebody checked this" is
        # genuinely high confidence rather than flatteringly so.
        result = {
            "outcome": outcome,
            "deciding_metric": comparison["name"],
            "measured_value": None,
            "cutoff": None,
            "margin": None,
            "near_miss": False,
            "confidence_label": "confirmed",
        }
        if extra:
            result.update(extra)
        return result

    # Judged on the ROUNDED margin, which is also the one we show.
    #
    # This looks like a detail and is not. Comparing the raw number
    # instead puts a decision sitting exactly on the boundary outside it:
    # 0.28 + 0.03 - 0.28 works out to 0.030000000000000027 on a computer,
    # which is larger than 0.03, so a decision whose displayed margin
    # reads exactly 0.0300 would be labelled confident. The
    # skills-dashboard project found this and fixed it; we inherit the
    # fix rather than the bug.
    margin = round(comparison["margin"], 4)
    near_miss = abs(margin) <= config.NEAR_MISS_MARGIN

    result = {
        "outcome": outcome,
        "deciding_metric": comparison["name"],
        "measured_value": round(comparison["measured"], 4),
        "cutoff": round(comparison["cutoff"], 4),
        "margin": margin,
        "near_miss": near_miss,
        "confidence_label": "near-miss" if near_miss else "clear",
    }
    if extra:
        result.update(extra)
    return result


def in_plain_words(decision: dict) -> str:
    """Explains a decision in a sentence, for anyone reading a report."""
    metric = decision.get("deciding_metric", "something")
    margin = decision.get("margin")

    if margin is None:
        return (
            f"Decided by {metric}, which somebody established rather than "
            f"measured. No cut-off was involved."
        )

    cutoff = decision.get("cutoff")
    measured = decision.get("measured_value")
    direction = "cleared" if margin >= 0 else "missed"
    closeness = (
        " That is close enough to the line that it should not be relied on "
        "by itself."
        if decision.get("near_miss")
        else ""
    )
    return (
        f"Decided by {metric}: measured {measured}, needed {cutoff}, so it "
        f"{direction} by {abs(margin):.4f}.{closeness}"
    )


def save_decision(
    conn,
    subject_kind: str,
    subject_id: int,
    tier: int,
    decision: dict,
    silo_id=None,
    model_version=None,
) -> int:
    """Writes a decision to the database so it can be looked at later.

    Every automated call goes through here. The point is that when
    somebody asks "why is this filed under technology", there is a real
    answer rather than a shrug.
    """
    import json

    return conn.execute(
        """
        INSERT INTO decisions (
            subject_kind, subject_id, tier, silo_id, outcome,
            deciding_metric, measured_value, cutoff, margin,
            near_miss, confidence_label, model_version, full_record
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s
        ) RETURNING id
        """,
        (
            subject_kind,
            subject_id,
            tier,
            silo_id,
            decision["outcome"],
            decision.get("deciding_metric"),
            decision.get("measured_value"),
            decision.get("cutoff"),
            decision.get("margin"),
            decision.get("near_miss", False),
            decision.get("confidence_label"),
            model_version,
            json.dumps(decision),
        ),
    ).fetchone()[0]


def save_match_score(
    conn,
    subject_kind: str,
    subject_id: int,
    silo_id: int,
    tier: int,
    measured_score,
    confirmed_adjustment: float = 0.0,
    adjustment_reason: str = None,
    model_version: str = None,
) -> None:
    """Records a category match score, keeping the two halves apart.

    `measured_score` is what the model measured and nothing else.
    `confirmed_adjustment` is what a person or the AI added after
    checking something. They are stored in separate columns and combined
    into a third.

    This is not bookkeeping fussiness. Once the two are added together
    into one number, nothing can ever tell them apart again -- and every
    later re-check inherits the confusion, because it cannot tell which
    part of the number it is allowed to recalculate. The skills-dashboard
    project kept them apart for exactly this reason and left a long note
    saying why.
    """
    base = 0.0 if measured_score is None else float(measured_score)
    adjustment = float(confirmed_adjustment or 0.0)

    conn.execute(
        """
        INSERT INTO silo_match_scores (
            subject_kind, subject_id, silo_id, tier,
            measured_score, confirmed_adjustment, adjustment_reason,
            final_score, model_version
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (subject_kind, subject_id, silo_id, tier) DO UPDATE
            SET measured_score = EXCLUDED.measured_score,
                confirmed_adjustment = EXCLUDED.confirmed_adjustment,
                adjustment_reason = EXCLUDED.adjustment_reason,
                final_score = EXCLUDED.final_score,
                model_version = EXCLUDED.model_version,
                computed_at = now()
        """,
        (
            subject_kind,
            subject_id,
            silo_id,
            tier,
            round(base, 4),
            round(adjustment, 4),
            adjustment_reason,
            round(base + adjustment, 4),
            model_version,
        ),
    )


def measured_part_of(scores: dict):
    """The model's own measurement, out of a stored score record.

    Anything comparing scores across time has to read them through here.
    Comparing a score that includes a confirmed adjustment against one
    that does not reports a change that never happened -- which is
    precisely the trap the separate columns exist to avoid, and it is
    still possible to fall into it by reading the wrong column.
    """
    if scores.get("measured_score") is not None:
        return scores["measured_score"]
    return scores.get("final_score")
