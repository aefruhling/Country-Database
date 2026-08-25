"""
The everyday questions, and saving documents.

The most important thing in here is which_sources_to_read(), which
answers "given that I want to read about these countries, which sources
should I actually visit?" This is plain filtering, not anything clever,
and it is deliberately kept that way.
"""

import hashlib

# ---------------------------------------------------------------------------
# Countries
# ---------------------------------------------------------------------------

def all_countries(conn) -> list:
    return conn.execute(
        "SELECT id, code, name FROM countries ORDER BY name"
    ).fetchall()


def find_country(conn, name_or_code: str):
    """Looks a country up by either its name or its three-letter code.

    Case and surrounding spaces are ignored, because the source list is
    typed by hand and "china " should not be a different country from
    "China".
    """
    if not name_or_code:
        return None
    text = str(name_or_code).strip()
    return conn.execute(
        "SELECT id, code, name FROM countries "
        " WHERE lower(name) = lower(%s) OR lower(code) = lower(%s)",
        (text, text),
    ).fetchone()


def country_names(conn) -> list:
    """Every name and code we recognise. Used to suggest corrections."""
    names = []
    for _id, code, name in all_countries(conn):
        names.extend([name, code])
    return names


# ---------------------------------------------------------------------------
# Which sources to read
# ---------------------------------------------------------------------------

def which_sources_to_read(conn, countries=None, silos=None,
                          include_by_hand: bool = False) -> list:
    """Works out which sources to visit, and for which countries.

    Three shapes of request, all handled here:

        which_sources_to_read(conn)
            everything -- the slow monthly sweep

        which_sources_to_read(conn, countries=["China"])
            one country, every source that covers it

        which_sources_to_read(conn, countries=["Russia", "Iran"],
                              silos=["military"])
            a specific combination

    Returns one row per source-and-country pairing to fetch, so a wire
    service covering forty countries produces forty pairings from a
    single line in the source list.

    Switched-off sources are never returned. That is what "removed from
    the source list" means in practice: we stop reading from it, while
    everything already saved from it stays exactly where it is.

    `silos` is accepted and does not filter anything yet, and that is
    deliberate rather than an oversight. Sources are not tagged by
    category in the source list -- a think tank publishes about several
    at once -- so filtering by category happens after reading, when we
    can see what a document is actually about. The argument is here
    because the pipeline passes it and because filtering by category at
    this stage may become possible later; ignoring it now is honest,
    whereas silently dropping the argument would make a caller think it
    had done something.
    """
    conditions = ["sources.active"]
    values = {}

    if not include_by_hand:
        # Sources we are allowed to read but not to visit automatically.
        # Left out of this list entirely rather than returned and skipped
        # later, because the question this function answers is "where are
        # we going", and we are not going there. Their reports arrive as
        # PDFs dropped in by a person.
        conditions.append("sources.fetch_mode NOT IN ('by_hand', 'imported')")

    if countries:
        # A source counts if it is marked as covering everything, or if
        # it is explicitly listed against one of the countries asked for.
        conditions.append("""
            (sources.applies_to_all_countries
             OR EXISTS (
                 SELECT 1 FROM source_countries
                   JOIN countries ON countries.id = source_countries.country_id
                  WHERE source_countries.source_id = sources.id
                    AND (lower(countries.name) = ANY(%(wanted)s)
                         OR lower(countries.code) = ANY(%(wanted)s))
             ))
        """)
        values["wanted"] = [str(c).strip().lower() for c in countries]

    rows = conn.execute(
        f"""
        SELECT sources.id, sources.slug, sources.name, sources.url,
               sources.fetch_mode, sources.reliability_rank,
               sources.wait_seconds, sources.applies_to_all_countries
          FROM sources
         WHERE {" AND ".join(conditions)}
         ORDER BY sources.reliability_rank, sources.name
        """,
        values,
    ).fetchall()

    wanted_ids = None
    if countries:
        wanted_ids = []
        for name in countries:
            found = find_country(conn, name)
            if found:
                wanted_ids.append(found[0])

    pairings = []
    for source in rows:
        source_id, slug, name, url, fetch_mode, rank, wait, covers_all = source

        if covers_all:
            country_ids = wanted_ids if wanted_ids is not None else [
                row[0] for row in all_countries(conn)
            ]
        else:
            listed = [
                row[0]
                for row in conn.execute(
                    "SELECT country_id FROM source_countries WHERE source_id = %s",
                    (source_id,),
                )
            ]
            country_ids = (
                [c for c in listed if c in wanted_ids]
                if wanted_ids is not None
                else listed
            )

        for country_id in country_ids:
            pairings.append({
                "source_id": source_id,
                "slug": slug,
                "name": name,
                "url": url,
                "fetch_mode": fetch_mode,
                "reliability_rank": rank,
                "wait_seconds": float(wait),
                "country_id": country_id,
            })

    return pairings


def source_inventory(conn) -> list:
    """Every source with its running record. Powers the `list` command."""
    return conn.execute(
        """
        SELECT sources.slug, sources.name, sources.fetch_mode,
               sources.reliability_rank, sources.active,
               sources.last_read_at, sources.documents_count,
               sources.consecutive_failures, sources.last_error,
               sources.applies_to_all_countries,
               COALESCE(
                   (SELECT string_agg(countries.code, ' ' ORDER BY countries.code)
                      FROM source_countries
                      JOIN countries ON countries.id = source_countries.country_id
                     WHERE source_countries.source_id = sources.id),
                   ''
               ) AS country_codes
          FROM sources
         ORDER BY sources.active DESC, sources.reliability_rank, sources.name
        """
    ).fetchall()


