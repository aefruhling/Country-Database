"""
Loads the starting set of countries, categories, and things to track.

    python -m db.seed_pilot

Safe to run repeatedly -- it only adds what is not already there, and it
never overwrites a category description someone has since reworded.

WHY A SMALL STARTING SET RATHER THAN EVERYTHING
The cut-off numbers that decide "does this document belong in this
category" have to be worked out from real results, and that means running
a narrow, well-understood slice first. China with two categories is that
slice. Adding forty countries before the cut-offs are measured would just
produce forty countries' worth of results nobody can trust.

THE FOUR COUNTRIES ARE CHINA, RUSSIA, IRAN AND NORTH KOREA.

That set happens to give us something the calibration step needs anyway,
at no extra cost. Cut-offs worked out only on a well-covered country tend
to fail quietly on a thinly-covered one, so a good test set needs both
kinds. China and Russia are heavily covered; NORTH KOREA IS THE THIN ONE,
and genuinely so rather than artificially. Checking the numbers against
North Korea before trusting them broadly is the whole of that test.

CATEGORY DESCRIPTIONS ARE WRITTEN AS PLAIN SENTENCES, not lists of
keywords. Two independent reasons: the model family reads sentences
considerably better, and measuring it on our own files during setup
showed sentences scoring roughly twice as high as an equivalent keyword
list. See the note at the top of funnel/cross_encoder.py.
"""

import sys

from db import connection
from db.countries_reference import code_for

# --- Countries -------------------------------------------------------------
#
# The last one is deliberately a country we expect thin coverage on. See
# the note above.
PILOT_COUNTRIES = [
    ("China", "Asia"),
    ("Russia", "Europe/Asia"),
    ("Iran", "Middle East"),
    ("North Korea", "Asia"),
]


# --- Categories ------------------------------------------------------------
#
# (identifier, display name, parent identifier or None, description)
PILOT_SILOS = [
    (
        "military", "Military", None,
        "This is about armed forces, defence spending, weapons systems, "
        "military exercises, troop numbers and war fighting capability."
    ),
    (
        "military-naval", "Naval", "military",
        "This is about navies and sea power: warships, destroyers, frigates, "
        "aircraft carriers, submarines, shipyards, naval bases, fleet size "
        "and tonnage, and maritime patrol."
    ),
    (
        "military-air", "Air", "military",
        "This is about air forces and air power: fighter aircraft, bombers, "
        "military transport planes, drones and unmanned aircraft, air bases, "
        "air defence systems and radar."
    ),
    (
        "military-land", "Land", "military",
        "This is about ground forces and land warfare: army units, tanks and "
        "armoured vehicles, artillery, infantry, missiles fired from land, "
        "and military bases on land."
    ),
    (
        "technology", "Technology", None,
        "This is about technology and industrial capability: research and "
        "development, manufacturing, engineering, patents, scientific "
        "institutes and technical standards."
    ),
    (
        "technology-semiconductors", "Semiconductors", "technology",
        "This is about computer chips and the making of them: semiconductor "
        "fabrication plants, lithography machines, chip design, wafer "
        "production, export controls on chip equipment and packaging."
    ),
    (
        "technology-ai-compute", "AI and computing", "technology",
        "This is about artificial intelligence and large scale computing: "
        "machine learning models, training runs, data centres, "
        "supercomputers, graphics processors used for computation, and "
        "the electricity and cooling they need."
    ),
]


# --- Things we track -------------------------------------------------------
#
# (category, identifier, display name, kind of value, unit, scope)
#
# "kind of value" is what makes a real change tellable from the same story
# reported twice. A tonnage that moves from 1.7 million to 1.9 million is
# news; the same 1.7 million reported by a second outlet is not. Without a
# declared kind, both look like similar text and one of them gets thrown
# away.
PILOT_FEATURES = [
    ("military-naval", "surface_fleet_tonnage",
     "Surface fleet tonnage", "decimal", "tonnes", "country"),
    ("military-naval", "carrier_hull_count",
     "Aircraft carriers in service", "count", "hulls", "country"),
    ("military-naval", "attack_submarine_count",
     "Nuclear attack submarines", "count", "hulls", "country"),
    ("military-naval", "shipyard_capacity",
     "Naval shipbuilding capacity", "text", None, "country"),

    ("military-air", "fighter_aircraft_count",
     "Combat aircraft in service", "count", "aircraft", "country"),
    ("military-air", "air_defence_posture",
     "Air defence posture", "text", None, "country"),

    ("military-land", "active_ground_personnel",
     "Active ground force personnel", "count", "people", "country"),

    ("technology-semiconductors", "leading_node_nm",
     "Most advanced chip size in production", "decimal", "nanometres", "country"),
    ("technology-semiconductors", "fab_count",
     "Semiconductor plants in operation", "count", "plants", "country"),
    ("technology-semiconductors", "lithography_access",
     "Access to advanced lithography", "text", None, "country"),

    ("technology-ai-compute", "installed_accelerators",
     "Installed AI processors", "count", "processors", "country"),
    ("technology-ai-compute", "datacentre_power",
     "Data centre power capacity", "decimal", "megawatts", "country"),

    # Two things that belong to nobody in particular. A step forward in
    # chip manufacturing is not Chinese or American, it simply happened --
    # so it is recorded once, with no country, and each country's own
    # entries point at it rather than each keeping their own copy.
    ("technology-semiconductors", "global_leading_node",
     "Most advanced chip size anywhere", "decimal", "nanometres", "general"),
    ("technology-ai-compute", "global_largest_training_run",
     "Largest known training run", "decimal", "operations", "general"),
]


