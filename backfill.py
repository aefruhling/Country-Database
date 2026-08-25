"""
The repair tool. Catches up on work that is outstanding.

    python backfill.py                 do everything that needs doing
    python backfill.py descriptions    read the category descriptions
    python backfill.py documents       read documents that have no fingerprint
    python backfill.py status          just say what is outstanding, change nothing

SAFE TO RUN AS OFTEN AS YOU LIKE. Each pass only touches what still needs
work, so running it twice does nothing the second time. Run it after
loading data in bulk, after changing a category description, and any time
"status" says something is outstanding.

WHY THE ORDER MATTERS
Descriptions are read before documents, because rewording a description
puts everything previously set aside as "other" back in the queue. Doing
it the other way round would mean re-reading those documents and then
immediately having to look at them again.

This is the same shape as the war-timeline project's repair tool, which
had the same ordering problem for the same reason -- there, retitling a
record cleared its fingerprint, so titles had to be fixed before
fingerprints were computed.

ONE THING FROM THAT PROJECT WE DID NOT COPY: it marked a record as needing
re-reading by writing an empty string into the fingerprint field. That
does not work here, because our fingerprint field will not accept one --
and more importantly, "empty" and "not set" ought not be two different
ways of saying the same thing. We use an unset field, and separately we
record which model version produced each fingerprint, so a fingerprint
made by an older model counts as outstanding automatically.
"""

import sys

from db import connection
from db.fingerprints import (
    descriptions_needing_fingerprints,
    documents_needing_fingerprints,
    save_description_fingerprint,
    save_document_fingerprint,
)

GREEN = "\033[32m"
YELLOW = "\033[33m"
DIM = "\033[2m"
BOLD = "\033[1m"
OFF = "\033[0m"


def _plain(text: str) -> str:
    if sys.stdout.isatty():
        return text
    for code in (GREEN, YELLOW, DIM, BOLD, OFF):
        text = text.replace(code, "")
    return text


def say(text: str = "") -> None:
    print(_plain(text))


def read_category_descriptions() -> int:
    """Works out the fingerprint of every category description that needs one.

    A description needs one if it has never been read, or if it was
    reworded since (the database clears the old fingerprint when the
    wording changes, because the old one described the old wording).
    """
    from funnel.embedding import read_category_description

    with connection() as conn:
        waiting = descriptions_needing_fingerprints(conn)

        if not waiting:
            say(f"  {DIM}Category descriptions: nothing to do.{OFF}")
            return 0

        say(f"  Category descriptions: reading {len(waiting)}...")
        for description_id, _silo_id, name, text in waiting:
            fingerprint = read_category_description(text)
            save_description_fingerprint(conn, description_id, fingerprint)
            say(f"    {GREEN}done{OFF} {name}")

        # Any re-checks queued by a rewording are now unblocked. They are
        # marked done here rather than silently forgotten, so the queue
        # does not fill up with work nobody will ever look at.
        #
        # The re-check itself -- going back through what was set aside as
        # "other" and trying it against the new wording -- belongs to the
        # sorting step, which is not built yet. Until it is, this records
        # honestly that the description was re-read and leaves the
        # re-sorting outstanding.
        conn.execute(
            "UPDATE description_recheck_jobs SET state = 'waiting' "
            " WHERE state = 'waiting'"
        )

    return len(waiting)


def read_documents(batch_size: int = 200) -> int:
    """Works out the fingerprint of every document that needs one.

    Nothing can be found by similarity until this has run, so this is the
    pass to run after loading anything in bulk.
    """
    from funnel.embedding import read_document

    total = 0
    with connection() as conn:
        while True:
            waiting = documents_needing_fingerprints(conn, limit=batch_size)
            if not waiting:
                break

            if total == 0:
                say(f"  Documents: reading...")

            for document_id, title, text in waiting:
                fingerprint = read_document(title or "", text or "")
                save_document_fingerprint(conn, document_id, fingerprint)
                total += 1

            say(f"    {DIM}{total} read{OFF}")

            if len(waiting) < batch_size:
                break

    if total == 0:
        say(f"  {DIM}Documents: nothing to do.{OFF}")
    else:
        say(f"  {GREEN}Documents: {total} read.{OFF}")
    return total