def note_successful_read(conn, source_id: int, documents_added: int = 0) -> None:
    """Records that a source was read without trouble."""
    conn.execute(
        """
        UPDATE sources
           SET last_read_at = now(),
               last_error = NULL,
               consecutive_failures = 0,
               documents_count = documents_count + %s
         WHERE id = %s
        """,
        (documents_added, source_id),
    )


def note_failed_read(conn, source_id: int, problem: str) -> None:
    """Records that a source could not be read, and why.

    The count of consecutive failures is what makes a quietly broken
    source visible. One failure is weather; nine in a row means the
    site has changed and nobody noticed.
    """
    conn.execute(
        """
        UPDATE sources
           SET last_error = %s,
               consecutive_failures = consecutive_failures + 1
         WHERE id = %s
        """,
        (str(problem)[:2000], source_id),
    )


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

def content_fingerprint(text: str) -> str:
    """A short signature of a piece of text.

    Used to spot the identical thing arriving twice -- the same wire
    story reposted on six sites, or the same PDF dropped in again. This
    is a cheap exact-match check that runs before any of the expensive
    work, not a judgement about meaning.

    Spacing is flattened first so that the same text reflowed to a
    different line width still counts as the same text.
    """
    flattened = " ".join((text or "").split())
    return hashlib.sha256(flattened.encode("utf-8")).hexdigest()


def already_have_this_text(conn, content_hash: str):
    """Have we already saved a document with exactly this text?"""
    return conn.execute(
        "SELECT id, source_id, origin_ref FROM documents "
        " WHERE content_hash = %s ORDER BY id LIMIT 1",
        (content_hash,),
    ).fetchone()


def save_document(
    conn,
    source_id: int,
    origin_ref: str,
    original_text: str,
    kind: str = "web",
    url: str = None,
    title: str = None,
    reading_run_id=None,
    http_status=None,
    page_count=None,
    published_at=None,
    original_language: str = "en",
    translated_text=None,
    translation_tool=None,
    country_ids=None,
):
    """Saves one document. Returns (id, was_new).

    Two different kinds of "we already have this", both handled:

    - Same address from the same source: we have visited this page
      before, so nothing new happens.
    - Same text, different address: the story was syndicated, or the
      same report was uploaded twice. The document is still saved,
      because the second source is a real additional citation, but it
      is marked as a repeat so the expensive work is not redone on it.
    """
    existing = conn.execute(
        "SELECT id FROM documents WHERE source_id = %s AND origin_ref = %s",
        (source_id, origin_ref),
    ).fetchone()
    if existing:
        return existing[0], False

    content_hash = content_fingerprint(original_text)
    seen_before = already_have_this_text(conn, content_hash)

    row = conn.execute(
        """
        INSERT INTO documents (
            source_id, reading_run_id, kind, url, origin_ref, http_status,
            page_count, published_at, title, original_text, original_language,
            translated_text, translated, translation_tool, content_hash, status
        ) VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s
        ) RETURNING id
        """,
        (
            source_id,
            reading_run_id,
            kind,
            url,
            origin_ref,
            http_status,
            page_count,
            published_at,
            title,
            original_text,
            original_language,
            translated_text,
            bool(translated_text),
            translation_tool,
            content_hash,
            "repeat" if seen_before else "waiting",
        ),
    ).fetchone()
    document_id = row[0]

    for country_id in country_ids or []:
        conn.execute(
            "INSERT INTO document_countries (document_id, country_id, tagged_by) "
            "VALUES (%s, %s, 'source-list') ON CONFLICT DO NOTHING",
            (document_id, country_id),
        )

    return document_id, True


def documents_in_the_other_pile(conn, limit: int = 500) -> list:
    """Documents that matched no category well enough, yet.

    Worth saying again: this is not the bin. These are re-examined
    whenever a category description is reworded, and when enough of them
    look like each other, that is the signal that a category is missing.
    """
    return conn.execute(
        """
        SELECT id, title, origin_ref, fetched_at
          FROM documents
         WHERE status = 'other'
         ORDER BY fetched_at DESC
         LIMIT %s
        """,
        (limit,),
    ).fetchall()


# ---------------------------------------------------------------------------
# Categories and features
# ---------------------------------------------------------------------------

def active_silo_descriptions(conn) -> list:
    """Every category description that has been read, ready for matching."""
    return conn.execute(
        """
        SELECT silos.id, silos.name, silos.slug, silos.depth,
               silo_descriptions.fingerprint
          FROM silo_descriptions
          JOIN silos ON silos.id = silo_descriptions.silo_id
         WHERE silo_descriptions.active
           AND silos.human_approved
           AND silo_descriptions.fingerprint IS NOT NULL
         ORDER BY silos.depth, silos.name
        """
    ).fetchall()


def silo_tree(conn) -> list:
    """Every category, with its parent, ready to print as a tree."""
    return conn.execute(
        """
        SELECT child.id, child.slug, child.name, child.depth,
               parent.name AS parent_name, child.human_approved,
               (SELECT count(*) FROM features WHERE features.silo_id = child.id)
                   AS feature_count
          FROM silos child
          LEFT JOIN silos parent ON parent.id = child.parent_silo_id
         ORDER BY COALESCE(parent.name, child.name), child.depth, child.name
        """
    ).fetchall()


def features_in_silo(conn, silo_id: int) -> list:
    return conn.execute(
        "SELECT id, slug, name, value_type, unit, scope FROM features "
        " WHERE silo_id = %s ORDER BY name",
        (silo_id,),
    ).fetchall()


def find_feature(conn, silo_slug: str, feature_slug: str):
    return conn.execute(
        """
        SELECT features.id, features.name, features.value_type, features.unit
          FROM features
          JOIN silos ON silos.id = features.silo_id
         WHERE silos.slug = %s AND features.slug = %s
        """,
        (silo_slug, feature_slug),
    ).fetchone()
