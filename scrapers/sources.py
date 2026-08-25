"""
Reading, checking, and applying scrapers/sources.yaml.

Three jobs:

    read_source_list()   opens the file and checks it makes sense
    apply_to_database()  copies what it says into the database
    (the checking itself, which is most of this file)

WHO THE ERROR MESSAGES ARE WRITTEN FOR
The person editing the list, who is not expected to know any code. So
every message names the line, says what was wrong in ordinary words, and
says what to write instead. There are no stack traces and no jargon.

WHAT WINS WHEN THE FILE AND THE DATABASE DISAGREE
The file, always -- for anything the file talks about. The database keeps
its own running record (when each source was last read, how many
documents came from it, whether it has been failing) and applying the
file never touches those. It cannot: the file has no way of knowing them.
"""

import os
import re

import yaml

import config
from db.countries_reference import closest_matches, code_for, standard_name

# Which settings are allowed, so a misspelled one is caught rather than
# silently ignored. Silently ignoring is the cruel option: the person
# thinks they have changed something and nothing happens.
WEBSITE_SETTINGS = {
    "name", "url", "countries", "reliability", "needs_javascript",
    "wait_seconds", "active", "notes", "read_by_hand", "import_only",
}
PDF_SETTINGS = {
    "file", "name", "countries", "reliability", "published", "active", "notes",
    "from_source",
}


class SourceListProblem(Exception):
    """The source list could not be used. The message says why, in plain words."""


class Note:
    """One thing worth telling the person who edited the file.

    `fatal` means we cannot continue. Otherwise it is a warning: the list
    still works, but something deserves a second look.
    """

    def __init__(self, message: str, line=None, fatal: bool = True):
        self.message = message
        self.line = line
        self.fatal = fatal

    def __str__(self) -> str:
        where = f"line {self.line}: " if self.line else ""
        return f"{where}{self.message}"


class _LineNumberedLoader(yaml.SafeLoader):
    """Remembers which line each block started on, so errors can point at it."""

    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep=deep)
        mapping["__line__"] = node.start_mark.line + 1
        return mapping


def _slug_from(text: str) -> str:
    """A short plain label for a name, used as its permanent identifier.

    "CSIS China Power Project" becomes "csis-china-power-project". This is
    what links a line in the file to its row in the database, so it is
    derived from the name rather than typed -- one less thing to get
    wrong, and renaming a source in the file is then a rename rather than
    accidentally creating a second one.

    A consequence worth knowing: changing a source's name in the file
    does create a new entry and switch the old one off, because the label
    changes with it. That is the safe direction -- nothing is lost -- but
    if you only meant to fix a typo, say so in `notes` rather than
    editing the name.
    """
    plain = re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower())
    return plain.strip("-") or "unnamed"


# ---------------------------------------------------------------------------
# Checking one entry
# ---------------------------------------------------------------------------

def _check_name(block, line, notes, label):
    name = block.get("name")
    if not name or not str(name).strip():
        notes.append(Note(
            f"this {label} has no name. Add a line like:\n"
            f"      name: Something You Would Recognise",
            line,
        ))
        return None
    return str(name).strip()


def _check_reliability(block, line, notes):
    """1 to 5. This one gets typed as a word surprisingly often."""
    if "reliability" not in block or block["reliability"] is None:
        notes.append(Note(
            "no reliability number. Add a line like:\n"
            "      reliability: 3\n"
            "    (1 = most trusted, 5 = least. 3 is a safe default.)",
            line,
            fatal=False,
        ))
        return 3

    value = block["reliability"]
    if isinstance(value, bool) or not isinstance(value, int):
        notes.append(Note(
            f'"reliability" should be a whole number from 1 to 5, but it '
            f'says "{value}".\n'
            "    Use:  1 = official figures, 2 = major institutions,\n"
            "          3 = solid reporting, 4 = needs corroborating,\n"
            "          5 = context only",
            line,
        ))
        return None

    if not 1 <= value <= 5:
        notes.append(Note(
            f'"reliability" is {value}, but it has to be from 1 to 5.',
            line,
        ))
        return None

    return value


