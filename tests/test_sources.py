"""
Checks that the source list can be edited by hand without breaking, and
that removing a source never destroys anything.
"""

import os
import textwrap

import pytest

from db.queries import source_inventory, which_sources_to_read
from scrapers import sources


def write_list(tmp_path, text: str) -> str:
    path = tmp_path / "sources.yaml"
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return str(path)


A_GOOD_LIST = """
    sources:
      - name: A Think Tank
        url: https://example.org/a
        countries: [China]
        reliability: 2
        needs_javascript: false
        active: true

      - name: A Wire Service
        url: https://example.org/b
        countries: all
        reliability: 2
        active: true
"""


# ---------------------------------------------------------------------------
# The messages people actually see
# ---------------------------------------------------------------------------

def test_a_good_list_produces_no_complaints(tmp_path):
    entries, notes = sources.read_source_list(write_list(tmp_path, A_GOOD_LIST))
    assert len(entries) == 2
    assert sources.fatal_notes(notes) == []


def test_a_misspelled_country_suggests_the_right_one(tmp_path):
    path = write_list(tmp_path, """
        sources:
          - name: Somewhere
            url: https://example.org/
            countries: [Chnia]
            reliability: 2
    """)
    _entries, notes = sources.read_source_list(path)
    message = " ".join(str(n) for n in sources.fatal_notes(notes))
    assert "Chnia" in message
    assert "Did you mean China" in message


def test_a_word_where_a_number_belongs_says_what_to_write(tmp_path):
    path = write_list(tmp_path, """
        sources:
          - name: Somewhere
            url: https://example.org/
            countries: [China]
            reliability: high
    """)
    _entries, notes = sources.read_source_list(path)
    message = " ".join(str(n) for n in sources.fatal_notes(notes))
    assert "1 to 5" in message
    # The message must say what the values MEAN, not just that it is wrong.
    assert "most trusted" in message or "official figures" in message


def test_a_missing_web_address_is_caught(tmp_path):
    path = write_list(tmp_path, """
        sources:
          - name: No Address
            countries: [China]
            reliability: 2
    """)
    _entries, notes = sources.read_source_list(path)
    assert any("no web address" in str(n) for n in sources.fatal_notes(notes))


def test_an_address_without_http_is_caught(tmp_path):
    path = write_list(tmp_path, """
        sources:
          - name: Bare Address
            url: www.example.org
            countries: [China]
            reliability: 2
    """)
    _entries, notes = sources.read_source_list(path)
    assert any("https://" in str(n) for n in sources.fatal_notes(notes))


def test_a_misspelled_setting_is_reported_not_ignored(tmp_path):
    """Silently ignoring it is the cruel option -- nothing would happen."""
    path = write_list(tmp_path, """
        sources:
          - name: Typo
            url: https://example.org/
            countries: [China]
            realibility: 2
    """)
    _entries, notes = sources.read_source_list(path)
    message = " ".join(str(n) for n in notes)
    assert "realibility" in message
    assert 'Did you mean "reliability"' in message


def test_broken_spacing_explains_itself_without_jargon(tmp_path):
    path = write_list(tmp_path, """
        sources:
          - name: Fine
            url: https://example.org/
            countries: [China]
            reliability: 2
           - name: One Space Too Far Left
             url: https://example.org/b
    """)
    with pytest.raises(sources.SourceListProblem) as problem:
        sources.read_source_list(path)

    message = str(problem.value)
    assert "spacing" in message.lower()
    assert "line" in message.lower()
    # Advice a person can act on, not just a complaint.
    assert "copy a block that already works" in message


def test_two_entries_with_the_same_name_are_caught(tmp_path):
    """Otherwise the second silently replaces the first."""
    path = write_list(tmp_path, """
        sources:
          - name: Same Name
            url: https://example.org/a
            countries: [China]
            reliability: 2
          - name: Same Name
            url: https://example.org/b
            countries: [China]
            reliability: 2
    """)
    _entries, notes = sources.read_source_list(path)
    assert any("same name" in str(n) for n in sources.fatal_notes(notes))


