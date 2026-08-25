"""
Adding dated entries, and asking what the situation is.

THE ONE RULE: nothing here ever changes an existing entry. New
information means a new dated entry that notes which earlier one it
replaces. So:

    "What is the situation now?"   ->  current_state()
    "How has this changed?"        ->  history()

The first is a question we ask, not a value stored anywhere. That is
what gives us the full history for free, and it is why nobody can
accidentally destroy last quarter's figure while correcting this
quarter's.

The database refuses to change an entry regardless of what any code
says, so this holds even if something here were wrong.
"""

import datetime
import json


class CannotCompare(Exception):
    """Two entries are not measuring the same thing."""


def as_a_date(value):
    """Accepts a date written as text or as a real date. Returns a real date.

    Dates arrive as text from the source list, from the AI's extractions
    and from anyone typing one in, but come back from the database as
    real dates. Comparing the two forms directly fails, so everything
    that compares dates passes them through here first.
    """
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value).strip())


def add_entry(
    conn,
    feature_id: int,
    as_of,
    country_id=None,
    summary_text: str = "",
    values: dict = None,
    value_number=None,
    confidence=None,
    supersedes_id=None,
    change_kind: str = "first",
    decision_record: dict = None,
    general_entry_id=None,
    created_by: str = "pipeline",
    document_ids=None,
    silo_ids=None,
) -> int:
    """Records one dated observation. Returns its id.

    `country_id` left empty means this is a general fact belonging to no
    single country -- an advance in chip manufacturing, say.

    `supersedes_id` is the earlier entry this one replaces. Leave it
    empty for a first observation.
    """
    row = conn.execute(
        """
        INSERT INTO entries (
            country_id, feature_id, as_of, summary_text, values, value_number,
            confidence, supersedes_id, change_kind, decision_record,
            general_entry_id, created_by
        ) VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s
        ) RETURNING id
        """,
        (
            country_id,
            feature_id,
            as_of,
            summary_text,
            json.dumps(values or {}),
            value_number,
            confidence,
            supersedes_id,
            change_kind,
            json.dumps(decision_record) if decision_record else None,
            general_entry_id,
            created_by,
        ),
    ).fetchone()
    entry_id = row[0]

    for document_id in document_ids or []:
        # These are the documents the entry was BUILT from, so they are
        # what any summary was written from too. Attaching them is not a
        # later arrival that could make a summary out of date, so the
        # staleness check is skipped -- otherwise every entry would be
        # born already flagged for rewriting.
        cite_document(conn, entry_id, document_id, check_staleness=False)

    for silo_id in silo_ids or []:
        conn.execute(
            "INSERT INTO entry_silos (entry_id, silo_id, assigned_by) "
            "VALUES (%s, %s, 'model') ON CONFLICT DO NOTHING",
            (entry_id, silo_id),
        )

    return entry_id


def cite_document(
    conn, entry_id: int, document_id: int, check_staleness: bool = True
) -> bool:
    """Records that an entry rests on a document.

    Returns True when this changed which three sources are the entry's
    best ones -- which also means the summary should be rewritten, and
    the entry is flagged for that.

    `check_staleness` is switched off when attaching the documents an
    entry was originally built from. See add_entry().

    WHY THIS IS CHECKED EVERY TIME rather than settled once at the start:
    a more trustworthy source often turns up weeks later for something we
    already have. If the top three were fixed when the entry was written,
    that better source would sit there unused. Instead the ranking is a
    live question, and this flag is how the summary catches up.
    """
    before = _top_source_ids(conn, entry_id)

    conn.execute(
        "INSERT INTO entry_sources (entry_id, document_id) VALUES (%s, %s) "
        "ON CONFLICT DO NOTHING",
        (entry_id, document_id),
    )

    after = _top_source_ids(conn, entry_id)

    if not check_staleness:
        return after != before

    # Only worth flagging if there is actually a summary to rewrite.
    # An entry still being assembled has no summary yet, so its sources
    # changing is just it being assembled -- not something going out of
    # date.
    has_a_summary = conn.execute(
        "SELECT summary_text IS NOT NULL AND summary_text <> '' "
        "  FROM entries WHERE id = %s",
        (entry_id,),
    ).fetchone()[0]

    if has_a_summary and before and after != before:
        # Allowed even though entries are otherwise unchangeable: this
        # flag is explicitly one of the two fields the database lets
        # through, because it is a note about the entry rather than a
        # change to what the entry says.
        conn.execute(
            "UPDATE entries SET summary_stale = true WHERE id = %s", (entry_id,)
        )
        return True
    return False