def _check_countries(block, line, notes, label):
    """A list of countries, or the single word 'all'."""
    if "countries" not in block or block["countries"] in (None, "", []):
        notes.append(Note(
            f"this {label} does not say which countries it is for. Add "
            "either:\n"
            "      countries: [China]\n"
            "    or, for a source that covers everywhere:\n"
            "      countries: all",
            line,
        ))
        return None, False

    raw = block["countries"]

    if isinstance(raw, str):
        if raw.strip().lower() == "all":
            return [], True
        # A single country written without brackets. Accepted rather than
        # rejected -- it is obvious what was meant, and refusing it would
        # be pedantry.
        raw = [raw]

    if not isinstance(raw, list):
        notes.append(Note(
            f'"countries" should be a list in square brackets, like\n'
            f"      countries: [China, Russia]\n"
            f"    or the single word:  all",
            line,
        ))
        return None, False

    names = []
    for written in raw:
        standard = standard_name(written)
        if standard:
            names.append(standard)
            continue

        suggestions = closest_matches(written)
        if suggestions:
            notes.append(Note(
                f'"{written}" is not a country name we recognise. '
                f'Did you mean {" or ".join(suggestions)}?',
                line,
            ))
        else:
            # Not treated as an error. Our reference list is not the
            # authority on which countries exist, and refusing a real
            # country because we had not listed it would be worse than
            # asking someone to double-check a spelling.
            names.append(str(written).strip())
            notes.append(Note(
                f'"{written}" is not in our list of country names. If that '
                "spelling is right it will be added as a new country -- "
                "please just double-check it.",
                line,
                fatal=False,
            ))

    return names, False


def _warn_about_unknown_settings(block, allowed, line, notes, label):
    """Catches a misspelled setting instead of ignoring it.

    Ignoring it would be the unkind outcome: someone writes "realibility"
    and nothing happens, with no indication why.
    """
    import difflib

    for key in block:
        if key == "__line__" or key in allowed:
            continue
        suggestions = difflib.get_close_matches(
            str(key), sorted(allowed), n=1, cutoff=0.6
        )
        hint = f' Did you mean "{suggestions[0]}"?' if suggestions else ""
        notes.append(Note(
            f'this {label} has a setting called "{key}", which is not one '
            f"we recognise, so it is being ignored.{hint}",
            line,
            fatal=False,
        ))


def _check_website(block, notes) -> dict:
    line = block.get("__line__")
    _warn_about_unknown_settings(block, WEBSITE_SETTINGS, line, notes, "source")

    name = _check_name(block, line, notes, "source")
    reliability = _check_reliability(block, line, notes)
    countries, covers_all = _check_countries(block, line, notes, "source")

    # A source we are allowed to read but not to visit automatically --
    # because it blocks automated reading, or sits behind a subscription.
    # We never fetch it. Its reports are downloaded by a person and
    # dropped into sources/uploads/ like any other PDF.
    # A source we cannot REACH from here. Different from read_by_hand:
    # nobody is refusing us, the connection simply never completes. Its
    # pages are collected by a tool that can reach it and imported from a
    # file. See scrapers/import_intake.py.
    import_only = block.get("import_only", False)
    if not isinstance(import_only, bool):
        notes.append(Note(
            f'"import_only" should be true or false, but it says '
            f'"{import_only}".',
            line,
        ))
        import_only = False

    read_by_hand = block.get("read_by_hand", False)
    if not isinstance(read_by_hand, bool):
        notes.append(Note(
            f'"read_by_hand" should be true or false, but it says '
            f'"{read_by_hand}".',
            line,
        ))
        read_by_hand = False

    url = block.get("url")
    if not url or not str(url).strip():
        if read_by_hand or import_only:
            # Fine. We are never going to visit it, so an address is only
            # a convenience for whoever goes there in their browser.
            url = None
        else:
            notes.append(Note(
                "no web address. Add a line like:\n"
                "      url: https://example.org/some-page\n"
                "    (If this is a PDF report rather than a website, it belongs "
                "in the pdfs: section instead.)",
                line,
            ))
            url = None
    else:
        url = str(url).strip()
        if not url.lower().startswith(("http://", "https://")):
            notes.append(Note(
                f'the web address "{url}" does not start with http:// or '
                "https://. Copy it from your browser's address bar.",
                line,
            ))
            url = None

    needs_javascript = block.get("needs_javascript", False)
    if not isinstance(needs_javascript, bool):
        notes.append(Note(
            f'"needs_javascript" should be true or false, but it says '
            f'"{needs_javascript}".',
            line,
        ))
        needs_javascript = False

    active = block.get("active", True)
    if not isinstance(active, bool):
        notes.append(Note(
            f'"active" should be true or false, but it says "{active}".',
            line,
        ))
        active = True

    wait_seconds = block.get("wait_seconds", 3)
    if not isinstance(wait_seconds, (int, float)) or isinstance(wait_seconds, bool):
        notes.append(Note(
            f'"wait_seconds" should be a number, but it says "{wait_seconds}".',
            line,
            fatal=False,
        ))
        wait_seconds = 3
    elif wait_seconds < 0:
        notes.append(Note('"wait_seconds" cannot be negative.', line))
        wait_seconds = 3

    return {
        "kind": "website",
        "line": line,
        "slug": _slug_from(name) if name else None,
        "name": name,
        "url": url,
        "countries": countries,
        "applies_to_all_countries": covers_all,
        "reliability": reliability,
        # "read by hand" wins over "needs a browser". Both can be set --
        # a site can be both JavaScript-heavy and off limits -- and in
        # that case the fact that we must not visit it automatically is
        # the one that decides what happens.
        "fetch_mode": (
            "by_hand" if read_by_hand
            else "imported" if import_only
            else "rendered" if needs_javascript
            else "page"
        ),
        "wait_seconds": float(wait_seconds),
        "active": active,
        "notes": block.get("notes"),
    }


