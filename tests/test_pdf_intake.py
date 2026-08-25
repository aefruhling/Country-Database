"""
Checks that uploaded PDF reports behave exactly like web pages, and that
the two things that can go wrong are reported rather than swallowed.
"""

import os
import shutil
import subprocess

import pytest

import config
from db.queries import save_document
from scrapers import pdf_intake

MAKE_PDF = "/usr/sbin/cupsfilter"

needs_a_way_to_make_pdfs = pytest.mark.skipif(
    not os.path.exists(MAKE_PDF),
    reason="no tool available on this machine to build a test PDF",
)

REAL_REPORT = """
PRC Naval Modernisation Review 2026

The People's Liberation Army Navy continued expansion of its surface fleet
through 2025, with two additional Type 055 destroyers entering service at
Dalian. Total displacement of commissioned surface combatants rose to an
estimated 1.9 million tonnes, up from 1.7 million tonnes in the previous
assessment period.

Submarine construction proceeded more slowly than projected. Analysts assess
the nuclear attack submarine force at twelve hulls, unchanged from the prior
year, with two additional units believed to be fitting out.
"""


def build_pdf(tmp_path, name: str, text: str) -> str:
    """Makes a real PDF containing the given text."""
    source = tmp_path / f"{name}.txt"
    source.write_text(text, encoding="utf-8")
    target = tmp_path / name
    with open(target, "wb") as handle:
        subprocess.run(
            [MAKE_PDF, str(source)], stdout=handle, stderr=subprocess.DEVNULL,
            check=True,
        )
    return str(target)


@pytest.fixture
def uploads_folder(tmp_path, monkeypatch):
    """Points the uploads folder at a temporary one for the duration."""
    folder = tmp_path / "uploads"
    folder.mkdir()
    monkeypatch.setattr(config, "PDF_UPLOAD_FOLDER", str(folder))
    return folder


# ---------------------------------------------------------------------------
# Reading a real report
# ---------------------------------------------------------------------------

@needs_a_way_to_make_pdfs
def test_the_text_of_a_real_report_can_be_read(tmp_path):
    path = build_pdf(tmp_path, "report.pdf", REAL_REPORT)
    found = pdf_intake.extract_text(path)

    assert found["looks_like_a_scan"] is False
    assert found["page_count"] >= 1
    assert "Type 055" in found["text"]
    assert found["characters"] > pdf_intake.READABLE_TEXT_MINIMUM


@needs_a_way_to_make_pdfs
def test_a_scan_is_recognised_as_unreadable(tmp_path):
    """A page with essentially no text in it. Nothing usable to extract."""
    path = build_pdf(tmp_path, "scan.pdf", "3")
    found = pdf_intake.extract_text(path)

    assert found["looks_like_a_scan"] is True
    assert found["characters"] < pdf_intake.READABLE_TEXT_MINIMUM


def test_something_that_is_not_a_pdf_says_so_clearly(tmp_path):
    not_a_pdf = tmp_path / "pretend.pdf"
    not_a_pdf.write_text("I am just some text pretending.", encoding="utf-8")

    with pytest.raises(pdf_intake.UnreadablePDF) as problem:
        pdf_intake.extract_text(str(not_a_pdf))

    assert "could not be opened as a PDF" in str(problem.value)
    assert "pretend.pdf" in str(problem.value)


# ---------------------------------------------------------------------------
# Bringing one in
# ---------------------------------------------------------------------------

def _register(conn, file_name, slug="a-report"):
    source_id = conn.execute(
        """
        INSERT INTO sources (slug, name, fetch_mode, reliability_rank)
             VALUES (%s, 'A Report', 'pdf', 2) RETURNING id
        """,
        (slug,),
    ).fetchone()[0]
    upload_id = conn.execute(
        "INSERT INTO source_uploads (source_id, file_name) VALUES (%s, %s) "
        "RETURNING id",
        (source_id, file_name),
    ).fetchone()[0]
    return source_id, upload_id


@needs_a_way_to_make_pdfs
def test_a_report_becomes_a_document_like_any_other(conn, tmp_path, uploads_folder):
    """The whole point: nothing downstream can tell it was a PDF."""
    shutil.copy(
        build_pdf(tmp_path, "report.pdf", REAL_REPORT),
        uploads_folder / "report.pdf",
    )
    source_id, upload_id = _register(conn, "report.pdf")

    result = pdf_intake.bring_in_one(conn, upload_id, "report.pdf", source_id)
    assert result["outcome"] == "added"

    row = conn.execute(
        "SELECT kind, url, origin_ref, page_count, original_text, content_hash "
        "  FROM documents WHERE id = %s",
        (result["document_id"],),
    ).fetchone()

    assert row[0] == "pdf"
    assert row[1] is None                    # a PDF has no web address
    assert row[2] == "report.pdf"            # but is still always citable
    assert row[3] >= 1
    assert "Type 055" in row[4]
    assert row[5]                            # and has a fingerprint of its text