def _top_source_ids(conn, entry_id: int) -> list:
    return [
        row[0]
        for row in conn.execute(
            "SELECT document_id FROM entry_top_sources "
            "WHERE entry_id = %s ORDER BY position",
            (entry_id,),
        )
    ]


def top_sources(conn, entry_id: int) -> list:
    """The three most trustworthy sources behind an entry, best first.

    Worked out fresh each time from the sources' current ratings, so
    re-rating a source is immediately reflected everywhere.
    """
    return conn.execute(
        """
        SELECT position, source_name, reliability_rank, origin_ref, published_at
          FROM entry_top_sources
         WHERE entry_id = %s
         ORDER BY position
        """,
        (entry_id,),
    ).fetchall()


def current_state(conn, country_id, feature_id):
    """The latest thing we know about one feature for one country.

    Withdrawn entries are skipped: withdrawing something means we no
    longer stand behind it, so it should not be the answer to "what is
    the situation now". It stays in the history, which is where a
    withdrawal belongs.
    """
    return conn.execute(
        """
        SELECT id, as_of, summary_text, values, value_number, confidence,
               change_kind, supersedes_id, summary_stale
          FROM entries
         WHERE feature_id = %s
           AND country_id IS NOT DISTINCT FROM %s
           AND retracted_at IS NULL
         ORDER BY as_of DESC, id DESC
         LIMIT 1
        """,
        (feature_id, country_id),
    ).fetchone()


def current_state_for_country(conn, country_id: int, silo_id=None) -> list:
    """The latest known value of every feature for one country.

    One row per feature, newest first. Optionally limited to a single
    category.

    The heavy lifting is done by the database rather than by fetching
    everything and sorting it here, because this is the query the
    dashboard will lean on hardest.
    """
    conditions = ["entries.country_id = %(country)s", "entries.retracted_at IS NULL"]
    values = {"country": country_id}
    if silo_id is not None:
        conditions.append("features.silo_id = %(silo)s")
        values["silo"] = silo_id

    return conn.execute(
        f"""
        SELECT DISTINCT ON (entries.feature_id)
               features.name  AS feature,
               features.unit,
               silos.name     AS category,
               entries.id,
               entries.as_of,
               entries.summary_text,
               entries.value_number,
               entries.confidence,
               entries.change_kind,
               entries.summary_stale
          FROM entries
          JOIN features ON features.id = entries.feature_id
          JOIN silos    ON silos.id    = features.silo_id
         WHERE {" AND ".join(conditions)}
         ORDER BY entries.feature_id, entries.as_of DESC, entries.id DESC
        """,
        values,
    ).fetchall()


def history(conn, country_id, feature_id) -> list:
    """Everything we have ever recorded about one feature, oldest first.

    Withdrawn entries ARE included, and marked as withdrawn. A
    withdrawal is part of the record: "we said this in March and took it
    back in June" is exactly the kind of thing a history is for.
    """
    return conn.execute(
        """
        SELECT id, as_of, summary_text, value_number, confidence, change_kind,
               supersedes_id, created_at, retracted_at, retracted_reason
          FROM entries
         WHERE feature_id = %s
           AND country_id IS NOT DISTINCT FROM %s
         ORDER BY as_of ASC, id ASC
        """,
        (feature_id, country_id),
    ).fetchall()