def _check_pdf(block, notes) -> dict:
    line = block.get("__line__")
    _warn_about_unknown_settings(block, PDF_SETTINGS, line, notes, "PDF")

    name = _check_name(block, line, notes, "PDF")
    reliability = _check_reliability(block, line, notes)
    countries, covers_all = _check_countries(block, line, notes, "PDF")

    file_name = block.get("file")
    if not file_name or not str(file_name).strip():
        notes.append(Note(
            "no file name. Add a line like:\n"
            "      file: some-report.pdf\n"
            "    matching the file you put in sources/uploads/ exactly.",
            line,
        ))
        file_name = None
    else:
        file_name = str(file_name).strip()
        if not file_name.lower().endswith(".pdf"):
            notes.append(Note(
                f'"{file_name}" does not end in .pdf. Include the whole file '
                "name, including the bit after the dot.",
                line,
            ))
        # A path rather than a plain name usually means someone pasted a
        # location from their computer. Only the file name is wanted,
        # because the folder is already fixed.
        if "/" in file_name or "\\" in file_name:
            notes.append(Note(
                f'"{file_name}" looks like a full location on your computer. '
                "Only the file name itself is needed here -- the folder is "
                "always sources/uploads/.",
                line,
            ))
            file_name = os.path.basename(file_name.replace("\\", "/"))

        expected = os.path.join(config.PDF_UPLOAD_FOLDER, file_name)
        if not os.path.exists(expected):
            notes.append(Note(
                f'there is no file called "{file_name}" in the uploads '
                "folder.\n"
                f"    Put it here:  sources/uploads/{file_name}\n"
                "    Check the name matches exactly, including capital "
                "letters.",
                line,
            ))

    published = block.get("published")
    if published in ("", None):
        published = None
    elif not hasattr(published, "year"):
        notes.append(Note(
            f'"published" should be a date written as YYYY-MM-DD, for '
            f'example 2026-03-14, but it says "{published}".\n'
            "    If you do not know the date, leave it blank -- a wrong "
            "date is worse than none, because the report's contents would "
            "be filed at the wrong point in time.",
            line,
        ))
        published = None

    active = block.get("active", True)
    if not isinstance(active, bool):
        notes.append(Note(
            f'"active" should be true or false, but it says "{active}".', line
        ))
        active = True

    # Optionally, this report belongs to a source we already list -- most
    # obviously one marked read_by_hand, whose reports arrive this way by
    # design. Saying so keeps the report under that source's name and
    # trust rating, instead of inventing a new one-report source and
    # asking somebody to retype the rating (and get it slightly different
    # next time).
    from_source = block.get("from_source")
    from_source = str(from_source).strip() if from_source else None

    return {
        "kind": "pdf",
        "line": line,
        "slug": f"pdf-{_slug_from(file_name)}" if file_name else None,
        "from_source_slug": _slug_from(from_source) if from_source else None,
        "from_source_name": from_source,
        "name": name,
        "file_name": file_name,
        "countries": countries,
        "applies_to_all_countries": covers_all,
        "reliability": reliability,
        "fetch_mode": "pdf",
        "published": published,
        "active": active,
        "notes": block.get("notes"),
    }