def test_an_unknown_country_is_a_warning_not_a_refusal(tmp_path):
    """Our list of names is not the authority on which countries exist."""
    path = write_list(tmp_path, """
        sources:
          - name: Somewhere
            url: https://example.org/
            countries: [Ruritania]
            reliability: 2
    """)
    entries, notes = sources.read_source_list(path)
    assert sources.fatal_notes(notes) == []
    assert any("double-check" in str(n) for n in sources.warnings(notes))
    assert entries[0]["countries"] == ["Ruritania"]


def test_a_country_written_without_brackets_is_accepted(tmp_path):
    """Obvious what was meant. Refusing it would be pedantry."""
    path = write_list(tmp_path, """
        sources:
          - name: Somewhere
            url: https://example.org/
            countries: China
            reliability: 2
    """)
    entries, notes = sources.read_source_list(path)
    assert sources.fatal_notes(notes) == []
    assert entries[0]["countries"] == ["China"]


def test_alternative_country_spellings_land_on_one_country(tmp_path):
    """PRC and China must not become two countries with half a history each."""
    path = write_list(tmp_path, """
        sources:
          - name: One
            url: https://example.org/a
            countries: [PRC]
            reliability: 2
          - name: Two
            url: https://example.org/b
            countries: [China]
            reliability: 2
    """)
    entries, _notes = sources.read_source_list(path)
    assert entries[0]["countries"] == entries[1]["countries"] == ["China"]


# ---------------------------------------------------------------------------
# Adding and removing, which is the whole point
# ---------------------------------------------------------------------------

def test_adding_a_source_needs_no_code_change(conn, tmp_path):
    entries, _notes = sources.read_source_list(write_list(tmp_path, A_GOOD_LIST))
    summary = sources.apply_to_database(conn, entries)

    assert summary["added"] == 2
    names = [row[1] for row in source_inventory(conn)]
    assert "A Think Tank" in names


