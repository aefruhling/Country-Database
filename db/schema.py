"""
Creates every table in the database.

Run it with:

    python -m db.schema

It is safe to run as often as you like. Anything that already exists is
left alone, so this is also how you pick up new tables after an update.
Nothing in here ever deletes or empties anything.

HOW THE INFORMATION IS ORGANISED

    countries
      -> silos                 the categories: military, and under it naval
           -> features         what we actually track: submarine fleet tonnage
                -> entries     one dated observation, never overwritten

    sources                    the websites and reports we read, mirrored
                               from scrapers/sources.yaml
      -> documents             every page and PDF we have read, kept in full
           -> entries          what we concluded from them, with citations

THE RULE THAT MATTERS MOST: entries are never edited. New information
means a new dated entry that notes which earlier one it replaces. The
database itself refuses to change an existing entry, so this holds even
if something tries. "What is the situation now" is a question we ask,
not a value we keep painting over.
"""

import sys

import psycopg

from db.connection import connection

# ---------------------------------------------------------------------------
# The fingerprint add-on
#
# This is the piece that makes "find me things that look like this" fast.
# Without it nothing else here can be created, so we check for it first
# and say exactly what to do about it.
# ---------------------------------------------------------------------------

MISSING_ADDON_MESSAGE = """
The database is missing the piece that stores text fingerprints
("pgvector"). Everything in this project depends on it, so we have
stopped rather than carrying on without it.

If you are using the Docker setup from the README, the add-on is
already included and this usually means you are pointed at a
DIFFERENT database. Check the "Using database:" line printed above.

If you are using a database someone else set up, ask them to run:

    CREATE EXTENSION vector;

The underlying error was:
%s
"""


def _turn_on_fingerprint_addon(conn) -> None:
    try:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    except psycopg.Error as problem:
        raise RuntimeError(MISSING_ADDON_MESSAGE % problem) from problem


# ---------------------------------------------------------------------------
# The tables
#
# Each entry below is (name, SQL). The name is only used for progress
# messages and for the record of what has been applied.
#
# Every statement is written so that running it twice is harmless.
# ---------------------------------------------------------------------------