# ---------------------------------------------------------------------------
# Reading the whole file
# ---------------------------------------------------------------------------

def read_source_list(path: str = None) -> tuple:
    """Opens the source list and checks it. Returns (entries, notes).

    Never raises for a problem inside the file -- problems come back as
    notes so all of them can be shown at once. Someone fixing five typos
    should see five messages, not be sent round the loop five times.

    It does raise if the file is missing or is not readable as a list at
    all, because there is then nothing to report on.
    """
    path = path or config.SOURCE_LIST_PATH
    notes = []

    if not os.path.exists(path):
        raise SourceListProblem(
            f"There is no source list at {path}.\n\n"
            "This file is what tells the project where to read from. If it "
            "has been deleted, restore it from version control."
        )

    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()

    try:
        contents = yaml.load(text, Loader=_LineNumberedLoader)
    except yaml.YAMLError as problem:
        raise SourceListProblem(_explain_layout_problem(problem)) from problem

    if contents is None:
        return [], [Note("the source list is empty.", fatal=False)]

    if not isinstance(contents, dict):
        raise SourceListProblem(
            "The source list does not have the expected shape. It should "
            'start with a line saying "sources:" and then a list beneath '
            "it. If in doubt, restore the file from version control and "
            "make your change again."
        )

    entries = []

    websites = contents.get("sources") or []
    if not isinstance(websites, list):
        notes.append(Note('"sources:" should be followed by a list of blocks, '
                          'each starting with "- name:".'))
        websites = []

    pdfs = contents.get("pdfs") or []
    if not isinstance(pdfs, list):
        notes.append(Note('"pdfs:" should be followed by a list of blocks, '
                          'each starting with "- file:".'))
        pdfs = []

    for block in websites:
        if not isinstance(block, dict):
            notes.append(Note(f'expected a block of settings but found "{block}".'))
            continue
        entries.append(_check_website(block, notes))

    for block in pdfs:
        if not isinstance(block, dict):
            notes.append(Note(f'expected a block of settings but found "{block}".'))
            continue
        entries.append(_check_pdf(block, notes))

    _check_for_duplicates(entries, notes)
    _check_for_undescribed_pdfs(entries, notes)
    _check_report_owners(entries, notes)

    return entries, notes


def _check_report_owners(entries, notes) -> None:
    """A report saying it belongs to a source must name one that exists.

    Checked here, against the rest of the file, rather than against the
    database -- so `check` still needs no database and stays instantly
    runnable and completely safe.
    """
    known = {
        entry["slug"]: entry["name"]
        for entry in entries
        if entry["kind"] == "website" and entry.get("slug")
    }

    for entry in entries:
        wanted = entry.get("from_source_slug")
        if not wanted or wanted in known:
            continue

        import difflib

        suggestions = difflib.get_close_matches(
            entry.get("from_source_name") or "", list(known.values()), n=1, cutoff=0.5
        )
        hint = f' Did you mean "{suggestions[0]}"?' if suggestions else (
            " Check the spelling matches the source's name exactly."
        )
        notes.append(Note(
            f'this report says it comes from "{entry["from_source_name"]}", '
            f"but there is no source with that name in this file.{hint}",
            entry.get("line"),
        ))