def test_removing_a_source_hides_it_and_destroys_nothing(conn, tmp_path):
    """The rule that protects every citation we have ever written."""
    entries, _notes = sources.read_source_list(write_list(tmp_path, A_GOOD_LIST))
    sources.apply_to_database(conn, entries)

    source_id = conn.execute(
        "SELECT id FROM sources WHERE slug = 'a-think-tank'"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO documents (source_id, origin_ref, original_text, content_hash)
             VALUES (%s, 'https://example.org/a/story', 'Some text.', 'abc')
        """,
        (source_id,),
    )

    # Now take that source out of the list entirely.
    shorter = """
        sources:
          - name: A Wire Service
            url: https://example.org/b
            countries: all
            reliability: 2
            active: true
    """
    entries, _notes = sources.read_source_list(write_list(tmp_path, shorter))
    summary = sources.apply_to_database(conn, entries)

    assert summary["switched_off"] == 1

    still_there = conn.execute(
        "SELECT active FROM sources WHERE id = %s", (source_id,)
    ).fetchone()
    assert still_there is not None          # the source row survives
    assert still_there[0] is False          # but we stop reading from it

    # And crucially, the document it gave us is untouched.
    assert conn.execute(
        "SELECT count(*) FROM documents WHERE source_id = %s", (source_id,)
    ).fetchone()[0] == 1


def test_applying_the_file_does_not_wipe_the_running_record(conn, tmp_path):
    """The file cannot know these, so it has no business overwriting them."""
    entries, _notes = sources.read_source_list(write_list(tmp_path, A_GOOD_LIST))
    sources.apply_to_database(conn, entries)

    conn.execute(
        "UPDATE sources SET last_read_at = now(), documents_count = 42, "
        "       consecutive_failures = 3 WHERE slug = 'a-think-tank'"
    )

    sources.apply_to_database(conn, entries)

    row = conn.execute(
        "SELECT last_read_at, documents_count, consecutive_failures "
        "  FROM sources WHERE slug = 'a-think-tank'"
    ).fetchone()
    assert row[0] is not None
    assert row[1] == 42
    assert row[2] == 3


def test_removing_a_country_from_a_source_actually_removes_it(conn, tmp_path):
    before = """
        sources:
          - name: A Think Tank
            url: https://example.org/a
            countries: [China, Russia]
            reliability: 2
    """
    entries, _notes = sources.read_source_list(write_list(tmp_path, before))
    sources.apply_to_database(conn, entries)

    after = """
        sources:
          - name: A Think Tank
            url: https://example.org/a
            countries: [China]
            reliability: 2
    """
    entries, _notes = sources.read_source_list(write_list(tmp_path, after))
    sources.apply_to_database(conn, entries)

    codes = conn.execute(
        """
        SELECT countries.code FROM source_countries
          JOIN countries ON countries.id = source_countries.country_id
          JOIN sources ON sources.id = source_countries.source_id
         WHERE sources.slug = 'a-think-tank'
        """
    ).fetchall()
    assert [row[0] for row in codes] == ["CHN"]


# ---------------------------------------------------------------------------
# Choosing what to read
# ---------------------------------------------------------------------------

def test_the_three_kinds_of_request(conn, tmp_path):
    entries, _notes = sources.read_source_list(write_list(tmp_path, """
        sources:
          - name: China Only
            url: https://example.org/a
            countries: [China]
            reliability: 2
          - name: Russia And Iran
            url: https://example.org/b
            countries: [Russia, Iran]
            reliability: 2
          - name: Everywhere
            url: https://example.org/c
            countries: all
            reliability: 2
    """))
    sources.apply_to_database(conn, entries)

    # One country: the China source, plus the everywhere source.
    china = which_sources_to_read(conn, countries=["China"])
    assert {p["name"] for p in china} == {"China Only", "Everywhere"}

    # A combination.
    combined = which_sources_to_read(conn, countries=["Russia", "Iran"])
    assert {p["name"] for p in combined} == {"Russia And Iran", "Everywhere"}
    # One pairing per country per source, so Russia And Iran appears twice.
    assert len([p for p in combined if p["name"] == "Russia And Iran"]) == 2

    # Everything.
    everything = which_sources_to_read(conn)
    assert {p["name"] for p in everything} == {
        "China Only", "Russia And Iran", "Everywhere"
    }


def test_a_switched_off_source_is_never_selected(conn, tmp_path):
    entries, _notes = sources.read_source_list(write_list(tmp_path, """
        sources:
          - name: Switched Off
            url: https://example.org/a
            countries: [China]
            reliability: 2
            active: false
    """))
    sources.apply_to_database(conn, entries)
    assert which_sources_to_read(conn, countries=["China"]) == []


def test_a_missing_file_says_so_plainly(tmp_path):
    with pytest.raises(sources.SourceListProblem) as problem:
        sources.read_source_list(str(tmp_path / "not-here.yaml"))
    assert "no source list" in str(problem.value).lower()


# ---------------------------------------------------------------------------
# Sources we may read but may not visit automatically
# ---------------------------------------------------------------------------

BY_HAND_LIST = """
    sources:
      - name: A Blocked Institute
        url: https://example.org/research
        countries: [China]
        reliability: 2
        read_by_hand: true
        active: true
"""


def test_a_by_hand_source_is_recorded_as_such(conn, tmp_path):
    entries, notes = sources.read_source_list(write_list(tmp_path, BY_HAND_LIST))
    assert sources.fatal_notes(notes) == []
    assert entries[0]["fetch_mode"] == "by_hand"

    sources.apply_to_database(conn, entries)
    assert conn.execute(
        "SELECT fetch_mode FROM sources WHERE slug = 'a-blocked-institute'"
    ).fetchone()[0] == "by_hand"


def test_a_by_hand_source_is_never_offered_for_visiting(conn, tmp_path):
    """The question is "where are we going", and we are not going there."""
    entries, _notes = sources.read_source_list(write_list(tmp_path, BY_HAND_LIST))
    sources.apply_to_database(conn, entries)

    assert which_sources_to_read(conn, countries=["China"]) == []
    # ...but it is still findable when something genuinely wants all of them.
    assert len(which_sources_to_read(
        conn, countries=["China"], include_by_hand=True)) == 1


def test_a_by_hand_source_does_not_need_a_web_address(conn, tmp_path):
    """We are never going to visit it, so the address is only a courtesy."""
    path = write_list(tmp_path, """
        sources:
          - name: A Subscription Newsletter
            countries: [China]
            reliability: 2
            read_by_hand: true
    """)
    entries, notes = sources.read_source_list(path)
    assert sources.fatal_notes(notes) == []
    assert entries[0]["fetch_mode"] == "by_hand"


def test_an_ordinary_source_still_needs_a_web_address(tmp_path):
    path = write_list(tmp_path, """
        sources:
          - name: An Ordinary Source
            countries: [China]
            reliability: 2
    """)
    _entries, notes = sources.read_source_list(path)
    assert any("no web address" in str(n) for n in sources.fatal_notes(notes))


def test_by_hand_wins_over_needing_a_browser(tmp_path):
    """A site can be both. Not visiting it is the part that decides."""
    path = write_list(tmp_path, """
        sources:
          - name: Both At Once
            url: https://example.org/
            countries: [China]
            reliability: 2
            needs_javascript: true
            read_by_hand: true
    """)
    entries, _notes = sources.read_source_list(path)
    assert entries[0]["fetch_mode"] == "by_hand"


def test_a_report_can_be_filed_under_an_existing_source(conn, tmp_path):
    """So RAND's reports carry RAND's name and RAND's trust rating."""
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "their-report.pdf").write_bytes(b"%PDF-1.4 fake")

    import config
    original = config.PDF_UPLOAD_FOLDER
    config.PDF_UPLOAD_FOLDER = str(tmp_path / "uploads")
    try:
        entries, notes = sources.read_source_list(write_list(tmp_path, """
            sources:
              - name: A Blocked Institute
                url: https://example.org/research
                countries: [China]
                reliability: 2
                read_by_hand: true

            pdfs:
              - file: their-report.pdf
                name: Their Annual Review
                from_source: A Blocked Institute
                countries: [China]
                reliability: 2
                active: true
        """))
        assert sources.fatal_notes(notes) == []
        sources.apply_to_database(conn, entries)
    finally:
        config.PDF_UPLOAD_FOLDER = original

    # One source, not two: the report did not invent one of its own.
    assert conn.execute("SELECT count(*) FROM sources").fetchone()[0] == 1

    owner, file_name = conn.execute(
        """
        SELECT sources.name, source_uploads.file_name
          FROM source_uploads
          JOIN sources ON sources.id = source_uploads.source_id
        """
    ).fetchone()
    assert owner == "A Blocked Institute"
    assert file_name == "their-report.pdf"


def test_a_report_naming_a_source_that_does_not_exist_is_caught(tmp_path):
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "their-report.pdf").write_bytes(b"%PDF-1.4 fake")

    import config
    original = config.PDF_UPLOAD_FOLDER
    config.PDF_UPLOAD_FOLDER = str(tmp_path / "uploads")
    try:
        _entries, notes = sources.read_source_list(write_list(tmp_path, """
            sources:
              - name: A Blocked Institute
                url: https://example.org/research
                countries: [China]
                reliability: 2
                read_by_hand: true

            pdfs:
              - file: their-report.pdf
                name: Their Annual Review
                from_source: A Blocked Institoot
                countries: [China]
                reliability: 2
        """))
    finally:
        config.PDF_UPLOAD_FOLDER = original

    message = " ".join(str(n) for n in sources.fatal_notes(notes))
    assert "no source with that name" in message
    assert "Did you mean" in message