SETUP_STEPS = [
    # -----------------------------------------------------------------
    ("record of setup steps", """
        CREATE TABLE IF NOT EXISTS setup_steps (
            name        text PRIMARY KEY,
            applied_at  timestamptz NOT NULL DEFAULT now()
        )
    """),

    # --- The filing system -------------------------------------------
    ("countries", """
        CREATE TABLE IF NOT EXISTS countries (
            id          serial PRIMARY KEY,
            -- The standard three-letter code (CHN, RUS, IRN). We file by
            -- code rather than name so "China" and "PRC" can never split
            -- into two separate histories by accident.
            code        char(3) NOT NULL UNIQUE,
            name        text    NOT NULL,
            region      text,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """),

    ("silos", """
        CREATE TABLE IF NOT EXISTS silos (
            id              serial PRIMARY KEY,
            slug            text NOT NULL UNIQUE,
            name            text NOT NULL,
            -- Empty for a top-level category; otherwise the category
            -- this one sits inside. "naval" points at "military".
            parent_silo_id  integer REFERENCES silos(id),
            depth           smallint NOT NULL CHECK (depth BETWEEN 1 AND 3),
            -- False while this is only a suggestion. The system will
            -- propose new categories; a person signs them off.
            human_approved  boolean NOT NULL DEFAULT false,
            suggested_by    text NOT NULL DEFAULT 'human'
                            CHECK (suggested_by IN ('human', 'ai')),
            notes           text,
            created_at      timestamptz NOT NULL DEFAULT now(),
            -- A top-level category has no parent, and anything deeper
            -- must have one. Stated here so it cannot drift.
            CONSTRAINT depth_matches_parent
                CHECK ((depth = 1) = (parent_silo_id IS NULL))
        )
    """),
    ("silos: find children quickly", """
        CREATE INDEX IF NOT EXISTS silos_by_parent ON silos(parent_silo_id)
    """),

    ("features", """
        CREATE TABLE IF NOT EXISTS features (
            id          serial PRIMARY KEY,
            silo_id     integer NOT NULL REFERENCES silos(id),
            slug        text NOT NULL,
            name        text NOT NULL,
            description text,
            -- 'country' for things measured per country. 'general' for
            -- facts that belong to nobody in particular, such as an
            -- advance in chip manufacturing.
            scope       text NOT NULL DEFAULT 'country'
                        CHECK (scope IN ('country', 'general')),
            -- What kind of value this feature holds, if it holds one at
            -- all. This is what lets us tell a real change in a number
            -- from the same story reported twice.
            value_type  text NOT NULL DEFAULT 'text'
                        CHECK (value_type IN ('text', 'count', 'integer',
                                              'decimal', 'percent',
                                              'currency', 'date')),
            unit        text,
            -- Optional. Describes the shape of the numbers we expect, so
            -- an extracted value can be checked rather than trusted.
            value_shape jsonb,
            human_approved boolean NOT NULL DEFAULT true,
            created_at  timestamptz NOT NULL DEFAULT now(),
            UNIQUE (silo_id, slug)
        )
    """),

    # --- Where information comes from ---------------------------------
    ("sources", """
        CREATE TABLE IF NOT EXISTS sources (
            id          serial PRIMARY KEY,
            slug        text NOT NULL UNIQUE,
            name        text NOT NULL,
            url         text,

            -- 'page'     an ordinary web page
            -- 'rendered' a web page that needs a browser to fill itself in
            -- 'pdf'      a report file somebody dropped in
            -- 'by_hand'  a source we are allowed to READ but not to visit
            --            automatically. We never fetch it; its reports are
            --            downloaded by a person and dropped into
            --            sources/uploads/ like any other PDF.
            -- 'imported' a source we cannot REACH from here at all. Its pages
            --            are collected by a separate tool that can reach it,
            --            exported to a file, and imported. The citation is
            --            still the original web address.
            fetch_mode  text NOT NULL DEFAULT 'page'
                        CHECK (fetch_mode IN ('page', 'rendered', 'pdf', 'by_hand',
                                              'imported')),

            -- 1 = most trusted, 5 = least. Set by a person in
            -- scrapers/sources.yaml. Never calculated.
            reliability_rank smallint NOT NULL DEFAULT 3
                             CHECK (reliability_rank BETWEEN 1 AND 5),

            -- True for wire services and similar, which apply to every
            -- country. Saves listing two hundred countries by hand.
            applies_to_all_countries boolean NOT NULL DEFAULT false,

            wait_seconds numeric NOT NULL DEFAULT 3,

            -- False once removed from the source list. We stop reading
            -- from it; everything already saved from it stays put,
            -- because older entries cite it.
            active      boolean NOT NULL DEFAULT true,
            notes       text,

            -- Below here is the database's own running record. The
            -- source list file never writes to these and a sync never
            -- wipes them.
            last_read_at         timestamptz,
            last_error           text,
            consecutive_failures integer NOT NULL DEFAULT 0,
            documents_count      integer NOT NULL DEFAULT 0,
            synced_at            timestamptz NOT NULL DEFAULT now()
        )
    """),

    ("which sources cover which countries", """
        CREATE TABLE IF NOT EXISTS source_countries (
            source_id   integer NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
            country_id  integer NOT NULL REFERENCES countries(id),
            PRIMARY KEY (source_id, country_id)
        )
    """),

    ("uploaded PDF files", """
        CREATE TABLE IF NOT EXISTS source_uploads (
            id              serial PRIMARY KEY,
            source_id       integer NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
            file_name       text NOT NULL UNIQUE,
            -- A fingerprint of the file itself, so dropping the same
            -- report in twice is recognised rather than imported twice.
            file_hash       text,
            page_count      integer,
            published_at    date,
            -- Which tool got the text out, for when results look odd.
            extraction_tool text,
            -- True when the PDF turned out to be photographs of pages
            -- with no readable text. Nothing is imported in that case;
            -- this flag is the to-do list for adding text recognition.
            needs_ocr       boolean NOT NULL DEFAULT false,
            ingested_at     timestamptz
        )
    """),

    ("reading runs", """
        CREATE TABLE IF NOT EXISTS reading_runs (
            id                  serial PRIMARY KEY,
            -- 'sweep'    the slow, wide, monthly pass
            -- 'targeted' one country, in a hurry, because something happened
            mode                text NOT NULL CHECK (mode IN ('sweep', 'targeted')),
            requested_countries text[],
            requested_silos     text[],
            started_at          timestamptz NOT NULL DEFAULT now(),
            finished_at         timestamptz,
            documents_read      integer NOT NULL DEFAULT 0,
            status              text NOT NULL DEFAULT 'running'
                                CHECK (status IN ('running', 'finished', 'failed'))
        )
    """),

    ("documents", """
        CREATE TABLE IF NOT EXISTS documents (
            id              serial PRIMARY KEY,
            source_id       integer NOT NULL REFERENCES sources(id),
            reading_run_id  integer REFERENCES reading_runs(id),

            -- 'web' or 'pdf'. Everything below this point is the same
            -- either way, which is the whole point: nothing downstream
            -- needs to know how the text arrived.
            kind            text NOT NULL DEFAULT 'web'
                            CHECK (kind IN ('web', 'pdf')),

            -- Empty for a PDF, which has no web address.
            url             text,
            -- The web address OR the file name. Never empty, because
            -- every document has to be citable somehow.
            origin_ref      text NOT NULL,

            fetched_at      timestamptz NOT NULL DEFAULT now(),
            http_status     integer,
            page_count      integer,
            published_at    date,
            title           text,

            -- The text as published, in its original language. This is
            -- what we cite.
            original_text     text NOT NULL,
            original_language text NOT NULL DEFAULT 'en',
            -- A translation, if one was needed. Kept alongside rather
            -- than replacing the original, and clearly marked, so
            -- translated material can be held to a higher bar until we
            -- have shown it is as reliable.
            translated_text   text,
            translated        boolean NOT NULL DEFAULT false,
            translation_tool  text,

            -- A fingerprint of the text itself. Catches the same wire
            -- story reposted on six sites, and the same PDF dropped in
            -- twice, cheaply -- before any of the expensive work.
            content_hash    text NOT NULL,

            -- The meaning fingerprint, used to find similar documents.
            -- Empty until the fast reader has been over it.
            fingerprint     vector(384),
            -- Which version of the model produced that fingerprint.
            -- If we ever change models, everything carrying the old
            -- label is automatically on the list to be redone, and
            -- nothing gets silently compared across the change.
            fingerprint_version text,

            -- 'waiting'   not looked at yet
            -- 'repeat'    the same text as a document we already have
            -- 'filed'     sorted into at least one category
            -- 'other'     nothing matched well enough yet. Not the bin.
            -- 'merged'    folded into an existing entry
            status          text NOT NULL DEFAULT 'waiting'
                            CHECK (status IN ('waiting', 'repeat', 'filed',
                                              'other', 'merged'))
        )
    """),
    ("documents: spot repeats cheaply", """
        CREATE INDEX IF NOT EXISTS documents_by_content_hash
            ON documents(content_hash)
    """),
    ("documents: find what still needs reading", """
        CREATE INDEX IF NOT EXISTS documents_needing_fingerprints
            ON documents(id) WHERE fingerprint IS NULL
    """),
    ("documents: don't save the same page twice", """
        CREATE UNIQUE INDEX IF NOT EXISTS documents_one_per_source_and_origin
            ON documents(source_id, origin_ref)
    """),
    ("documents: the find-similar index", """
        CREATE INDEX IF NOT EXISTS documents_by_fingerprint
            ON documents USING hnsw (fingerprint vector_cosine_ops)
    """),

    ("which countries a document is about", """
        CREATE TABLE IF NOT EXISTS document_countries (
            document_id integer NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            country_id  integer NOT NULL REFERENCES countries(id),
            tagged_by   text NOT NULL DEFAULT 'source-list'
                        CHECK (tagged_by IN ('source-list', 'model', 'ai', 'human')),
            PRIMARY KEY (document_id, country_id)
        )
    """),

    # --- The entries themselves ---------------------------------------
    ("entries", """
        CREATE TABLE IF NOT EXISTS entries (
            id          serial PRIMARY KEY,

            -- Empty means this is a general fact belonging to no single
            -- country -- an advance in chip manufacturing, say.
            country_id  integer REFERENCES countries(id),
            feature_id  integer NOT NULL REFERENCES features(id),

            -- The date the information DESCRIBES, which is not the date
            -- we happened to read it.
            as_of       date NOT NULL,
            covers_from date,
            covers_to   date,

            summary_text text,

            -- Numbers or notes, whichever this feature holds.
            values       jsonb NOT NULL DEFAULT '{}'::jsonb,
            -- The single headline number pulled out of the above, when
            -- the feature declares that it has one. Kept as its own
            -- column so a change in a quantity can be compared directly
            -- rather than guessed at from wording.
            value_number numeric,

            confidence   numeric CHECK (confidence IS NULL
                                        OR (confidence >= 0 AND confidence <= 1)),

            -- Which earlier entry this one replaces, if any.
            supersedes_id integer REFERENCES entries(id),

            -- 'first'       nothing like this recorded before
            -- 'update'      the tracked value genuinely changed
            -- 'restatement' same thing said again, kept for the citation
            -- 'correction'  the earlier entry was wrong
            change_kind  text NOT NULL DEFAULT 'first'
                         CHECK (change_kind IN ('first', 'update',
                                                'restatement', 'correction')),

            -- How the sorting decision was made: what was compared, by
            -- how much it won, whether it was a near-miss.
            decision_record jsonb,

            -- For a country entry that points at a general fact rather
            -- than copying it.
            general_entry_id integer REFERENCES entries(id),

            -- True when a more trusted source has since turned up and
            -- the summary should be rewritten to reflect it.
            summary_stale boolean NOT NULL DEFAULT false,

            created_at   timestamptz NOT NULL DEFAULT now(),
            created_by   text NOT NULL DEFAULT 'pipeline'
                         CHECK (created_by IN ('pipeline', 'human', 'import')),

            -- The only thing that can ever be changed after the fact,
            -- and even then the entry stays where it is. Withdrawing an
            -- entry is itself a recorded event, not an erasure.
            retracted_at timestamptz,
            retracted_reason text
        )
    """),
    ("entries: answer 'what is the situation now' quickly", """
        CREATE INDEX IF NOT EXISTS entries_current_state
            ON entries(country_id, feature_id, as_of DESC)
    """),
    ("entries: follow the chain of replacements", """
        CREATE INDEX IF NOT EXISTS entries_by_supersedes
            ON entries(supersedes_id)
    """),

    ("which categories an entry belongs to", """
        CREATE TABLE IF NOT EXISTS entry_silos (
            entry_id    integer NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
            silo_id     integer NOT NULL REFERENCES silos(id),
            assigned_by text NOT NULL DEFAULT 'model'
                        CHECK (assigned_by IN ('model', 'ai', 'human')),
            -- How well it matched, and whether that was a close call.
            score       numeric,
            margin      numeric,
            near_miss   boolean NOT NULL DEFAULT false,
            PRIMARY KEY (entry_id, silo_id)
        )
    """),

    ("which documents an entry cites", """
        CREATE TABLE IF NOT EXISTS entry_sources (
            entry_id    integer NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
            document_id integer NOT NULL REFERENCES documents(id),
            linked_at   timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (entry_id, document_id)
        )
    """),

    # --- What the categories mean -------------------------------------
    ("category descriptions", """
        CREATE TABLE IF NOT EXISTS silo_descriptions (
            id          serial PRIMARY KEY,
            silo_id     integer NOT NULL REFERENCES silos(id) ON DELETE CASCADE,
            -- A few plain sentences describing what belongs in this
            -- category. Sentences, not a list of keywords: this model
            -- family reads sentences far better than word soup.
            --
            -- This lives here, in the database, rather than in the
            -- code, so it can be reworded without a developer.
            description_text text NOT NULL,
            -- Cleared whenever the wording above changes, which puts
            -- this description on the list to be re-read.
            fingerprint      vector(384),
            fingerprint_version text,
            active           boolean NOT NULL DEFAULT true,
            updated_at       timestamptz NOT NULL DEFAULT now(),
            UNIQUE (silo_id)
        )
    """),

    ("re-check jobs after a description is reworded", """
        CREATE TABLE IF NOT EXISTS description_recheck_jobs (
            id          serial PRIMARY KEY,
            silo_id     integer NOT NULL REFERENCES silos(id) ON DELETE CASCADE,
            -- Why this exists: when a category's wording changes,
            -- everything previously set aside as "other" deserves
            -- another look. Otherwise things rejected under the old
            -- wording stay rejected forever for no reason.
            reason      text NOT NULL DEFAULT 'description reworded',
            queued_at   timestamptz NOT NULL DEFAULT now(),
            state       text NOT NULL DEFAULT 'waiting'
                        CHECK (state IN ('waiting', 'running', 'done', 'failed')),
            finished_at timestamptz,
            documents_rechecked integer NOT NULL DEFAULT 0
        )
    """),

    # --- Showing our work ---------------------------------------------
    ("category match scores", """
        CREATE TABLE IF NOT EXISTS silo_match_scores (
            id          serial PRIMARY KEY,
            subject_kind text NOT NULL CHECK (subject_kind IN ('document', 'entry')),
            subject_id   integer NOT NULL,
            silo_id      integer NOT NULL REFERENCES silos(id) ON DELETE CASCADE,
            tier         smallint NOT NULL CHECK (tier BETWEEN 1 AND 4),

            -- THESE THREE ARE DELIBERATELY SEPARATE COLUMNS.
            --
            -- measured_score is what the model measured, and nothing
            -- else. confirmed_adjustment is what a person or the AI
            -- added on top after checking something. final_score is the
            -- two combined, and it is the only one anything acts on.
            --
            -- Once you merge a measurement with a confirmation you can
            -- never tell them apart again, and every later re-check
            -- inherits the confusion. The skills-dashboard project
            -- learned this and kept them apart; so do we.
            measured_score       numeric,
            confirmed_adjustment numeric NOT NULL DEFAULT 0,
            adjustment_reason    text,
            final_score          numeric,

            model_version text,
            computed_at   timestamptz NOT NULL DEFAULT now(),
            UNIQUE (subject_kind, subject_id, silo_id, tier)
        )
    """),

    ("decisions and how close they were", """
        CREATE TABLE IF NOT EXISTS decisions (
            id           serial PRIMARY KEY,
            subject_kind text NOT NULL CHECK (subject_kind IN ('document', 'entry')),
            subject_id   integer NOT NULL,
            tier         smallint NOT NULL CHECK (tier BETWEEN 1 AND 4),
            silo_id      integer REFERENCES silos(id),

            outcome      text NOT NULL,

            -- The heart of it: which comparison actually decided this,
            -- what the cut-off was, and how far over or under we landed.
            -- A "yes" that scraped in by a hair and a "yes" that sailed
            -- past look identical without these.
            deciding_metric  text,
            measured_value   numeric,
            cutoff           numeric,
            -- Positive means it cleared the cut-off, negative means it
            -- missed. Empty when the decision came from an established
            -- fact rather than a measurement -- a fact has no distance
            -- from a cut-off, and inventing one would put a made-up
            -- number in the field people use to judge reliability.
            margin           numeric,

            -- True when the margin was small enough that the decision
            -- should not be trusted on its own. These are what get a
            -- second opinion.
            near_miss        boolean NOT NULL DEFAULT false,
            confidence_label text,

            model_version text,
            decided_at    timestamptz NOT NULL DEFAULT now(),
            full_record   jsonb
        )
    """),
    ("decisions: look them up by subject", """
        CREATE INDEX IF NOT EXISTS decisions_by_subject
            ON decisions(subject_kind, subject_id)
    """),
    ("decisions: find the close calls", """
        CREATE INDEX IF NOT EXISTS decisions_near_misses
            ON decisions(decided_at) WHERE near_miss
    """),

    ("duplicate checks", """
        CREATE TABLE IF NOT EXISTS duplicate_checks (
            id          serial PRIMARY KEY,
            document_id integer NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            -- Compared against either another document or an existing
            -- entry. One of these two is filled in.
            other_document_id integer REFERENCES documents(id) ON DELETE CASCADE,
            other_entry_id    integer REFERENCES entries(id) ON DELETE CASCADE,

            tier            smallint NOT NULL CHECK (tier BETWEEN 1 AND 4),
            fast_score      numeric,
            careful_score   numeric,
            ai_opinion      text,

            -- 'repeat'      the same story again
            -- 'update'      the same thing tracked, but the value moved.
            --               NOT a duplicate: this is how a warhead count
            --               changing between March and June gets kept
            --               rather than thrown away as a repeat.
            -- 'different'   not the same thing at all
            -- 'unknown'     we could not tell. Goes to a person. This is
            --               never quietly rounded up to a pass.
            verdict     text NOT NULL DEFAULT 'unknown'
                        CHECK (verdict IN ('repeat', 'update', 'different', 'unknown')),
            margin      numeric,
            near_miss   boolean NOT NULL DEFAULT false,
            decided_at  timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT compared_against_something
                CHECK (other_document_id IS NOT NULL OR other_entry_id IS NOT NULL)
        )
    """),
    ("duplicate checks: things waiting for a person", """
        CREATE INDEX IF NOT EXISTS duplicate_checks_unknown
            ON duplicate_checks(decided_at) WHERE verdict = 'unknown'
    """),

    ("AI calls and what they cost", """
        CREATE TABLE IF NOT EXISTS ai_calls (
            id           serial PRIMARY KEY,
            tier         smallint NOT NULL CHECK (tier BETWEEN 3 AND 4),
            job          text NOT NULL,
            model_version text,
            subject_kind text,
            subject_id   integer,
            -- The question we asked, stored as a fingerprint rather than
            -- in full, so an identical repeat question is recognisable
            -- without keeping every prompt forever.
            question_hash text,
            answer        jsonb,
            -- What the AI itself said about how sure it was. This is
            -- what decides whether something goes up to the more
            -- expensive model, so it is recorded rather than acted on
            -- and forgotten.
            stated_confidence numeric,
            tokens_in    integer,
            tokens_out   integer,
            duration_ms  integer,
            created_at   timestamptz NOT NULL DEFAULT now()
        )
    """),

    # --- Suggestions and calibration ----------------------------------
    ("suggested new categories", """
        CREATE TABLE IF NOT EXISTS new_silo_proposals (
            id          serial PRIMARY KEY,
            -- Which kind of run noticed the cluster. A group of ten
            -- similar items is a meaningful signal in a slow monthly
            -- sweep and much too high a bar in a small urgent pull, so
            -- the threshold differs and we record which applied.
            reading_mode text NOT NULL CHECK (reading_mode IN ('sweep', 'targeted')),
            member_count integer NOT NULL,
            average_similarity numeric,
            proposed_name        text,
            proposed_description text,
            suggested_parent_silo_id integer REFERENCES silos(id),
            state       text NOT NULL DEFAULT 'proposed'
                        CHECK (state IN ('proposed', 'approved', 'rejected')),
            reviewed_by text,
            reviewed_at timestamptz,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """),
    ("what is in a suggested category", """
        CREATE TABLE IF NOT EXISTS new_silo_proposal_members (
            proposal_id integer NOT NULL REFERENCES new_silo_proposals(id) ON DELETE CASCADE,
            document_id integer NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            PRIMARY KEY (proposal_id, document_id)
        )
    """),

    ("calibration examples", """
        CREATE TABLE IF NOT EXISTS calibration_examples (
            id          serial PRIMARY KEY,
            -- Hand-labelled examples used to check the cut-off numbers.
            --
            -- These are PERMANENT. When we expand to a new country, new
            -- cut-offs get tested against everything saved here before
            -- anything changes, so we cannot accidentally tune the whole
            -- system around one country's quirks. Rows get switched off,
            -- never deleted.
            kind        text NOT NULL CHECK (kind IN ('filing', 'duplicate')),
            subject_kind text NOT NULL CHECK (subject_kind IN ('document', 'entry')),
            subject_id   integer NOT NULL,
            other_subject_id integer,
            expected_answer  text NOT NULL,
            country_id  integer REFERENCES countries(id),
            silo_id     integer REFERENCES silos(id),
            added_by    text,
            notes       text,
            active      boolean NOT NULL DEFAULT true,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """),

    # --- Added after the first version -------------------------------
    #
    # Steps below here were added once databases already existed. They are
    # written so that running them against a database that already has the
    # change is harmless, which is what makes the setup safe to re-run.

    ("allow sources that are read by hand", """
        ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_fetch_mode_check;
        ALTER TABLE sources ADD CONSTRAINT sources_fetch_mode_check
            CHECK (fetch_mode IN ('page', 'rendered', 'pdf', 'by_hand'))
    """),

    ("allow sources whose pages arrive in an import file", """
        ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_fetch_mode_check;
        ALTER TABLE sources ADD CONSTRAINT sources_fetch_mode_check
            CHECK (fetch_mode IN ('page', 'rendered', 'pdf', 'by_hand',
                                  'imported'))
    """),

    ("record how a document reached us", """
        ALTER TABLE documents ADD COLUMN IF NOT EXISTS arrived_via text
    """),
]


