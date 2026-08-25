"""
The careful checker.

Reads two pieces of text TOGETHER and says how well they go with each
other. That is the difference from the fast reader, which reads each
piece separately and compares the results afterwards -- reading them
together is much more accurate and much slower, so this only ever runs
on pairs the fast reader has already shortlisted.

Two uses, same machinery:
  * does this document really belong in this category?
  * are these two documents really about the same event?

WHAT IS COPIED FROM THE SKILLS-DASHBOARD PROJECT AND WHY

  * When a pair is too long to read at once, the LONG side is trimmed
    and the short side is left alone. Trimming a two-line category
    description to fit alongside a ten-page report would throw away the
    thing being asked about and keep the thing being asked.

  * "I do not know" is a real answer. When a pair cannot be scored, this
    returns nothing at all rather than a low score. A low score means
    "definitely unrelated", which is a confident claim we have no basis
    for. Callers must route an unknown to a person, never treat it as a
    fail. The older project says this in capitals and it is right to.

  * This lives in its own file so that both the sorting step and the
    duplicate-checking step can use it without either having to import
    the other.

WHAT IS DIFFERENT HERE
The older project scored one pair at a time. We check a whole shortlist
at once, which is faster but needs the pairs padded to a common length
inside each batch -- the one setting that differs from the fast reader,
and the reason is written where it is switched on below.

MEASURED ON OUR OWN FILES, WITH THE MULTILINGUAL MODEL NOW IN USE.
Read this before picking any cut-off number for this checker.

1. THE ORDER OF THE TWO TEXTS IS NOT INTERCHANGEABLE. The short one goes
   first. See does_this_belong_here() for the measurement.

2. THIS IS OUTSTANDING AT DECIDING WHETHER TWO DOCUMENTS DESCRIBE THE
   SAME EVENT, which is its real job here:

       same event, English vs English      0.9996
       same event, English vs Chinese      1.0000
       both naval but different events     0.0005
       unrelated                           0.0011

   Note the second line. It tells a Chinese report and an English report
   of the same event apart from two English reports of DIFFERENT events,
   which is precisely what the multilingual swap was for. Nothing else
   in the project can do this.

3. IT IS MUCH WEAKER AT DECIDING WHETHER A DOCUMENT BELONGS IN A
   CATEGORY, and the reason is that this is not what it was built for.
   It answers "does this passage address this question", and a category
   description is not a question. Asked a real question it separates by
   fourteen points of raw score; given a category description it
   separates by under three.

   So: LEAN ON IT FOR DUPLICATES, and treat its category opinion as a
   weak second vote rather than a decider. The fast reader is the better
   judge of category, and where both are unsure the case should go to a
   person or to the AI step.

4. PHRASING, AND THE TWO MODELS DISAGREE ABOUT IT. For the same naval
   document, separation between right and wrong category:

       bare keywords     2.94      <- best for THIS model
       plain sentences   1.68

   The fast reader prefers keywords too, but only slightly (0.52 against
   0.48). The old English checker preferred sentences outright. So the
   right wording is now an open question rather than a settled one, and
   it is a proper subject for the calibration run rather than something
   to decide from four example sentences.
"""

import os
import threading

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

import config


class ModelMissing(Exception):
    """The model or word list is not where it should be."""


def _check_the_files_are_there() -> None:
    if not os.path.exists(config.CAREFUL_CHECKER_MODEL_PATH):
        raise ModelMissing(
            f"The careful checker model is missing.\n\n"
            f"Expected it here:\n  {config.CAREFUL_CHECKER_MODEL_PATH}\n\n"
            "This file is about 90MB and is deliberately not shared through\n"
            "version control. Copy 'cross_encoder_model.onnx' from another\n"
            "machine into the project folder.\n\n"
            "Without it, borderline decisions cannot be double-checked and\n"
            "would have to go to a person instead."
        )

    if not os.path.exists(config.CAREFUL_CHECKER_WORD_LIST):
        raise ModelMissing(
            f"The careful checker's word list is missing.\n\n"
            f"Expected it here:\n  {config.CAREFUL_CHECKER_WORD_LIST}\n\n"
            "A model and its word list travel together -- the wrong one "
            "does not fail loudly, it produces confident nonsense."
        )


