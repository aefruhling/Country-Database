"""
Every setting the project uses, gathered in one place.

Nothing here does any work. It just reads the .env settings file and
works out where things live, so no other file has to guess.

WHY PATHS ARE WORKED OUT FROM THIS FILE'S LOCATION rather than from
"wherever you happened to be standing when you ran the command": tools
in this project get run from several different folders. A path like
"./model.onnx" means something different depending on where you started,
and the answer is usually "file not found". Measuring from this file
instead always gives the same answer.
(Taken from the war-timeline project, which hit exactly this problem.)
"""

import os

from dotenv import find_dotenv, load_dotenv

# Read the .env settings file, if there is one.
#
# NOTE FOR ANYONE DEBUGGING: this deliberately does NOT overwrite a
# setting you have already set in your terminal -- your terminal wins.
# But that also means setting one *after* this file has been read has
# no effect. If you want to override something for a single run, put it
# in front of the command:
#
#     DATABASE_URL= python -m scrapers.sources list
#
# rather than changing it half way through a script.
load_dotenv(find_dotenv(usecwd=True))

# The project folder itself. Everything below is measured from here.
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))


def _from_project_root(path: str) -> str:
    """Turns 'model.onnx' into a full path. Leaves full paths alone."""
    return path if os.path.isabs(path) else os.path.join(PROJECT_ROOT, path)


def _setting(name: str, default: str = "") -> str:
    """Reads one setting, treating blank as 'not set'.

    A blank line in the .env file (`GEMINI_API_KEY=`) reads as an empty
    string, not as missing, so this collapses the two. Otherwise a
    half-filled-in settings file behaves differently from an absent one,
    which is a confusing difference to debug.
    """
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


# --- Where the database lives -------------------------------------------
#
# Two options, tried in this order. See db/connection.py for what
# happens when the first one can't be reached.
SHARED_DATABASE_URL = _setting("DATABASE_URL")
LOCAL_DATABASE_URL = _setting("DATABASE_URL_LOCAL")

# How long to wait for the shared database before falling back to the
# local one. Three seconds, and the reason it is small: the war-timeline
# project waited on every single write and turned a two-hundred-row load
# into an eleven-minute job. We wait once, then stop asking.
DATABASE_CONNECT_TIMEOUT = int(_setting("DATABASE_CONNECT_TIMEOUT", "3"))


# --- The two models -----------------------------------------------------
#
# Both run on this machine. They are not in version control because
# they are 181MB together -- copy them into the project folder by hand.
# See the README.
FAST_READER_MODEL_PATH = _from_project_root(
    _setting("FAST_READER_MODEL_PATH", "model.onnx")
)
CAREFUL_CHECKER_MODEL_PATH = _from_project_root(
    _setting("CAREFUL_CHECKER_MODEL_PATH", "cross_encoder_model.onnx")
)

# EACH MODEL HAS ITS OWN WORD LIST, and this used to be one shared file.
#
# The two English models genuinely could share one -- both were built on
# the same family and expect the same 30,522 entries. The multilingual
# ones cannot: they use a completely different scheme with about 250,000
# entries covering fifty-odd languages. Feeding a model the wrong word
# list does not fail loudly; it produces confident nonsense, because
# every word gets turned into the wrong number.
#
# So they are separate settings, and a model and its word list travel
# together.
FAST_READER_WORD_LIST = _from_project_root(
    _setting("FAST_READER_WORD_LIST", _setting("WORD_LIST_PATH", "tokenizer.json"))
)
CAREFUL_CHECKER_WORD_LIST = _from_project_root(
    _setting(
        "CAREFUL_CHECKER_WORD_LIST", _setting("WORD_LIST_PATH", "tokenizer.json")
    )
)

# Kept so nothing that referred to the old single setting breaks.
WORD_LIST_PATH = FAST_READER_WORD_LIST

# The fast reader turns text into this many numbers. Fixed by the model
# itself; changing it here would not change the model, it would just
# make us disagree with it.
FINGERPRINT_SIZE = 384

# How much text each model reads before it stops.
#
# These two numbers are deliberately SEPARATE even though they are the
# same today. They configure two different models, and if one model is
# ever swapped out, its limit should be able to change without silently
# re-tuning the other. (The skills-dashboard project made the same call
# and left a note saying so.)
FAST_READER_TEXT_LIMIT = 256
CAREFUL_CHECKER_TEXT_LIMIT = 256


# --- Which model version produced a fingerprint -------------------------
#
# Stored next to every fingerprint we save. Neither older project did
# this, and both have long notes about scores becoming incomparable
# after a change -- this is the missing piece that would have prevented
# it. If we ever replace a model, this label changes, and everything
# carrying the old label is automatically on the list to be redone.
# Nothing gets silently compared across the boundary.
#
# WORKED OUT FROM THE FILE NAME rather than typed in, so that swapping a
# model cannot leave a stale label behind. That failure would be silent
# and expensive: old and new fingerprints would sit in the same column
# claiming to be the same measurement, and every comparison between them
# would be meaningless. Deriving it means the label cannot disagree with
# reality.
def _version_from(path: str, fallback: str) -> str:
    name = os.path.splitext(os.path.basename(path))[0]
    return name or fallback


FAST_READER_VERSION = _setting(
    "FAST_READER_VERSION", _version_from(FAST_READER_MODEL_PATH, "fast-reader")
)
CAREFUL_CHECKER_VERSION = _setting(
    "CAREFUL_CHECKER_VERSION",
    _version_from(CAREFUL_CHECKER_MODEL_PATH, "careful-checker"),
)