# ---------------------------------------------------------------------------
# Rules the database enforces by itself
#
# These are not suggestions the code politely follows. They are refusals
# built into the database, so they hold even if something tries to go
# around them.
# ---------------------------------------------------------------------------

RULES = [
    ("refuse to change history", """
        CREATE OR REPLACE FUNCTION refuse_to_change_history()
        RETURNS trigger AS $$
        BEGIN
            -- Everything except the two withdrawal fields must be
            -- identical. Comparing the whole row at once means a column
            -- added later is protected automatically, without anyone
            -- remembering to come back here.
            IF (to_jsonb(NEW) - 'retracted_at' - 'retracted_reason' - 'summary_stale')
               IS DISTINCT FROM
               (to_jsonb(OLD) - 'retracted_at' - 'retracted_reason' - 'summary_stale')
            THEN
                RAISE EXCEPTION
                    'Entries are never changed once saved. To record new '
                    'information, add a new dated entry that points at this '
                    'one (supersedes_id = %). To withdraw this one, set '
                    'retracted_at.', OLD.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """),
    ("apply the no-changing-history rule", """
        DROP TRIGGER IF EXISTS entries_are_append_only ON entries;
        CREATE TRIGGER entries_are_append_only
            BEFORE UPDATE ON entries
            FOR EACH ROW EXECUTE FUNCTION refuse_to_change_history()
    """),

    ("check references to general facts", """
        CREATE OR REPLACE FUNCTION check_general_fact_reference()
        RETURNS trigger AS $$
        DECLARE referenced_country integer;
        BEGIN
            IF NEW.general_entry_id IS NULL THEN
                RETURN NEW;
            END IF;

            IF NEW.country_id IS NULL THEN
                RAISE EXCEPTION
                    'A general fact cannot point at another general fact. '
                    'Only a country entry references one.';
            END IF;

            SELECT country_id INTO referenced_country
              FROM entries WHERE id = NEW.general_entry_id;

            IF referenced_country IS NOT NULL THEN
                RAISE EXCEPTION
                    'Entry % belongs to a country, so it cannot be used as a '
                    'shared general fact. Point at an entry with no country '
                    'instead.', NEW.general_entry_id;
            END IF;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """),
    ("apply the general-fact rule", """
        DROP TRIGGER IF EXISTS entries_reference_general_facts_properly ON entries;
        CREATE TRIGGER entries_reference_general_facts_properly
            BEFORE INSERT OR UPDATE ON entries
            FOR EACH ROW EXECUTE FUNCTION check_general_fact_reference()
    """),

    ("clear the fingerprint when a description is reworded", """
        CREATE OR REPLACE FUNCTION reword_clears_fingerprint()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.description_text IS DISTINCT FROM OLD.description_text THEN
                -- The old fingerprint described the old wording, so it is
                -- now wrong. Clearing it puts this description on the list
                -- to be re-read, and queues a re-check of everything
                -- previously set aside as "other".
                NEW.fingerprint := NULL;
                NEW.fingerprint_version := NULL;
                NEW.updated_at := now();
                INSERT INTO description_recheck_jobs (silo_id, reason)
                    VALUES (NEW.silo_id, 'description reworded');
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """),
    ("apply the rewording rule", """
        DROP TRIGGER IF EXISTS descriptions_queue_a_recheck ON silo_descriptions;
        CREATE TRIGGER descriptions_queue_a_recheck
            BEFORE UPDATE ON silo_descriptions
            FOR EACH ROW EXECUTE FUNCTION reword_clears_fingerprint()
    """),
]


