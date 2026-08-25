"""
Shared setup for the tests.

The tests run against a SEPARATE database (country_db_test) so they can
create and destroy whatever they like without touching real work. That
database is created by the setup instructions in the README.

Note the ordering below: the environment has to be pointed at the test
database BEFORE anything from the project is imported, because settings
are read once when config.py is first loaded. Importing first and setting
afterwards would quietly run the whole test suite against real data.
"""

import os

os.environ["DATABASE_URL"] = ""          # never use a shared database in tests
os.environ["DATABASE_URL_LOCAL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://country_db:local_dev_only@localhost:5433/country_db_test",
)

import pytest  # noqa: E402

# Imported straight from db.connection rather than from db. The package
# re-exports the connection() function under its own name, which shadows
# the module of the same name -- so "from db import connection" gives you
# the function, not the module.
from db.connection import close as close_connections  # noqa: E402
from db.connection import connection as open_connection  # noqa: E402
from db.schema import set_up_database  # noqa: E402

# Everything the tests are allowed to empty between runs. Ordered so that
# things pointing at other things are cleared first.
TABLES_TO_EMPTY = [
    "calibration_examples",
    "new_silo_proposal_members",
    "new_silo_proposals",
    "ai_calls",
    "duplicate_checks",
    "decisions",
    "silo_match_scores",
    "description_recheck_jobs",
    "silo_descriptions",
    "entry_sources",
    "entry_silos",
    "entries",
    "document_countries",
    "documents",
    "reading_runs",
    "source_uploads",
    "source_countries",
    "sources",
    "features",
    "silos",
    "countries",
]


@pytest.fixture(scope="session", autouse=True)
def prepare_test_database():
    """Creates the tables once, before any test runs."""
    try:
        set_up_database(verbose=False)
    except Exception as problem:
        pytest.exit(
            f"Could not prepare the test database.\n\n{problem}\n\n"
            "Create it first:\n"
            "  docker exec country_db psql -U country_db -d postgres "
            "-c 'CREATE DATABASE country_db_test;'",
            returncode=1,
        )
    yield
    close_connections()


@pytest.fixture
def conn():
    """A connection to an empty database. Emptied again afterwards."""
    with open_connection() as connection:
        _empty(connection)
        yield connection
        _empty(connection)


def _empty(connection):
    connection.execute(
        "TRUNCATE " + ", ".join(TABLES_TO_EMPTY) + " RESTART IDENTITY CASCADE"
    )


@pytest.fixture
def a_country(conn):
    """One country to hang test data off."""
    return conn.execute(
        "INSERT INTO countries (code, name) VALUES ('CHN', 'China') RETURNING id"
    ).fetchone()[0]


@pytest.fixture
def a_feature(conn):
    """One category and one numeric thing to track inside it."""
    silo_id = conn.execute(
        "INSERT INTO silos (slug, name, depth, human_approved) "
        "VALUES ('military', 'Military', 1, true) RETURNING id"
    ).fetchone()[0]
    return conn.execute(
        """
        INSERT INTO features (silo_id, slug, name, value_type, unit)
             VALUES (%s, 'fleet_tonnage', 'Fleet tonnage', 'decimal', 'tonnes')
          RETURNING id
        """,
        (silo_id,),
    ).fetchone()[0]


@pytest.fixture
def a_source(conn):
    """One source, so documents have something to belong to."""
    return conn.execute(
        """
        INSERT INTO sources (slug, name, url, reliability_rank)
             VALUES ('test-source', 'Test Source', 'https://example.org/', 3)
          RETURNING id
        """
    ).fetchone()[0]