def _explain_layout_problem(problem) -> str:
    """Turns a layout complaint into something actionable.

    The underlying message mentions indentation and block mappings, which
    is accurate and no help at all to someone who has simply pasted a
    block one space too far to the left.
    """
    line = None
    if getattr(problem, "problem_mark", None) is not None:
        line = problem.problem_mark.line + 1

    where = f" around line {line}" if line else ""
    return (
        f"The source list could not be read{where}.\n\n"
        "This is almost always spacing. Check that:\n\n"
        "  * every block starts with a dash and a space:  - name: ...\n"
        "  * the lines under it are indented by exactly four spaces and\n"
        "    all line up with each other\n"
        "  * you used spaces, not tabs\n"
        "  * any value containing a colon is wrapped in quotes\n\n"
        "The safest fix is to copy a block that already works and edit\n"
        "the copy.\n\n"
        f"(Technical detail, in case it helps: {problem})"
    )


def _check_for_duplicates(entries, notes) -> None:
    """Two entries that would land in the same place.

    Left unchecked, the second silently overwrites the first when the
    file is applied, and the person is left wondering why their change
    did nothing.
    """
    seen = {}
    for entry in entries:
        slug = entry.get("slug")
        if not slug:
            continue
        if slug in seen:
            notes.append(Note(
                f'"{entry["name"]}" has the same name as the entry on line '
                f"{seen[slug]}, so only one of them can be kept. Rename one "
                "of them, or delete the one you no longer want.",
                entry.get("line"),
            ))
        else:
            seen[slug] = entry.get("line")


def _check_for_undescribed_pdfs(entries, notes) -> None:
    """Files sitting in the uploads folder that nobody has described.

    Reported rather than imported. Without a reliability number we could
    not weigh the report against other sources, and without a country we
    would not know where to file it -- so guessing would put an
    unattributed document into the record, which is worse than leaving it
    on the doorstep and saying so.
    """
    folder = config.PDF_UPLOAD_FOLDER
    if not os.path.isdir(folder):
        return

    described = {
        entry["file_name"]
        for entry in entries
        if entry["kind"] == "pdf" and entry.get("file_name")
    }

    for file_name in sorted(os.listdir(folder)):
        if not file_name.lower().endswith(".pdf"):
            continue
        if file_name in described:
            continue
        notes.append(Note(
            f'there is a file called "{file_name}" in sources/uploads/ but '
            "nothing in this list describes it, so it is being left alone.\n"
            "    To bring it in, add a block under pdfs: like this:\n\n"
            f"      - file: {file_name}\n"
            "        name: What this report is\n"
            "        countries: [China]\n"
            "        reliability: 2\n"
            "        published: 2026-03-14\n"
            "        active: true",
            fatal=False,
        ))


# ---------------------------------------------------------------------------
# Copying the file into the database
# ---------------------------------------------------------------------------

