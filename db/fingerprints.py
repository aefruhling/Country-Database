"""
Saving and reading the text fingerprints.

A fingerprint is a list of 384 numbers that captures what a piece of
text is about. Two texts about the same thing produce similar lists.
That is the whole trick behind "find me things like this".

This file is small on purpose. It exists so that no other file has to
know how fingerprints are physically stored -- if that ever changes,
this is the only place to fix.
"""

import numpy as np

import config


class FingerprintWrongSize(Exception):
    """A fingerprint came back the wrong length to be usable."""


def to_storage(fingerprint) -> np.ndarray:
    """Prepares a fingerprint to be saved.

    Checks the length rather than trusting it. A fingerprint of the
    wrong size is not slightly wrong, it is meaningless -- it would
    compare against everything at random. Better to stop here than to
    save it and wonder later why results look arbitrary.
    """
    array = np.asarray(fingerprint, dtype=np.float32)
    if array.shape != (config.FINGERPRINT_SIZE,):
        raise FingerprintWrongSize(
            f"Expected {config.FINGERPRINT_SIZE} numbers, got "
            f"{array.shape}. This is not a usable fingerprint."
        )
    return array


def from_storage(stored):
    """Turns a saved fingerprint back into numbers.

    Returns nothing at all if the value is missing or unusable, rather
    than a list of zeros. Zeros would look like a real fingerprint that
    happens to match nothing, which is impossible to tell apart from a
    genuine poor match -- and that confusion is exactly what makes this
    kind of problem take a week to find.
    """
    if stored is None:
        return None
    try:
        array = np.asarray(stored, dtype=np.float32)
    except (ValueError, TypeError):
        return None
    if array.shape != (config.FINGERPRINT_SIZE,):
        return None
    return array


def how_similar(one, other) -> float:
    """How alike two fingerprints are.

    1.0 means identical, 0.0 means unrelated, and negative numbers mean
    actively opposite.

    NEGATIVE NUMBERS ARE KEPT AS THEY ARE, not rounded up to zero.
    "This is the opposite of what we are looking for" is real
    information, and flattening it to zero throws it away while making
    the result indistinguishable from "no particular relationship".
    (The skills-dashboard project makes the same point at length, having
    measured a real case of it.)
    """
    a = np.asarray(one, dtype=np.float32)
    b = np.asarray(other, dtype=np.float32)
    size_a = float(np.linalg.norm(a))
    size_b = float(np.linalg.norm(b))
    if size_a <= 0 or size_b <= 0:
        return 0.0
    return float(np.dot(a, b) / (size_a * size_b))


def save_document_fingerprint(conn, document_id: int, fingerprint) -> None:
    """Attaches a fingerprint to a document, stamped with the model version."""
    conn.execute(
        "UPDATE documents SET fingerprint = %s, fingerprint_version = %s "
        "WHERE id = %s",
        (to_storage(fingerprint), config.FAST_READER_VERSION, document_id),
    )


def save_description_fingerprint(conn, description_id: int, fingerprint) -> None:
    """Attaches a fingerprint to a category description."""
    conn.execute(
        "UPDATE silo_descriptions SET fingerprint = %s, fingerprint_version = %s "
        "WHERE id = %s",
        (to_storage(fingerprint), config.FAST_READER_VERSION, description_id),
    )


def documents_needing_fingerprints(conn, limit: int = 500) -> list:
    """Documents that have no usable fingerprint yet.

    "No usable fingerprint" covers two cases, and the second is the one
    worth explaining. Either the document has never been read, OR it was
    read by an older version of the model. A fingerprint from a
    different model version cannot be compared with a current one --
    they are two different measuring systems -- so it counts as missing
    and gets redone.

    Neither older project recorded which model produced a fingerprint,
    and both have long notes about scores mysteriously becoming
    incomparable. This is the piece that was missing.
    """
    return conn.execute(
        """
        SELECT id, title, original_text
          FROM documents
         WHERE fingerprint IS NULL
            OR fingerprint_version IS DISTINCT FROM %s
         ORDER BY id
         LIMIT %s
        """,
        (config.FAST_READER_VERSION, limit),
    ).fetchall()


def descriptions_needing_fingerprints(conn) -> list:
    """Category descriptions that need reading, for the same two reasons."""
    return conn.execute(
        """
        SELECT silo_descriptions.id,
               silo_descriptions.silo_id,
               silos.name,
               silo_descriptions.description_text
          FROM silo_descriptions
          JOIN silos ON silos.id = silo_descriptions.silo_id
         WHERE silo_descriptions.active
           AND (silo_descriptions.fingerprint IS NULL
                OR silo_descriptions.fingerprint_version IS DISTINCT FROM %s)
         ORDER BY silo_descriptions.silo_id
        """,
        (config.FAST_READER_VERSION,),
    ).fetchall()


def find_similar_documents(
    conn, fingerprint, limit: int = 20, country_id=None, exclude_document_id=None
) -> list:
    """Documents that look like this one, most similar first.

    Narrow it to one country when you can. It is both faster and more
    accurate: two unrelated countries can produce genuinely similar
    text, and comparing across all of them invites false matches.

    Only returns documents fingerprinted by the CURRENT model version,
    for the reason given above -- mixing versions compares two different
    measuring systems and the numbers would be meaningless.
    """
    conditions = [
        "documents.fingerprint IS NOT NULL",
        "documents.fingerprint_version = %(version)s",
    ]
    values = {
        "target": to_storage(fingerprint),
        "version": config.FAST_READER_VERSION,
        "limit": limit,
    }

    if exclude_document_id is not None:
        conditions.append("documents.id <> %(exclude)s")
        values["exclude"] = exclude_document_id

    if country_id is not None:
        conditions.append(
            "EXISTS (SELECT 1 FROM document_countries"
            "         WHERE document_countries.document_id = documents.id"
            "           AND document_countries.country_id = %(country)s)"
        )
        values["country"] = country_id

    # "<=>" asks the database for cosine distance, which is the same
    # measurement as how_similar() above, expressed as a distance
    # instead of a likeness: 0 means identical. Subtracting from 1 turns
    # it back into a likeness so callers only ever see one convention.
    return conn.execute(
        f"""
        SELECT documents.id,
               documents.title,
               documents.origin_ref,
               1 - (documents.fingerprint <=> %(target)s) AS similarity
          FROM documents
         WHERE {" AND ".join(conditions)}
         ORDER BY documents.fingerprint <=> %(target)s
         LIMIT %(limit)s
        """,
        values,
    ).fetchall()