# Whether the models in use can read languages other than English.
#
# Worked out from the file names for the same reason as above. Nothing
# depends on this to function -- it is used to warn honestly when a
# non-English document is about to be scored by an English-only model,
# which otherwise produces a confident-looking number that means nothing.
MODELS_READ_MANY_LANGUAGES = "multilingual" in FAST_READER_MODEL_PATH.lower()


# --- The AI summary writer ----------------------------------------------
#
# Optional. Everything that runs on this machine works without it.
GEMINI_API_KEY = _setting("GEMINI_API_KEY")


# --- Where the source list and uploaded PDFs live -----------------------
SOURCE_LIST_PATH = os.path.join(PROJECT_ROOT, "scrapers", "sources.yaml")
PDF_UPLOAD_FOLDER = os.path.join(PROJECT_ROOT, "sources", "uploads")


# --- Cut-off numbers ----------------------------------------------------
#
# THESE ARE PLACEHOLDERS AND ARE NOT YET MEASURED. They exist so the
# code has something to read; they are not yet worth trusting.
#
# The real numbers come out of the pilot run, not out of anyone's head.
# When they are measured, replace each one AND write the measurement
# that produced it directly above it -- that habit is the single most
# useful thing in the skills-dashboard project, because it means the
# next person can revisit a number instead of being afraid of it.

# How similar two documents must look before we bother taking a closer
# look at whether they are the same story.
DUPLICATE_SHORTLIST_SIMILARITY = 0.75

# How well a document must match a category's description before we
# file it there. Anything below this goes to the "other" pile -- never
# to the bin.
#
# MEASURED DURING SETUP AND ALREADY KNOWN TO BE TOO LOW. Run against the
# one real report we have (a purely naval document), before and after the
# models were swapped for multilingual ones:
#
#                       English   multilingual
#     Naval              0.4550      0.4584     correct
#     Military           0.2861      0.4431     correct -- it IS military,
#                                               and the parent category
#                                               matching properly is an
#                                               improvement, not a fault
#     Air                0.3046      0.3753     wrong, and now clears more
#     Land               0.3120      0.3105     wrong, still clears
#     Technology         0.1808      0.1212
#     Semiconductors     0.1036      0.0497
#     AI and computing   0.0463      0.0678
#
# So 0.30 files a naval report under four categories, two of them wrong.
# Something nearer 0.40 looks right from this single example, which is
# nowhere near enough evidence to set it -- one document is an anecdote.
# Note also that the two models rank these differently, so a cut-off
# fitted to one does not carry over to the other.
# Left at 0.30 deliberately: too generous is the safe direction, because
# an extra category is visible and correctable while a document wrongly
# dropped into the "other" pile is not. This is the first number the
# calibration step should settle.
#
# Worth knowing WHY it is generous rather than assuming it is broken: the
# fast reader is supposed to be. It is cheap, it runs on everything, and
# its job is to shortlist rather than to decide.
#
# WHAT NARROWS IT DOWN HAS CHANGED, though. With the English models the
# careful checker did that job well. The multilingual checker is a much
# weaker judge of category -- see funnel/cross_encoder.py -- so it can no
# longer be leaned on for this. It is outstanding at the OTHER half of
# its job, deciding whether two documents describe the same event, and
# that is what it should be used for.
CATEGORY_MATCH_MINIMUM = 0.30

# How close a call has to be before we stop trusting it on its own and
# send it for a second opinion.
#
# Why this is not smaller: these scores genuinely wobble by about this
# much between two different wordings of the same thing. A decision won
# by less than this was not really won.
#
# THIS APPLIES TO THE FAST READER'S SCORES ONLY.
NEAR_MISS_MARGIN = 0.03

# --- Telling two documents apart, or recognising them as one -----------
#
# MEASURED with the multilingual checker, which is very good at this:
#
#     same event, English vs English      0.9996
#     same event, English vs Chinese      1.0000
#     both naval but different events     0.0005
#     unrelated                           0.0011
#
# The separation is about two thousandfold, and it holds ACROSS
# LANGUAGES -- which is the thing the whole multilingual swap was for.
# A cut-off anywhere in the middle of that range gives the same answer,
# so this is not a number balanced on a knife edge. Still a placeholder
# until the calibration run confirms it on real documents rather than on
# four example sentences.
SAME_EVENT_MINIMUM = 0.50

# The careful checker's cut-off, and its own near-miss width.
#
# SEPARATE NUMBERS, AND THIS IS NOT TIDINESS -- the two models do not
# produce scores on the same scale. Measured on our own files during
# setup, using the checker to match a document against a category
# description: the right category scored about 0.03 and the wrong one
# about 0.0001. So the checker's ENTIRE useful range for this job is
# narrower than the fast reader's near-miss width of 0.03. Borrowing that
# number here would mark every single decision a near-miss and send the
# whole store for a second opinion.
#
# The checker still separates right from wrong by a factor of hundreds,
# so it does its job. Its numbers just live on a different scale, and
# both of these have to be measured rather than assumed. See the note at
# the top of funnel/cross_encoder.py for the measurements.
#
# PLACEHOLDERS, like the two above. Not yet measured against labelled
# examples, and not yet worth trusting.
CHECKER_MATCH_MINIMUM = 0.010
CHECKER_NEAR_MISS_MARGIN = 0.005
