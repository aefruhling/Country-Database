"""
Checks the rules about entries never changing, and the history queries.

These are the tests that matter most. If any of them fails, the database
is no longer a reliable record of what we knew and when.
"""

import psycopg
import pytest

from db import history


def test_an_existing_entry_cannot_be_changed(conn, a_country, a_feature):
    """The whole point of the design. Refused by the database itself."""
    entry_id = history.add_entry(
        conn, a_feature, "2026-03-01", a_country,
        summary_text="First observation.", value_number=100,
    )

    # Wrapped so the refusal rolls back cleanly and the rest of the test
    # can carry on -- a refused statement otherwise leaves the whole
    # conversation with the database unusable.
    with pytest.raises(psycopg.errors.RaiseException) as refused:
        with conn.transaction():
            conn.execute(
                "UPDATE entries SET summary_text = 'quietly rewritten' "
                "WHERE id = %s",
                (entry_id,),
            )

    # The message has to tell the reader what to do instead, not just say no.
    assert "never changed" in str(refused.value)
    assert "supersedes_id" in str(refused.value)

    # And the original wording is still there.
    assert conn.execute(
        "SELECT summary_text FROM entries WHERE id = %s", (entry_id,)
    ).fetchone()[0] == "First observation."


def test_an_entry_can_be_withdrawn_without_changing_what_it_says(
    conn, a_country, a_feature
):
    """Withdrawing is the one permitted change, and it erases nothing."""
    entry_id = history.add_entry(
        conn, a_feature, "2026-03-01", a_country, summary_text="Original wording."
    )

    history.withdraw_entry(conn, entry_id, "later found to be wrong")

    row = conn.execute(
        "SELECT summary_text, retracted_at, retracted_reason FROM entries "
        " WHERE id = %s",
        (entry_id,),
    ).fetchone()
    assert row[0] == "Original wording."          # untouched
    assert row[1] is not None                      # marked as withdrawn
    assert row[2] == "later found to be wrong"     # with a reason


def test_current_state_returns_only_the_latest(conn, a_country, a_feature):
    first = history.add_entry(
        conn, a_feature, "2026-01-01", a_country, value_number=100
    )
    second = history.add_entry(
        conn, a_feature, "2026-02-01", a_country, value_number=150,
        supersedes_id=first, change_kind="update",
    )
    third = history.add_entry(
        conn, a_feature, "2026-03-01", a_country, value_number=190,
        supersedes_id=second, change_kind="update",
    )

    now = history.current_state(conn, a_country, a_feature)
    assert now[0] == third
    assert float(now[4]) == 190

    everything = history.history(conn, a_country, a_feature)
    assert len(everything) == 3
    assert [float(row[3]) for row in everything] == [100, 150, 190]


def test_the_chain_of_replacements_can_be_walked(conn, a_country, a_feature):
    first = history.add_entry(conn, a_feature, "2026-01-01", a_country, value_number=100)
    second = history.add_entry(
        conn, a_feature, "2026-02-01", a_country, value_number=150,
        supersedes_id=first,
    )
    third = history.add_entry(
        conn, a_feature, "2026-03-01", a_country, value_number=190,
        supersedes_id=second,
    )

    chain = history.chain_back_from(conn, third)
    assert [row[0] for row in chain] == [third, second, first]
    assert [row[5] for row in chain] == [0, 1, 2]   # steps back


def test_a_withdrawn_entry_is_not_the_current_state_but_stays_in_history(
    conn, a_country, a_feature
):
    older = history.add_entry(
        conn, a_feature, "2026-01-01", a_country, value_number=100
    )
    newer = history.add_entry(
        conn, a_feature, "2026-02-01", a_country, value_number=150,
        supersedes_id=older,
    )

    history.withdraw_entry(conn, newer, "misread the source")

    # We no longer stand behind it, so it is not the answer to
    # "what is the situation now".
    assert history.current_state(conn, a_country, a_feature)[0] == older
    # But taking something back is itself part of the record.
    assert len(history.history(conn, a_country, a_feature)) == 2


# ---------------------------------------------------------------------------
# Facts that belong to no single country
# ---------------------------------------------------------------------------

def test_a_country_entry_can_point_at_a_general_fact(conn, a_country, a_feature):
    general = history.add_entry(
        conn, a_feature, "2026-01-01", country_id=None,
        summary_text="Chip manufacturing reached a new smallest size.",
    )
    specific = history.add_entry(
        conn, a_feature, "2026-02-01", a_country,
        summary_text="Domestic production reached that size.",
        general_entry_id=general,
    )
    assert specific is not None


def test_a_country_entry_cannot_be_used_as_a_general_fact(conn, a_country, a_feature):
    """Otherwise one country's finding would silently stand in for everyone."""
    belongs_to_china = history.add_entry(
        conn, a_feature, "2026-01-01", a_country, summary_text="A Chinese finding."
    )

    with pytest.raises(psycopg.errors.RaiseException) as refused:
        with conn.transaction():
            history.add_entry(
                conn, a_feature, "2026-02-01", a_country,
                general_entry_id=belongs_to_china,
            )
    assert "belongs to a country" in str(refused.value)


# ---------------------------------------------------------------------------
# Telling a real change from the same story twice
# ---------------------------------------------------------------------------

