"""Everything to do with storing and reading the information.

The pieces:

    connection.py   getting hold of the database, and saying which one
    schema.py       creating every table (safe to run repeatedly)
    fingerprints.py turning text fingerprints into something storable
    history.py      adding dated entries and asking what the situation is
    queries.py      the everyday questions, including which sources to read
    seed_pilot.py   loading the starting set of countries and categories
"""

from db.connection import connection

# A NOTE FOR ANYONE WRITING CODE HERE: the line above puts the
# connection() FUNCTION under the name "connection" in this package,
# which is also the name of the file it came from. So:
#
#     from db import connection          -> the function
#     from db.connection import close    -> from the file
#
# The first is what almost everything wants, and reads well:
#
#     with connection() as conn:
#         ...
#
# If you need something else out of that file, import it from
# db.connection directly rather than going through the package.

__all__ = ["connection"]