# ---------------------------------------------------------------------------
# The live citation ranking
#
# Deliberately a question we ask rather than a list we save. When a more
# trusted source turns up later for something we already have, it moves
# into the top three by itself. Nothing was locked in at the moment we
# first wrote the entry.
# ---------------------------------------------------------------------------

VIEWS = [
    ("the top three sources for each entry", """
        CREATE OR REPLACE VIEW entry_top_sources AS
        SELECT * FROM (
            SELECT
                entry_sources.entry_id,
                entry_sources.document_id,
                documents.source_id,
                sources.name             AS source_name,
                sources.reliability_rank,
                documents.origin_ref,
                documents.published_at,
                row_number() OVER (
                    PARTITION BY entry_sources.entry_id
                    ORDER BY sources.reliability_rank ASC,
                             entry_sources.linked_at ASC
                ) AS position
            FROM entry_sources
            JOIN documents ON documents.id = entry_sources.document_id
            JOIN sources   ON sources.id   = documents.source_id
        ) ranked
        WHERE position <= 3
    """),
]


# ---------------------------------------------------------------------------

def set_up_database(verbose: bool = True) -> int:
    """Creates anything that does not exist yet. Safe to run repeatedly.

    Returns how many steps were newly applied, so running it twice
    visibly does nothing the second time.
    """
    newly_applied = 0

    with connection() as conn:
        _turn_on_fingerprint_addon(conn)

        # The record of what has been applied has to exist before we can
        # record anything in it.
        conn.execute(SETUP_STEPS[0][1])

        already_done = {
            row[0] for row in conn.execute("SELECT name FROM setup_steps")
        }

        for name, statement in SETUP_STEPS + RULES + VIEWS:
            if name in already_done:
                continue
            try:
                conn.execute(statement)
            except psycopg.Error as problem:
                raise RuntimeError(
                    f"Setup step '{name}' failed.\n\n{problem}"
                ) from problem
            conn.execute(
                "INSERT INTO setup_steps (name) VALUES (%s) "
                "ON CONFLICT (name) DO NOTHING",
                (name,),
            )
            newly_applied += 1
            if verbose:
                print(f"  created: {name}")

    if verbose:
        if newly_applied:
            print(f"\nDone. {newly_applied} things created.")
        else:
            print("Everything was already set up. Nothing to do.")
    return newly_applied


def describe_database() -> None:
    """Prints what is in the database. A quick 'is this thing working'."""
    with connection() as conn:
        print(f"\nDatabase: {connection_label()}")
        rows = conn.execute("""
            SELECT table_name FROM information_schema.tables
             WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
             ORDER BY table_name
        """).fetchall()
        print(f"\n{len(rows)} tables:\n")
        for (table,) in rows:
            count = conn.execute(
                f'SELECT count(*) FROM "{table}"'
            ).fetchone()[0]
            print(f"  {table:<32} {count:>7} rows")


def connection_label() -> str:
    from db.connection import database_address_for_display, which_database
    return f"{which_database()}  {database_address_for_display()}"


if __name__ == "__main__":
    print("Setting up the Country Feature Database.\n")
    try:
        set_up_database()
        describe_database()
    except Exception as problem:
        print(f"\n{problem}", file=sys.stderr)
        sys.exit(1)