class _CarefulChecker:
    """Holds the loaded model. One of these, shared, loaded on first use."""

    def __init__(self):
        self._session = None
        self._word_list = None
        self._lock = threading.Lock()

    def _load(self):
        if self._session is not None:
            return

        with self._lock:
            if self._session is not None:
                return

            _check_the_files_are_there()

            # A SEPARATE word list from the fast reader's, even though it
            # is loaded from the same file. Both models are built on the
            # same family and share the vocabulary, but they need
            # different settings -- so each gets its own copy and neither
            # can change the other's behaviour by loading first.
            word_list = Tokenizer.from_file(config.CAREFUL_CHECKER_WORD_LIST)
            word_list.enable_truncation(
                max_length=config.CAREFUL_CHECKER_TEXT_LIMIT,
                direction="right",
                # Trim whichever side is longer. This is the setting that
                # protects a short category description from being cut
                # away to make room for a long document.
                strategy="longest_first",
            )
            word_list.no_padding()

            self._word_list = word_list
            self._session = ort.InferenceSession(
                config.CAREFUL_CHECKER_MODEL_PATH,
                providers=["CPUExecutionProvider"],
            )
            # Which inputs this model actually wants -- see the same note
            # in embedding.py. The multilingual checker takes two rather
            # than three, and handing an ONNX model an input it does not
            # declare is an outright error.
            self._wanted_inputs = {i.name for i in self._session.get_inputs()}

    def score_many(self, pairs: list) -> list:
        """Scores a list of (text_a, text_b). Returns a score or None each."""
        self._load()

        results = [None] * len(pairs)
        usable = [
            (position, a, b)
            for position, (a, b) in enumerate(pairs)
            if a and str(a).strip() and b and str(b).strip()
        ]
        if not usable:
            return results

        encodings = [
            self._word_list.encode(str(a).lower().strip(), str(b).lower().strip())
            for _position, a, b in usable
        ]

        # Pad every pair in this batch out to the longest one in it.
        #
        # This is where we differ from the older project, which scored
        # one pair at a time and therefore never needed padding. Reading
        # a batch in one go requires every row to be the same width. The
        # attention mask tells the model which parts are padding, so the
        # padding does not change any answer -- it is purely about shape.
        widest = max(len(item.ids) for item in encodings)

        input_ids = np.zeros((len(encodings), widest), dtype=np.int64)
        attention = np.zeros((len(encodings), widest), dtype=np.int64)
        segments = np.zeros((len(encodings), widest), dtype=np.int64)

        for row, item in enumerate(encodings):
            width = len(item.ids)
            input_ids[row, :width] = item.ids
            attention[row, :width] = item.attention_mask
            segments[row, :width] = item.type_ids

        feed = {
            "input_ids": input_ids,
            "attention_mask": attention,
            "token_type_ids": segments,
        }
        feed = {name: value for name, value in feed.items()
                if name in self._wanted_inputs}

        raw = self._session.run(None, feed)[0]

        for row, (position, _a, _b) in enumerate(usable):
            # The model's raw answer runs from very negative to very
            # positive. Squashing it onto 0-to-1 makes it readable as a
            # confidence, and keeps it on the same scale as the fast
            # reader's scores so the two can sit side by side.
            raw_value = float(raw[row][0])
            # SIX PLACES, NOT FOUR, and the extra two are load-bearing.
            #
            # Category scores from this model cluster between about
            # 0.0007 and 0.01. Rounded to four places, 0.00071 and
            # 0.00074 both become 0.0007 -- so a real difference between
            # a right answer and a wrong one gets flattened into a tie.
            # Four places was fine for the English model, whose scores
            # ran the full range from 0.0003 to 0.9988. It stopped being
            # fine the moment the model changed, and nothing would have
            # announced that.
            results[position] = round(float(1.0 / (1.0 + np.exp(-raw_value))), 6)

        return results


_checker = _CarefulChecker()


# ---------------------------------------------------------------------------
# What everything else calls
# ---------------------------------------------------------------------------

def score_pair(text_a: str, text_b: str):
    """How well two pieces of text go together, from 0 to 1.

    Returns NOTHING AT ALL when the pair cannot be scored -- if either
    side is empty, for instance. Nothing means "we do not know", which
    is different from a low score meaning "we are confident these are
    unrelated". Send an unknown to a person; do not treat it as a fail.
    """
    return _checker.score_many([(text_a, text_b)])[0]


def score_pairs(pairs: list) -> list:
    """Scores many pairs at once. Same answers, considerably faster.

    Each result is a score or nothing, in the same order as the pairs
    given. Pairs that cannot be scored come back as nothing rather than
    being dropped, so the results always line up with what was asked.
    """
    if not pairs:
        return []
    return _checker.score_many(pairs)


def does_this_belong_here(document_text: str, category_description: str):
    """Does this document really belong in this category?

    THE SHORT TEXT -- the category description -- GOES FIRST. This model
    was built to answer "does this passage address this query", and it
    treats its first argument as the query.

    How much that matters has CHANGED with the model, which is worth
    knowing before anyone reasons from the old note. Measured on our own
    files, separation between a right category and a wrong one:

        English model         description first was ~100x better
        multilingual model    3.79x against 3.77x -- no real difference

    So with the model now in use the order is close to irrelevant. It is
    still fixed, and this function still exists so no caller has to
    remember it, because scores from the two orders are not on the same
    scale -- half the project using one and half the other would produce
    numbers nobody could compare.
    """
    return score_pair(category_description, document_text)


def is_this_the_same_event(text_a: str, text_b: str):
    """Are these two documents about the same thing?

    Same machinery as the category check, different question. This is
    the second opinion on pairs the fast reader thought looked alike --
    "similar topic" and "the same event" are easy to confuse when only
    comparing fingerprints, and this is what tells them apart.
    """
    return score_pair(text_a, text_b)


def is_ready() -> bool:
    """Whether the model files are present, without loading them."""
    return os.path.exists(config.CAREFUL_CHECKER_MODEL_PATH) and os.path.exists(
        config.CAREFUL_CHECKER_WORD_LIST
    )