def chain_back_from(conn, entry_id: int) -> list:
    """Follows an entry back through everything it replaced.

    Returns newest first, ending at the first thing we ever recorded.
    Answers "how did we get to this number", which is a different
    question from "what happened in this period" -- an entry can
    supersede one from long before its immediate predecessor.
    """
    return conn.execute(
        """
        WITH RECURSIVE back_through AS (
            SELECT id, as_of, summary_text, value_number, change_kind,
                   supersedes_id, 0 AS steps_back
              FROM entries WHERE id = %s
            UNION ALL
            SELECT earlier.id, earlier.as_of, earlier.summary_text,
                   earlier.value_number, earlier.change_kind,
                   earlier.supersedes_id, back_through.steps_back + 1
              FROM entries earlier
              JOIN back_through ON back_through.supersedes_id = earlier.id
        )
        SELECT id, as_of, summary_text, value_number, change_kind, steps_back
          FROM back_through
         ORDER BY steps_back
        """,
        (entry_id,),
    ).fetchall()


def withdraw_entry(conn, entry_id: int, reason: str) -> None:
    """Marks an entry as no longer something we stand behind.

    The entry stays exactly where it is. This is the only change the
    database permits after the fact, and even then nothing is erased --
    withdrawing is itself a recorded event.
    """
    conn.execute(
        "UPDATE entries SET retracted_at = now(), retracted_reason = %s "
        "WHERE id = %s AND retracted_at IS NULL",
        (reason, entry_id),
    )


# ---------------------------------------------------------------------------
# Telling a real change from the same story told twice
# ---------------------------------------------------------------------------

def classify_against_current(
    conn, country_id, feature_id, as_of, value_number=None
) -> dict:
    """Works out whether new information is a change, a repeat, or a first.

    This is the check that stops a genuine change being thrown away as a
    duplicate. Two sources reporting the same warhead count are a repeat.
    The same source reporting a DIFFERENT count three months later is not
    a repeat, it is the thing we are actually here to track.

    Text similarity alone cannot tell these apart -- both read almost
    identically. So when a feature declares that it holds a number, we
    compare the numbers.

    Returns what kind of entry this should be, which earlier entry it
    replaces, and why -- the "why" being recorded rather than discarded
    so a surprising call can be explained later.
    """
    latest = current_state(conn, country_id, feature_id)

    if latest is None:
        return {
            "change_kind": "first",
            "supersedes_id": None,
            "reason": "Nothing recorded for this feature yet.",
        }

    latest_id = latest[0]
    latest_as_of = as_a_date(latest[1])
    latest_number = latest[4]
    as_of = as_a_date(as_of)

    if as_of <= latest_as_of:
        # Not newer than what we already have. Worth keeping for the
        # extra citation, but it does not replace anything.
        return {
            "change_kind": "restatement",
            "supersedes_id": None,
            "reason": (
                f"Describes {as_of}, which is not newer than what we already "
                f"have ({latest_as_of})."
            ),
        }

    feature_holds_a_number = conn.execute(
        "SELECT value_type <> 'text' FROM features WHERE id = %s", (feature_id,)
    ).fetchone()[0]

    if not feature_holds_a_number:
        # No number to compare, so we cannot tell a restatement from a
        # real change here. It is passed on as an update, and the
        # duplicate check on the text decides. Saying "update" is the
        # safe direction: keeping something that turns out to be a
        # repeat costs a row, while discarding a real change loses
        # information permanently.
        return {
            "change_kind": "update",
            "supersedes_id": latest_id,
            "reason": "This feature holds text, so the wording decides.",
        }

    if value_number is None or latest_number is None:
        return {
            "change_kind": "update",
            "supersedes_id": latest_id,
            "reason": "One of the two has no number recorded, so no comparison "
                      "was possible.",
        }

    if float(value_number) == float(latest_number):
        return {
            "change_kind": "restatement",
            "supersedes_id": None,
            "reason": (
                f"Same value ({value_number}) as the entry from "
                f"{latest_as_of}. Newer date, but nothing changed."
            ),
        }

    return {
        "change_kind": "update",
        "supersedes_id": latest_id,
        "reason": (
            f"Value moved from {latest_number} ({latest_as_of}) to "
            f"{value_number} ({as_of})."
        ),
    }