def test_the_same_number_reported_again_is_not_a_change(conn, a_country, a_feature):
    history.add_entry(conn, a_feature, "2026-01-01", a_country, value_number=100)

    verdict = history.classify_against_current(
        conn, a_country, a_feature, "2026-02-01", value_number=100
    )
    assert verdict["change_kind"] == "restatement"
    assert verdict["supersedes_id"] is None
    assert "nothing changed" in verdict["reason"]


def test_a_different_number_later_is_a_real_change(conn, a_country, a_feature):
    """The case the whole project exists for. Must not be discarded."""
    first = history.add_entry(
        conn, a_feature, "2026-03-01", a_country, value_number=1700000
    )

    verdict = history.classify_against_current(
        conn, a_country, a_feature, "2026-06-01", value_number=1900000
    )
    assert verdict["change_kind"] == "update"
    assert verdict["supersedes_id"] == first
    assert "1700000" in verdict["reason"] and "1900000" in verdict["reason"]


def test_nothing_recorded_yet_is_a_first_observation(conn, a_country, a_feature):
    verdict = history.classify_against_current(
        conn, a_country, a_feature, "2026-01-01", value_number=100
    )
    assert verdict["change_kind"] == "first"


def test_older_information_does_not_replace_newer(conn, a_country, a_feature):
    history.add_entry(conn, a_feature, "2026-06-01", a_country, value_number=190)

    verdict = history.classify_against_current(
        conn, a_country, a_feature, "2026-01-01", value_number=100
    )
    assert verdict["change_kind"] == "restatement"
    assert verdict["supersedes_id"] is None


# ---------------------------------------------------------------------------
# Citations
# ---------------------------------------------------------------------------

def _add_source(conn, slug, rank):
    return conn.execute(
        "INSERT INTO sources (slug, name, url, reliability_rank) "
        "VALUES (%s, %s, 'https://example.org/', %s) RETURNING id",
        (slug, slug.title(), rank),
    ).fetchone()[0]


def _add_document(conn, source_id, ref, text):
    return conn.execute(
        """
        INSERT INTO documents (source_id, origin_ref, original_text, content_hash)
             VALUES (%s, %s, %s, md5(%s)) RETURNING id
        """,
        (source_id, ref, text, text),
    ).fetchone()[0]


def test_only_the_three_most_trusted_sources_are_cited(conn, a_country, a_feature):
    entry_id = history.add_entry(conn, a_feature, "2026-01-01", a_country)

    for rank in (2, 3, 4, 5):
        source_id = _add_source(conn, f"source-{rank}", rank)
        document_id = _add_document(conn, source_id, f"page-{rank}", f"text {rank}")
        history.cite_document(conn, entry_id, document_id)

    cited = history.top_sources(conn, entry_id)
    assert len(cited) == 3
    assert [row[2] for row in cited] == [2, 3, 4]   # best three by trust


def test_a_better_source_arriving_later_changes_the_citations(
    conn, a_country, a_feature
):
    """Nothing is locked in when the entry is first written."""
    # Built from three middling sources, with a summary written from them.
    original_documents = []
    for rank in (3, 4, 5):
        source_id = _add_source(conn, f"source-{rank}", rank)
        original_documents.append(
            _add_document(conn, source_id, f"p{rank}", f"t{rank}")
        )

    entry_id = history.add_entry(
        conn, a_feature, "2026-01-01", a_country,
        summary_text="A summary written from the sources available at the time.",
        document_ids=original_documents,
    )

    assert [row[2] for row in history.top_sources(conn, entry_id)] == [3, 4, 5]
    assert conn.execute(
        "SELECT summary_stale FROM entries WHERE id = %s", (entry_id,)
    ).fetchone()[0] is False

    # An official source turns up weeks later.
    official = _add_source(conn, "official", 1)
    changed = history.cite_document(
        conn, entry_id, _add_document(conn, official, "official-doc", "official text")
    )

    assert changed is True
    assert [row[2] for row in history.top_sources(conn, entry_id)] == [1, 3, 4]
    # And the summary is flagged, because it was written without this source.
    assert conn.execute(
        "SELECT summary_stale FROM entries WHERE id = %s", (entry_id,)
    ).fetchone()[0] is True


def test_re_rating_a_source_changes_citations_with_no_other_work(
    conn, a_country, a_feature
):
    """The ranking is a question we ask, not a list we saved."""
    entry_id = history.add_entry(conn, a_feature, "2026-01-01", a_country)

    ids = {}
    for rank in (2, 3, 4, 5):
        ids[rank] = _add_source(conn, f"source-{rank}", rank)
        history.cite_document(
            conn, entry_id, _add_document(conn, ids[rank], f"p{rank}", f"t{rank}")
        )

    assert [row[2] for row in history.top_sources(conn, entry_id)] == [2, 3, 4]

    # Someone decides the source we rated 5 is actually authoritative.
    conn.execute(
        "UPDATE sources SET reliability_rank = 1 WHERE id = %s", (ids[5],)
    )

    assert [row[2] for row in history.top_sources(conn, entry_id)] == [1, 2, 3]


def test_the_situation_now_for_a_whole_country(conn, a_country, a_feature):
    history.add_entry(conn, a_feature, "2026-01-01", a_country, value_number=100)
    history.add_entry(conn, a_feature, "2026-03-01", a_country, value_number=190)

    rows = history.current_state_for_country(conn, a_country)
    assert len(rows) == 1                  # one row per thing tracked
    assert float(rows[0][6]) == 190        # and it is the latest