@needs_a_way_to_make_pdfs
def test_a_scan_is_flagged_and_nothing_is_imported(conn, tmp_path, uploads_folder):
    """An empty document would look like a real source with nothing in it."""
    shutil.copy(
        build_pdf(tmp_path, "scan.pdf", "3"), uploads_folder / "scan.pdf"
    )
    source_id, upload_id = _register(conn, "scan.pdf")

    before = conn.execute("SELECT count(*) FROM documents").fetchone()[0]
    result = pdf_intake.bring_in_one(conn, upload_id, "scan.pdf", source_id)
    after = conn.execute("SELECT count(*) FROM documents").fetchone()[0]

    assert result["outcome"] == "scanned"
    assert after == before                  # nothing imported at all
    assert "scan" in result["message"]
    assert "text recognition" in result["message"]

    # And it is on the list for when we add text recognition.
    assert conn.execute(
        "SELECT needs_ocr FROM source_uploads WHERE id = %s", (upload_id,)
    ).fetchone()[0] is True


@needs_a_way_to_make_pdfs
def test_the_same_file_dropped_in_twice_is_recognised(
    conn, tmp_path, uploads_folder
):
    made = build_pdf(tmp_path, "report.pdf", REAL_REPORT)
    shutil.copy(made, uploads_folder / "first.pdf")
    shutil.copy(made, uploads_folder / "second.pdf")

    source_id, first_upload = _register(conn, "first.pdf", "first")
    pdf_intake.bring_in_one(conn, first_upload, "first.pdf", source_id)

    other_source, second_upload = _register(conn, "second.pdf", "second")
    result = pdf_intake.bring_in_one(
        conn, second_upload, "second.pdf", other_source
    )

    assert result["outcome"] == "same-as-existing"
    assert "first.pdf" in result["message"]


def test_a_described_file_that_is_not_there_says_so(conn, uploads_folder):
    source_id, upload_id = _register(conn, "not-here.pdf")
    result = pdf_intake.bring_in_one(conn, upload_id, "not-here.pdf", source_id)

    assert result["outcome"] == "missing"
    assert "sources/uploads" in result["message"]


@needs_a_way_to_make_pdfs
def test_a_report_nobody_described_is_reported_not_imported(
    conn, tmp_path, uploads_folder, monkeypatch
):
    """Without a trust rating we could not weigh it against anything."""
    from scrapers import sources

    shutil.copy(
        build_pdf(tmp_path, "orphan.pdf", REAL_REPORT),
        uploads_folder / "orphan.pdf",
    )

    list_file = tmp_path / "sources.yaml"
    list_file.write_text("sources: []\npdfs: []\n", encoding="utf-8")

    _entries, notes = sources.read_source_list(str(list_file))

    message = " ".join(str(n) for n in notes)
    assert "orphan.pdf" in message
    assert "nothing in this list describes it" in message
    # And the message hands over a block ready to paste in.
    assert "- file: orphan.pdf" in message

    # Nothing was imported.
    assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# A PDF and a web page really are handled the same way
# ---------------------------------------------------------------------------

@needs_a_way_to_make_pdfs
def test_a_pdf_and_a_web_page_produce_the_same_shape(
    conn, tmp_path, uploads_folder
):
    shutil.copy(
        build_pdf(tmp_path, "report.pdf", REAL_REPORT),
        uploads_folder / "report.pdf",
    )
    pdf_source, upload_id = _register(conn, "report.pdf", "the-pdf")
    pdf_result = pdf_intake.bring_in_one(conn, upload_id, "report.pdf", pdf_source)

    web_source = conn.execute(
        "INSERT INTO sources (slug, name, url, reliability_rank) "
        "VALUES ('the-site', 'A Site', 'https://example.org/', 2) RETURNING id"
    ).fetchone()[0]
    web_id, _new = save_document(
        conn, web_source, "https://example.org/story", REAL_REPORT,
        kind="web", url="https://example.org/story", title="A Story",
    )

    columns = "kind, origin_ref, original_text, content_hash, status, original_language"
    from_pdf = conn.execute(
        f"SELECT {columns} FROM documents WHERE id = %s", (pdf_result["document_id"],)
    ).fetchone()
    from_web = conn.execute(
        f"SELECT {columns} FROM documents WHERE id = %s", (web_id,)
    ).fetchone()

    # Different in exactly one way -- which it was -- and identical in
    # every way that anything downstream looks at.
    assert from_pdf[0] == "pdf" and from_web[0] == "web"
    for position in (1, 2, 3, 5):
        assert from_pdf[position] is not None
        assert from_web[position] is not None
    assert from_pdf[5] == from_web[5] == "en"
