"""
Reading uploaded PDF reports.

A PDF that has been dropped into sources/uploads/ and described in the
source list becomes a document exactly like a web page does -- same
shape, same fields, same everything afterwards. Nothing further along
knows or cares which it was.

TWO THINGS THIS REFUSES TO DO QUIETLY

1. A PDF nobody described is left alone and reported. Without a
   reliability number we could not weigh it against other sources, and
   without a country we would not know where to file it. Guessing would
   put an unattributed document into the record, which is worse than
   leaving it where it is and saying so. (That check lives in
   scrapers/sources.py, because it belongs with the list.)

2. A PDF with no readable text -- a scan, or photographs of pages --
   is flagged and NOTHING is imported. An empty document would look
   like a real source with nothing in it, and it would foul up
   duplicate-checking by appearing to match everything equally poorly.
   Reading scanned pages is a job for text recognition software, which
   we have deliberately not taken on yet. The flag is the to-do list.

This is the same discipline the war-timeline project applied to its
missing model file: stop and say so, rather than carry on with
something meaningless.
"""

import hashlib
import os

from pypdf import PdfReader

import config
from db import connection
from db.queries import save_document

# Below this many characters of text, we treat a PDF as unreadable.
#
# Not zero, deliberately. A scanned report usually yields a few dozen
# stray characters -- a page number picked out of a header, a stamp, a
# bit of embedded metadata -- rather than nothing at all. Zero would let
# those through as "readable" and produce a document containing the word
# "3".
#
# 200 characters is about two sentences. No real report page has less.
READABLE_TEXT_MINIMUM = 200


class UnreadablePDF(Exception):
    """The file could not be opened as a PDF at all."""


