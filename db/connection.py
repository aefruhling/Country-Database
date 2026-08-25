"""
Getting a connection to the database.

There can be two databases: a shared team one and one on your own
computer. We try the shared one first and fall back to the local one if
it cannot be reached.

THE ONE THING TO KNOW: whichever database we end up using is printed
when the project starts, with the password hidden:

    Using database: local  postgresql://***@localhost:5433/country_db

Read that line before investigating missing data. The war-timeline
project's own notes call "the database silently switched under you"
their single worst recurring problem: nothing was deleted, they were
just looking at the other database. Printing it costs one line and
prevents an afternoon.

TWO DESIGN CHOICES WORTH KNOWING ABOUT:

1. Once the shared database has failed, we stop asking for the rest of
   the run. The war-timeline project waited three seconds before every
   single write, which turned loading two hundred rows into an eleven
   minute job. We wait once. To try again, restart, or call
   forget_that_the_shared_database_failed().

2. Connections are borrowed from a small pool and given back, rather
   than opened fresh each time. Opening a connection is slow, and this
   project does its work in batches.
"""

import re
import sys
import threading

import psycopg
from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

import config

# Filled in the first time anyone asks for a connection.
_pool = None
_active_url = None
_active_label = None

# Set to True once the shared database has failed. See choice 1 above.
_shared_database_gave_up = False

# Guards the above while several things run at once.
_lock = threading.Lock()


def hide_password(url: str) -> str:
    """Makes a database address safe to print or paste into a chat.

    postgresql://someone:secret@host:5433/country_db
      becomes
    postgresql://***@host:5433/country_db
    """
    if not url:
        return "(not set)"
    return re.sub(r"//[^@/]+@", "//***@", url)


class NoDatabaseConfigured(Exception):
    """Neither database address was filled in."""


def _prepare_connection(conn) -> None:
    """Runs once per new connection, before anyone uses it.

    Teaches this connection how to hand text fingerprints back and forth
    as real values rather than as strings we would have to unpack
    ourselves.

    If the fingerprint add-on is not available, we carry on without the
    convenience rather than refusing to connect. Something has to be
    able to connect in order to switch the add-on on in the first place,
    and db/schema.py is what reports the problem properly -- with
    instructions -- rather than a bare failure from in here.
    """
    try:
        register_vector(conn)
    except Exception:
        pass


def _switch_on_fingerprint_addon(url: str, timeout: int) -> None:
    """Switches on the fingerprint add-on, if we are allowed to.

    Deliberately BEFORE the pool is built. Connections need to be taught
    about fingerprints as they are opened, and they cannot be taught
    about a type the database does not have yet -- so the very first
    connection has to do this before any others are made.

    A failure here is ignored on purpose. Either the add-on is missing
    and we lack permission to add it, in which case db/schema.py says so
    with instructions, or it is already there and there was nothing to
    do.
    """
    try:
        with psycopg.connect(url, connect_timeout=timeout, autocommit=True) as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    except Exception:
        pass


def _try_to_open(url: str, timeout: int) -> None:
    """Opens one connection to check the address actually works.

    Deliberately a real connection and not a guess. An address can look
    perfect and still point at a machine that is switched off.
    """
    with psycopg.connect(url, connect_timeout=timeout) as conn:
        conn.execute("SELECT 1")


def _choose_database() -> tuple:
    """Works out which database to use, and says so out loud. Once."""
    global _shared_database_gave_up

    shared = config.SHARED_DATABASE_URL
    local = config.LOCAL_DATABASE_URL

    if not shared and not local:
        raise NoDatabaseConfigured(
            "No database address is set.\n\n"
            "Open the file named .env in the project folder and fill in\n"
            "either DATABASE_URL (the shared team database) or\n"
            "DATABASE_URL_LOCAL (a database on this computer).\n\n"
            "If you do not have a .env file yet, make a copy of\n"
            ".env.example and rename the copy to .env -- it has\n"
            "instructions inside it."
        )

    if shared and not _shared_database_gave_up:
        try:
            _try_to_open(shared, config.DATABASE_CONNECT_TIMEOUT)
            return shared, "shared"
        except Exception as problem:
            # Not a crash. Falling back to the local database is the
            # designed behaviour -- but it is announced, never silent,
            # because quietly using a different database is exactly the
            # failure this module exists to prevent.
            _shared_database_gave_up = True
            print(
                f"Could not reach the shared database "
                f"({hide_password(shared)}): {problem}",
                file=sys.stderr,
            )
            if local:
                print("Falling back to the database on this computer.", file=sys.stderr)

    if not local:
        raise NoDatabaseConfigured(
            f"The shared database ({hide_password(shared)}) could not be "
            "reached, and there is no local database set as a fallback.\n\n"
            "Either fix DATABASE_URL, or set DATABASE_URL_LOCAL in your "
            ".env file."
        )

    _try_to_open(local, config.DATABASE_CONNECT_TIMEOUT)
    return local, "local"


def _get_pool() -> ConnectionPool:
    """The pool of reusable connections, created the first time it's needed."""
    global _pool, _active_url, _active_label

    with _lock:
        if _pool is not None:
            return _pool

        url, label = _choose_database()
        _active_url, _active_label = url, label

        print(f"Using database: {label}  {hide_password(url)}")

        _switch_on_fingerprint_addon(url, config.DATABASE_CONNECT_TIMEOUT)

        _pool = ConnectionPool(
            url,
            min_size=1,
            max_size=8,
            timeout=30,
            configure=_prepare_connection,
            open=True,
            kwargs={"connect_timeout": config.DATABASE_CONNECT_TIMEOUT},
        )
        return _pool


def connection():
    """Borrows a connection. Give it back by using it inside `with`.

        with connection() as conn:
            conn.execute(...)

    Anything that goes wrong inside the `with` block undoes the whole
    block, so a half-finished job never gets left behind.
    """
    return _get_pool().connection()


def which_database() -> str:
    """'shared' or 'local'. Blank until the first connection is made."""
    return _active_label or ""


def database_address_for_display() -> str:
    """The address we are using, with the password hidden."""
    return hide_password(_active_url or "")


def forget_that_the_shared_database_failed() -> None:
    """Allows one more attempt at the shared database.

    Only useful if you have just fixed whatever was wrong with it and
    do not want to restart. Closes the current pool, so the next request
    starts the choice over from the top.
    """
    global _pool, _active_url, _active_label, _shared_database_gave_up
    with _lock:
        if _pool is not None:
            _pool.close()
        _pool = None
        _active_url = None
        _active_label = None
        _shared_database_gave_up = False


def close() -> None:
    """Shuts the pool down. Worth calling at the end of a script."""
    global _pool, _active_url, _active_label
    with _lock:
        if _pool is not None:
            _pool.close()
        _pool = None
        _active_url = None
        _active_label = None