def apply_to_database(conn, entries) -> dict:
    """Makes the database match the file. Returns a summary of what changed.

    THE IMPORTANT PART: anything in the database that is no longer in the
    file is switched OFF, not deleted. We stop reading from it and
    everything ever saved from it stays exactly where it is, because our
    records cite those documents. Deleting the source would leave older
    records pointing at nothing.

    The database's own running record -- when a source was last read, how
    many documents came from it, how many times it has failed -- is never
    touched here. The file has no way of knowing those, so it has no
    business overwriting them.
    """
    summary = {"added": 0, "updated": 0, "switched_off": 0, "countries_added": 0}

    slugs_in_file = set()

    # Websites first, so that a report saying it belongs to one of them
    # has something to attach itself to.
    ordered = (
        [e for e in entries if e["kind"] == "website"]
        + [e for e in entries if e["kind"] != "website"]
    )

    for entry in ordered:
        if not entry.get("slug") or not entry.get("name"):
            continue
        if entry.get("reliability") is None:
            continue

        # A report that belongs to a source we already list. It does not
        # become a source of its own -- it is filed under that one, and
        # so carries its name, its trust rating and its citation.
        if entry.get("from_source_slug"):
            owner = conn.execute(
                "SELECT id FROM sources WHERE slug = %s",
                (entry["from_source_slug"],),
            ).fetchone()
            if owner:
                _record_upload(conn, owner[0], entry)
                continue
            # Falls through and becomes its own source. The checker
            # already warns when the name does not match anything, so
            # this only happens if somebody applied without checking --
            # and losing the report entirely would be worse.

        slugs_in_file.add(entry["slug"])

        existing = conn.execute(
            "SELECT id FROM sources WHERE slug = %s", (entry["slug"],)
        ).fetchone()

        if existing:
            source_id = existing[0]
            conn.execute(
                """
                UPDATE sources
                   SET name = %s, url = %s, fetch_mode = %s,
                       reliability_rank = %s,
                       applies_to_all_countries = %s,
                       wait_seconds = %s, active = %s, notes = %s,
                       synced_at = now()
                 WHERE id = %s
                """,
                (
                    entry["name"],
                    entry.get("url"),
                    entry["fetch_mode"],
                    entry["reliability"],
                    entry["applies_to_all_countries"],
                    entry.get("wait_seconds", 3),
                    entry["active"],
                    entry.get("notes"),
                    source_id,
                ),
            )
            summary["updated"] += 1
        else:
            source_id = conn.execute(
                """
                INSERT INTO sources (
                    slug, name, url, fetch_mode, reliability_rank,
                    applies_to_all_countries, wait_seconds, active, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    entry["slug"],
                    entry["name"],
                    entry.get("url"),
                    entry["fetch_mode"],
                    entry["reliability"],
                    entry["applies_to_all_countries"],
                    entry.get("wait_seconds", 3),
                    entry["active"],
                    entry.get("notes"),
                ),
            ).fetchone()[0]
            summary["added"] += 1

        summary["countries_added"] += _link_countries(
            conn, source_id, entry.get("countries") or []
        )

        if entry["kind"] == "pdf" and entry.get("file_name"):
            _record_upload(conn, source_id, entry)

    # Everything the file no longer mentions.
    switched_off = conn.execute(
        """
        UPDATE sources SET active = false, synced_at = now()
         WHERE active AND NOT (slug = ANY(%s))
         RETURNING slug
        """,
        (list(slugs_in_file) or [""],),
    ).fetchall()
    summary["switched_off"] = len(switched_off)
    summary["switched_off_names"] = [row[0] for row in switched_off]

    return summary


def _link_countries(conn, source_id: int, country_names: list) -> int:
    """Records which countries a source covers, adding any we did not know.

    Rebuilt from scratch each time rather than added to, so removing a
    country from a source's line in the file actually removes it. An
    add-only version would make that edit silently do nothing.
    """
    added = 0
    wanted_ids = []

    for name in country_names:
        standard = standard_name(name) or str(name).strip()
        code = code_for(standard)

        row = conn.execute(
            "SELECT id FROM countries WHERE code = %s OR lower(name) = lower(%s)",
            (code, standard),
        ).fetchone()

        if row:
            wanted_ids.append(row[0])
        else:
            new_id = conn.execute(
                "INSERT INTO countries (code, name) VALUES (%s, %s) RETURNING id",
                (code, standard),
            ).fetchone()[0]
            wanted_ids.append(new_id)
            added += 1

    conn.execute("DELETE FROM source_countries WHERE source_id = %s", (source_id,))
    for country_id in wanted_ids:
        conn.execute(
            "INSERT INTO source_countries (source_id, country_id) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING",
            (source_id, country_id),
        )

    return added


def _record_upload(conn, source_id: int, entry) -> None:
    """Notes an uploaded report, without reading it yet.

    Reading it is a separate step (scrapers/pdf_intake.py) so that
    checking the list stays instant and safe. Registering it here is what
    makes it show up as something waiting to be read.
    """
    conn.execute(
        """
        INSERT INTO source_uploads (source_id, file_name, published_at)
             VALUES (%s, %s, %s)
        ON CONFLICT (file_name) DO UPDATE
                SET source_id = EXCLUDED.source_id,
                    published_at = EXCLUDED.published_at
        """,
        (source_id, entry["file_name"], entry.get("published")),
    )


def fatal_notes(notes) -> list:
    return [note for note in notes if note.fatal]


def warnings(notes) -> list:
    return [note for note in notes if not note.fatal]