def _file_hash(path: str) -> str:
    """A signature of the file, so the same report is not imported twice.

    Read in chunks rather than all at once: some of these reports are
    hundreds of pages, and there is no reason to hold one entirely in
    memory just to identify it.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_text(path: str) -> dict:
    """Pulls the text out of a PDF.

    Returns what was found plus whether it is usable. Never raises for a
    scanned document -- that is an ordinary outcome to be reported, not
    an error.
    """
    try:
        reader = PdfReader(path)
    except Exception as problem:
        raise UnreadablePDF(
            f"'{os.path.basename(path)}' could not be opened as a PDF.\n"
            f"It may be damaged, or it may not really be a PDF.\n\n"
            f"(Technical detail: {problem})"
        ) from problem

    if getattr(reader, "is_encrypted", False):
        # Some reports are locked with an empty password, which counts
        # as encrypted but opens fine. Worth trying before giving up.
        try:
            reader.decrypt("")
        except Exception:
            pass

    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            # One unreadable page should not lose the other four hundred.
            pages.append("")

    text = "\n\n".join(pages).strip()
    readable_characters = len(" ".join(text.split()))

    title = None
    try:
        if reader.metadata and reader.metadata.title:
            title = str(reader.metadata.title).strip() or None
    except Exception:
        title = None

    return {
        "text": text,
        "page_count": len(reader.pages),
        "characters": readable_characters,
        "looks_like_a_scan": readable_characters < READABLE_TEXT_MINIMUM,
        "title": title,
    }


def waiting_pdfs(conn) -> list:
    """Reports that have been described but not yet read."""
    return conn.execute(
        """
        SELECT source_uploads.id, source_uploads.file_name,
               source_uploads.source_id, source_uploads.published_at,
               sources.name, sources.active
          FROM source_uploads
          JOIN sources ON sources.id = source_uploads.source_id
         WHERE source_uploads.ingested_at IS NULL
           AND NOT source_uploads.needs_ocr
           AND sources.active
         ORDER BY source_uploads.id
        """
    ).fetchall()


def bring_in_one(conn, upload_id: int, file_name: str, source_id: int,
                 published_at=None) -> dict:
    """Reads one report and saves it as a document.

    Returns what happened, in a shape the command can print.
    """
    path = os.path.join(config.PDF_UPLOAD_FOLDER, file_name)

    if not os.path.exists(path):
        return {
            "file": file_name,
            "outcome": "missing",
            "message": (
                f"'{file_name}' is described in the source list but is not "
                f"in sources/uploads/. Put the file there, or remove its "
                f"block from the list."
            ),
        }

    file_hash = _file_hash(path)

    already = conn.execute(
        "SELECT file_name FROM source_uploads "
        " WHERE file_hash = %s AND id <> %s AND ingested_at IS NOT NULL",
        (file_hash, upload_id),
    ).fetchone()
    if already:
        conn.execute(
            "UPDATE source_uploads SET file_hash = %s, ingested_at = now() "
            " WHERE id = %s",
            (file_hash, upload_id),
        )
        return {
            "file": file_name,
            "outcome": "same-as-existing",
            "message": (
                f"'{file_name}' is the same file as '{already[0]}', which we "
                f"already have. Nothing added."
            ),
        }

    try:
        found = extract_text(path)
    except UnreadablePDF as problem:
        return {"file": file_name, "outcome": "broken", "message": str(problem)}

    if found["looks_like_a_scan"]:
        # Flagged, and NOTHING saved. See the note at the top of this file.
        conn.execute(
            """
            UPDATE source_uploads
               SET needs_ocr = true, file_hash = %s, page_count = %s,
                   extraction_tool = 'pypdf'
             WHERE id = %s
            """,
            (file_hash, found["page_count"], upload_id),
        )
        return {
            "file": file_name,
            "outcome": "scanned",
            "message": (
                f"'{file_name}' has {found['page_count']} page(s) but almost "
                f"no readable text ({found['characters']} characters), so it "
                f"is a scan -- photographs of pages rather than text.\n"
                f"    Nothing has been imported from it. It is marked as "
                f"needing text recognition, which we have not added yet.\n"
                f"    If you have a text version of this report, use that "
                f"instead."
            ),
        }

    countries = [
        row[0]
        for row in conn.execute(
            "SELECT country_id FROM source_countries WHERE source_id = %s",
            (source_id,),
        )
    ]

    document_id, was_new = save_document(
        conn,
        source_id=source_id,
        origin_ref=file_name,
        original_text=found["text"],
        kind="pdf",
        url=None,
        title=found["title"] or file_name,
        page_count=found["page_count"],
        published_at=published_at,
        country_ids=countries,
    )

    conn.execute(
        """
        UPDATE source_uploads
           SET ingested_at = now(), file_hash = %s, page_count = %s,
               extraction_tool = 'pypdf', needs_ocr = false
         WHERE id = %s
        """,
        (file_hash, found["page_count"], upload_id),
    )
    conn.execute(
        "UPDATE sources SET documents_count = documents_count + %s, "
        "       last_read_at = now() WHERE id = %s",
        (1 if was_new else 0, source_id),
    )

    return {
        "file": file_name,
        "outcome": "added" if was_new else "already-had-it",
        "document_id": document_id,
        "message": (
            f"'{file_name}' read: {found['page_count']} page(s), "
            f"{found['characters']:,} characters."
            if was_new
            else f"'{file_name}' was already in the database."
        ),
    }


def read_waiting_pdfs() -> int:
    """Reads every report that is waiting. Returns 0 if all went well."""
    from scrapers.__main__ import GREEN, YELLOW, RED, DIM, BOLD, OFF, say

    with connection() as conn:
        waiting = waiting_pdfs(conn)

        flagged = conn.execute(
            "SELECT file_name, page_count FROM source_uploads WHERE needs_ocr"
        ).fetchall()

        if not waiting:
            say(f"\n{DIM}No PDF reports are waiting to be read.{OFF}")
            if flagged:
                say(f"\n{YELLOW}{len(flagged)} report(s) are scans we cannot "
                    f"read yet:{OFF}")
                for name, pages in flagged:
                    say(f"  {DIM}- {name} ({pages or '?'} pages){OFF}")
            say("")
            return 0

        say(f"\n{BOLD}Reading {len(waiting)} PDF report(s){OFF}\n")

        problems = 0
        for upload_id, file_name, source_id, published_at, _source, _on in waiting:
            result = bring_in_one(conn, upload_id, file_name, source_id, published_at)

            mark = {
                "added": f"{GREEN}added{OFF}",
                "already-had-it": f"{DIM}already had{OFF}",
                "same-as-existing": f"{DIM}duplicate{OFF}",
                "scanned": f"{YELLOW}cannot read{OFF}",
                "missing": f"{RED}not found{OFF}",
                "broken": f"{RED}damaged{OFF}",
            }[result["outcome"]]

            say(f"  {mark}  {result['message']}\n")

            if result["outcome"] in ("missing", "broken"):
                problems += 1

    return 1 if problems else 0