def _add_countries(conn) -> int:
    added = 0
    for name, region in PILOT_COUNTRIES:
        code = code_for(name)
        existing = conn.execute(
            "SELECT id FROM countries WHERE code = %s", (code,)
        ).fetchone()
        if existing:
            # Fill in a region if the country was created earlier by the
            # source list, which does not know about regions.
            conn.execute(
                "UPDATE countries SET region = COALESCE(region, %s) WHERE id = %s",
                (region, existing[0]),
            )
            continue
        conn.execute(
            "INSERT INTO countries (code, name, region) VALUES (%s, %s, %s)",
            (code, name, region),
        )
        added += 1
    return added


def _add_silos(conn) -> tuple:
    """Adds categories and their descriptions. Returns (categories, descriptions)."""
    silo_ids = {}
    added_silos = 0
    added_descriptions = 0

    for slug, name, parent_slug, description in PILOT_SILOS:
        parent_id = silo_ids.get(parent_slug) if parent_slug else None
        depth = 1 if parent_slug is None else 2

        existing = conn.execute(
            "SELECT id FROM silos WHERE slug = %s", (slug,)
        ).fetchone()

        if existing:
            silo_ids[slug] = existing[0]
        else:
            silo_ids[slug] = conn.execute(
                """
                INSERT INTO silos (slug, name, parent_silo_id, depth,
                                   human_approved, suggested_by)
                     VALUES (%s, %s, %s, %s, true, 'human')
                  RETURNING id
                """,
                (slug, name, parent_id, depth),
            ).fetchone()[0]
            added_silos += 1

        # Only inserted if absent. Never updated: somebody may have
        # reworded it since, and quietly replacing their wording with the
        # original would undo their work AND trigger a pointless re-check
        # of everything set aside as "other".
        has_description = conn.execute(
            "SELECT 1 FROM silo_descriptions WHERE silo_id = %s", (silo_ids[slug],)
        ).fetchone()
        if not has_description:
            conn.execute(
                "INSERT INTO silo_descriptions (silo_id, description_text) "
                "VALUES (%s, %s)",
                (silo_ids[slug], description),
            )
            added_descriptions += 1

    return added_silos, added_descriptions


def _add_features(conn) -> int:
    added = 0
    for silo_slug, slug, name, value_type, unit, scope in PILOT_FEATURES:
        silo = conn.execute(
            "SELECT id FROM silos WHERE slug = %s", (silo_slug,)
        ).fetchone()
        if not silo:
            continue

        existing = conn.execute(
            "SELECT id FROM features WHERE silo_id = %s AND slug = %s",
            (silo[0], slug),
        ).fetchone()
        if existing:
            continue

        conn.execute(
            """
            INSERT INTO features (silo_id, slug, name, value_type, unit, scope)
                 VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (silo[0], slug, name, value_type, unit, scope),
        )
        added += 1
    return added


def load_pilot_data() -> dict:
    """Loads the starting set. Returns a summary of what was added."""
    with connection() as conn:
        countries = _add_countries(conn)
        silos, descriptions = _add_silos(conn)
        features = _add_features(conn)

    return {
        "countries": countries,
        "categories": silos,
        "descriptions": descriptions,
        "features": features,
    }


def show_what_we_track() -> None:
    """Prints the categories and what is tracked under each."""
    from db.queries import all_countries, features_in_silo, silo_tree

    with connection() as conn:
        countries = all_countries(conn)
        print(f"\nCountries ({len(countries)}):")
        for _id, code, name in countries:
            print(f"  {code}  {name}")

        print("\nCategories and what we track under each:\n")
        for row in silo_tree(conn):
            silo_id, slug, name, depth, parent_name, approved, feature_count = row
            indent = "  " * depth
            pending = "" if approved else "   (waiting for approval)"
            print(f"{indent}{name}{pending}")
            for _fid, _fslug, fname, value_type, unit, scope in features_in_silo(
                conn, silo_id
            ):
                measure = f"{value_type}"
                if unit:
                    measure += f" in {unit}"
                where = " [not country-specific]" if scope == "general" else ""
                print(f"{indent}  - {fname}  ({measure}){where}")
            print()


if __name__ == "__main__":
    print("Loading the starting set.\n")
    try:
        summary = load_pilot_data()
        print(f"  countries added:            {summary['countries']}")
        print(f"  categories added:           {summary['categories']}")
        print(f"  category descriptions added:{summary['descriptions']:>3}")
        print(f"  things to track added:      {summary['features']}")
        if not any(summary.values()):
            print("\nEverything was already there. Nothing to do.")
        show_what_we_track()
        print("Next: read the category descriptions with  python backfill.py all\n")
    except Exception as problem:
        print(f"\n{problem}", file=sys.stderr)
        sys.exit(1)