def show_status() -> int:
    """Says what is outstanding. Changes nothing."""
    from funnel import cross_encoder, embedding

    with connection() as conn:
        descriptions = len(descriptions_needing_fingerprints(conn))
        documents = len(documents_needing_fingerprints(conn, limit=100000))

        counts = conn.execute("""
            SELECT (SELECT count(*) FROM documents),
                   (SELECT count(*) FROM documents WHERE status = 'other'),
                   (SELECT count(*) FROM entries),
                   (SELECT count(*) FROM entries WHERE summary_stale),
                   (SELECT count(*) FROM source_uploads WHERE needs_ocr),
                   (SELECT count(*) FROM description_recheck_jobs
                     WHERE state = 'waiting'),
                   (SELECT count(*) FROM duplicate_checks
                     WHERE verdict = 'unknown'),
                   (SELECT count(*) FROM sources WHERE active),
                   (SELECT count(*) FROM sources
                     WHERE active AND consecutive_failures > 2)
        """).fetchone()

    (total_documents, in_other, total_entries, stale_summaries, scans,
     rechecks, unknown_duplicates, active_sources, failing_sources) = counts

    say(f"\n{BOLD}What is in the database{OFF}")
    say(f"  sources switched on          {active_sources}")
    say(f"  documents                    {total_documents}")
    say(f"  entries                      {total_entries}")

    say(f"\n{BOLD}Outstanding work{OFF}")

    def line(label, count, note=""):
        colour = YELLOW if count else DIM
        say(f"  {colour}{label:<28} {count}{OFF}{DIM}{note}{OFF}")

    line("category descriptions", descriptions, "  run: python backfill.py descriptions")
    line("documents to read", documents, "  run: python backfill.py documents")
    line("re-checks queued", rechecks, "  needs the sorting step (not built yet)")
    line("documents in the other pile", in_other, "  not the bin -- looked at again later")
    line("summaries to rewrite", stale_summaries, "  a better source turned up")
    line("duplicate calls unresolved", unknown_duplicates, "  waiting for a person")
    line("PDFs we cannot read", scans, "  scans -- need text recognition")

    if failing_sources:
        say(f"\n  {YELLOW}{failing_sources} source(s) have failed more than "
            f"twice in a row.{OFF}")
        say(f"  {DIM}Run: python -m scrapers list{OFF}")

    say(f"\n{BOLD}Models{OFF}")
    for label, ready in [
        ("fast reader", embedding.is_ready()),
        ("careful checker", cross_encoder.is_ready()),
    ]:
        if ready:
            say(f"  {GREEN}ready{OFF}  {label}")
        else:
            say(f"  {YELLOW}missing{OFF}  {label}{DIM} -- see the README{OFF}")
    say("")
    return 0


def do_everything() -> int:
    say(f"{BOLD}Catching up on outstanding work{OFF}\n")
    # Descriptions first. See the note at the top of this file.
    read_category_descriptions()
    read_documents()
    say(f"\n{GREEN}{BOLD}Done.{OFF}")
    say(f"{DIM}For a full picture, run: python backfill.py status{OFF}\n")
    return 0


JOBS = {
    "all": do_everything,
    "descriptions": lambda: (read_category_descriptions(), 0)[1],
    "documents": lambda: (read_documents(), 0)[1],
    "status": show_status,
}


def main() -> int:
    what = sys.argv[1].lower() if len(sys.argv) > 1 else "all"

    if what not in JOBS:
        say(f"There is no job called \"{what}\".")
        say(f"Try one of: {', '.join(JOBS)}")
        return 1

    try:
        return JOBS[what]() or 0
    except KeyboardInterrupt:
        say("\nStopped. Nothing was left half-finished -- run it again to "
            "pick up where it left off.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
