"""
Checks the database setup itself: that it can be run twice, that
fingerprints survive a round trip, and that rewording a category
description does what it should.
"""

import numpy as np
import pytest

import config
from db import fingerprints
from db.connection import hide_password
from db.schema import set_up_database


def test_setting_up_twice_changes_nothing_the_second_time(conn):
    """Running the setup again must be harmless -- it is how updates land."""
    assert set_up_database(verbose=False) == 0


def test_the_fingerprint_add_on_is_switched_on(conn):
    row = conn.execute(
        "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
    ).fetchone()
    assert row is not None, "the pgvector add-on is not installed"


def test_a_password_is_never_printed(conn):
    hidden = hide_password("postgresql://someone:hunter2@host:5433/country_db")
    assert "hunter2" not in hidden
    assert "someone" not in hidden
    assert "host:5433/country_db" in hidden


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------

def _a_fingerprint(seed: int = 0) -> np.ndarray:
    generator = np.random.default_rng(seed)
    raw = generator.standard_normal(config.FINGERPRINT_SIZE).astype(np.float32)
    return raw / np.linalg.norm(raw)


def test_a_fingerprint_survives_being_saved_and_read_back(conn, a_source):
    original = _a_fingerprint(1)

    document_id = conn.execute(
        """
        INSERT INTO documents (source_id, origin_ref, original_text, content_hash)
             VALUES (%s, 'a', 'some text', 'hash-a') RETURNING id
        """,
        (a_source,),
    ).fetchone()[0]

    fingerprints.save_document_fingerprint(conn, document_id, original)

    stored = conn.execute(
        "SELECT fingerprint, fingerprint_version FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone()

    read_back = fingerprints.from_storage(stored[0])
    assert np.allclose(read_back, original, atol=1e-6)
    assert stored[1] == config.FAST_READER_VERSION


def test_a_wrongly_sized_fingerprint_is_refused(conn):
    """It would not be slightly wrong, it would be meaningless."""
    with pytest.raises(fingerprints.FingerprintWrongSize):
        fingerprints.to_storage(np.zeros(10, dtype=np.float32))


def test_an_unusable_stored_value_reads_back_as_nothing(conn):
    """Not as zeros, which would look like a real but unmatching fingerprint."""
    assert fingerprints.from_storage(None) is None
    assert fingerprints.from_storage([1.0, 2.0, 3.0]) is None


def test_finding_similar_documents_returns_the_closest_first(conn, a_source):
    naval = _a_fingerprint(1)
    almost_naval = naval + 0.05 * _a_fingerprint(2)
    almost_naval = almost_naval / np.linalg.norm(almost_naval)
    unrelated = _a_fingerprint(99)

    ids = {}
    for label, fingerprint in [
        ("naval", naval), ("almost", almost_naval), ("unrelated", unrelated)
    ]:
        ids[label] = conn.execute(
            """
            INSERT INTO documents (source_id, origin_ref, original_text,
                                   content_hash)
                 VALUES (%s, %s, 'text', %s) RETURNING id
            """,
            (a_source, label, f"hash-{label}"),
        ).fetchone()[0]
        fingerprints.save_document_fingerprint(conn, ids[label], fingerprint)

    found = fingerprints.find_similar_documents(
        conn, naval, limit=5, exclude_document_id=ids["naval"]
    )

    assert found[0][0] == ids["almost"]
    assert float(found[0][3]) > float(found[1][3])


def test_a_fingerprint_from_an_older_model_counts_as_missing(conn, a_source):
    """Two model versions are two different measuring systems."""
    document_id = conn.execute(
        """
        INSERT INTO documents (source_id, origin_ref, original_text, content_hash)
             VALUES (%s, 'a', 'some text', 'hash-a') RETURNING id
        """,
        (a_source,),
    ).fetchone()[0]

    conn.execute(
        "UPDATE documents SET fingerprint = %s, fingerprint_version = %s "
        " WHERE id = %s",
        (fingerprints.to_storage(_a_fingerprint(1)), "some-older-model",
         document_id),
    )

    outstanding = [row[0] for row in fingerprints.documents_needing_fingerprints(conn)]
    assert document_id in outstanding


def test_similar_documents_from_a_different_model_are_not_compared(
    conn, a_source
):
    """Comparing across versions would produce meaningless numbers."""
    target = _a_fingerprint(1)

    document_id = conn.execute(
        """
        INSERT INTO documents (source_id, origin_ref, original_text, content_hash)
             VALUES (%s, 'old', 'text', 'hash-old') RETURNING id
        """,
        (a_source,),
    ).fetchone()[0]
    conn.execute(
        "UPDATE documents SET fingerprint = %s, fingerprint_version = 'older' "
        " WHERE id = %s",
        (fingerprints.to_storage(target), document_id),
    )

    assert fingerprints.find_similar_documents(conn, target, limit=5) == []


# ---------------------------------------------------------------------------
# Rewording a category description
# ---------------------------------------------------------------------------

def _a_category_with_a_description(conn):
    silo_id = conn.execute(
        "INSERT INTO silos (slug, name, depth, human_approved) "
        "VALUES ('naval', 'Naval', 1, true) RETURNING id"
    ).fetchone()[0]
    description_id = conn.execute(
        "INSERT INTO silo_descriptions (silo_id, description_text) "
        "VALUES (%s, 'This is about warships and submarines.') RETURNING id",
        (silo_id,),
    ).fetchone()[0]
    fingerprints.save_description_fingerprint(
        conn, description_id, _a_fingerprint(1)
    )
    return silo_id, description_id


def test_rewording_clears_the_old_fingerprint_and_queues_a_recheck(conn):
    """Otherwise things rejected under the old wording stay rejected."""
    silo_id, description_id = _a_category_with_a_description(conn)

    conn.execute(
        "UPDATE silo_descriptions SET description_text = %s WHERE id = %s",
        ("This is about warships, submarines, shipyards and fleet tonnage.",
         description_id),
    )

    row = conn.execute(
        "SELECT fingerprint, fingerprint_version FROM silo_descriptions "
        " WHERE id = %s", (description_id,)
    ).fetchone()
    assert row[0] is None
    assert row[1] is None

    queued = conn.execute(
        "SELECT count(*) FROM description_recheck_jobs "
        " WHERE silo_id = %s AND state = 'waiting'", (silo_id,)
    ).fetchone()[0]
    assert queued == 1

    # And it now shows up as work outstanding.
    waiting = [r[0] for r in fingerprints.descriptions_needing_fingerprints(conn)]
    assert description_id in waiting


def test_saving_a_description_without_changing_the_words_queues_nothing(conn):
    """Only a real change should cause work."""
    silo_id, description_id = _a_category_with_a_description(conn)

    conn.execute(
        "UPDATE silo_descriptions SET active = true WHERE id = %s",
        (description_id,),
    )

    assert conn.execute(
        "SELECT count(*) FROM description_recheck_jobs WHERE silo_id = %s",
        (silo_id,),
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT fingerprint IS NOT NULL FROM silo_descriptions WHERE id = %s",
        (description_id,),
    ).fetchone()[0] is True


# ---------------------------------------------------------------------------
# Spotting the same text twice
# ---------------------------------------------------------------------------

def test_the_same_text_reflowed_still_counts_as_the_same(conn):
    from db.queries import content_fingerprint

    one_way = content_fingerprint("The fleet grew to 1.9 million tonnes.")
    reflowed = content_fingerprint("The  fleet grew\nto 1.9 million   tonnes.")
    different = content_fingerprint("The fleet grew to 2.1 million tonnes.")

    assert one_way == reflowed
    assert one_way != different


def test_the_same_page_is_not_saved_twice(conn, a_source):
    from db.queries import save_document

    first_id, was_new = save_document(
        conn, a_source, "https://example.org/story", "Some text.",
        url="https://example.org/story",
    )
    assert was_new is True

    second_id, was_new_again = save_document(
        conn, a_source, "https://example.org/story", "Some text.",
        url="https://example.org/story",
    )
    assert was_new_again is False
    assert second_id == first_id


def test_the_same_story_from_a_second_source_is_kept_but_marked(conn):
    """A second outlet is a real extra citation, but not new information."""
    from db.queries import save_document

    first_source = conn.execute(
        "INSERT INTO sources (slug, name, reliability_rank) "
        "VALUES ('one', 'One', 2) RETURNING id"
    ).fetchone()[0]
    second_source = conn.execute(
        "INSERT INTO sources (slug, name, reliability_rank) "
        "VALUES ('two', 'Two', 3) RETURNING id"
    ).fetchone()[0]

    save_document(conn, first_source, "https://one.example/a", "Identical wire copy.")
    second_id, was_new = save_document(
        conn, second_source, "https://two.example/b", "Identical wire copy."
    )

    assert was_new is True          # kept, because it is another citation
    assert conn.execute(
        "SELECT status FROM documents WHERE id = %s", (second_id,)
    ).fetchone()[0] == "repeat"     # but flagged, so it is not re-analysed
