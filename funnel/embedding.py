"""
The fast reader.

Turns any piece of text into 384 numbers that capture what it is about.
Two texts about the same thing come out looking similar, which is what
makes "find me things like this" possible.

Runs entirely on this machine. No internet, no API calls, nothing sent
anywhere, no cost per use.

WHAT IS COPIED FROM THE OLDER PROJECTS AND WHY

  * The word list is loaded from a file on disk and never downloaded.
    Both older projects insisted on this and one of them says so twice.
    A download would mean this stops working when the network does, and
    would let the word list change underneath us without anyone noticing.

  * A missing model file stops everything with a clear message, rather
    than returning 384 zeros. Zeros look like a real fingerprint that
    matches nothing in particular -- which is impossible to tell apart
    from a genuinely unrelated document. That confusion is the kind that
    takes a week to find.

  * Headline and body are read SEPARATELY and the body counts for 90%.
    The skills-dashboard project measured what happens otherwise: a
    short title lands near whatever its strongest single word suggests,
    and then outvotes an entire paragraph saying something different.
    Their notes name the specific things this got wrong. We take the fix
    rather than rediscovering the problem.
"""

import os
import threading

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

import config

# How much of a document's fingerprint comes from the body rather than
# the headline.
#
# 0.90 means the body decides and the headline nudges. Taken from the
# skills-dashboard project, which arrived at it by measurement rather
# than by taste -- see the note at the top of this file.
BODY_WEIGHT = 0.90


class ModelMissing(Exception):
    """The model or word list is not where it should be."""


def _check_the_files_are_there() -> None:
    """Checks at the earliest possible moment, with instructions.

    Deliberately checked when this module is first used rather than when
    it is first needed for real work: finding out at the start of a run
    is far better than finding out an hour in.
    """
    if not os.path.exists(config.FAST_READER_MODEL_PATH):
        raise ModelMissing(
            f"The fast reader model is missing.\n\n"
            f"Expected it here:\n  {config.FAST_READER_MODEL_PATH}\n\n"
            "This file is about 90MB and is deliberately not shared through\n"
            "version control, so it has to be copied onto each machine by\n"
            "hand. Copy 'model.onnx' from another machine that has it, or\n"
            "from wherever the team keeps it, into the project folder.\n\n"
            "Nothing that involves finding similar text can run without it."
        )

    if not os.path.exists(config.FAST_READER_WORD_LIST):
        raise ModelMissing(
            f"The shared word list is missing.\n\n"
            f"Expected it here:\n  {config.FAST_READER_WORD_LIST}\n\n"
            "Unlike the model, this file IS shared through version control,\n"
            "so this usually means it has been deleted by accident. Restore\n"
            "'tokenizer.json' from version control.\n\n"
            "It is never downloaded, on purpose: a download would mean this\n"
            "stops working whenever the network does."
        )


class _FastReader:
    """Holds the loaded model. There is one of these, shared.

    Loading takes a moment and a fair amount of memory, so it happens
    once, the first time anyone reads anything, and is then reused.
    """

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

            word_list = Tokenizer.from_file(config.FAST_READER_WORD_LIST)
            # Stop after this much text. Padding is switched off because
            # we read one thing at a time -- padding every short headline
            # out to the maximum length would be wasted work.
            word_list.enable_truncation(
                max_length=config.FAST_READER_TEXT_LIMIT, direction="right"
            )
            word_list.no_padding()

            session = ort.InferenceSession(
                config.FAST_READER_MODEL_PATH,
                providers=["CPUExecutionProvider"],
            )

            self._word_list = word_list
            self._session = session
            # Which inputs this particular model actually wants. Models
            # differ: the English ones take three, the multilingual ones
            # take two. Asking the model rather than assuming means
            # swapping one in does not require editing this file.
            self._wanted_inputs = {i.name for i in session.get_inputs()}

    def read(self, text: str) -> np.ndarray:
        self._load()

        cleaned = str(text).lower().strip() if text else ""
        if not cleaned:
            # Genuinely empty text gets a fingerprint of zeros, and this
            # is the ONE place that is the right answer: there is nothing
            # to describe. Callers must not treat it as a real
            # fingerprint -- has_content() below is how to tell.
            return np.zeros(config.FINGERPRINT_SIZE, dtype=np.float32)

        encoded = self._word_list.encode(cleaned)

        attention = np.array([encoded.attention_mask], dtype=np.int64)
        feed = {
            "input_ids": np.array([encoded.ids], dtype=np.int64),
            "attention_mask": attention,
            "token_type_ids": np.array([encoded.type_ids], dtype=np.int64),
        }
        # Pass only what this model asked for. Handing an ONNX model an
        # input it does not declare is an outright error, and the
        # multilingual models do not use token_type_ids.
        feed = {name: value for name, value in feed.items()
                if name in self._wanted_inputs}

        outputs = self._session.run(None, feed)
        per_word = outputs[0]

        # Average the words together, ignoring the padding. Averaging
        # rather than adding means a long document and a short one are
        # measured on the same scale -- otherwise length alone would
        # dominate.
        mask = np.expand_dims(attention, axis=-1).astype(np.float32)
        totals = np.sum(per_word * mask, axis=1)
        counts = np.clip(mask.sum(axis=1), a_min=1e-9, a_max=None)
        averaged = (totals / counts)[0]

        return _to_unit_length(averaged)


def _to_unit_length(vector: np.ndarray) -> np.ndarray:
    """Scales a fingerprint to a standard size.

    Once every fingerprint is the same size, comparing two of them is a
    single multiplication rather than a division as well -- which matters
    when comparing one document against thousands.
    """
    size = np.linalg.norm(vector)
    if size <= 0:
        return vector.astype(np.float32)
    return (vector / size).astype(np.float32)


_reader = _FastReader()


# ---------------------------------------------------------------------------
# What everything else calls
# ---------------------------------------------------------------------------

def read_text(text: str) -> np.ndarray:
    """The fingerprint of one piece of text."""
    return _reader.read(text)


def read_document(headline: str, body: str) -> np.ndarray:
    """The fingerprint of a document, from its headline and its body.

    THE ONE FUNCTION EVERYTHING SHOULD USE for documents. Saving a
    document and later searching for it have to measure the same way or
    the results are not comparable, so both go through here. The older
    timeline project made the same point about having exactly one of
    these.

    The body carries 90% and the headline 10%, for the reason given at
    the top of this file.

    A note on what this does and does not reproduce: the skills-dashboard
    project applied the 90/10 split at the moment of comparison rather
    than storing a combined fingerprint. Combining first, as here, is
    what lets us keep ONE fingerprint per document, which is what the
    fast "find similar" index needs. For picking which category a
    document belongs to -- comparing one document against several
    descriptions -- the two approaches rank identically, because the
    difference between them is a single number that is the same for
    every category. Across different documents it is not identical, so
    if calibration later shows that matters, comparing at the moment of
    comparison is a small change from here.
    """
    headline_text = (headline or "").strip()
    body_text = (body or "").strip()

    if not body_text and not headline_text:
        return np.zeros(config.FINGERPRINT_SIZE, dtype=np.float32)

    # With only one of the two, use it on its own rather than blending
    # against zeros -- blending against nothing would just shrink the
    # fingerprint and make everything look less similar to everything.
    if not body_text:
        return read_text(headline_text)
    if not headline_text:
        return read_text(body_text)

    body_print = read_text(body_text)
    headline_print = read_text(headline_text)

    return _to_unit_length(
        BODY_WEIGHT * body_print + (1.0 - BODY_WEIGHT) * headline_print
    )


def read_category_description(description: str) -> np.ndarray:
    """The fingerprint of a category's written description.

    Its own function rather than read_text() directly, because a
    description is one whole piece of writing with no headline, and
    saying so here means no caller has to decide what to pass.
    """
    return read_text(description)


def how_similar(one, other) -> float:
    """How alike two fingerprints are, from -1 to 1.

    1 means the same, 0 means unrelated, and negative means actively
    opposite. Negative results are kept as they are and never rounded up
    to zero: "the opposite of what we want" is real information, and
    flattening it would make it indistinguishable from "nothing in
    particular". The skills-dashboard project makes this point at length
    after measuring a genuine case of it.
    """
    a = np.asarray(one, dtype=np.float32)
    b = np.asarray(other, dtype=np.float32)
    size_a = float(np.linalg.norm(a))
    size_b = float(np.linalg.norm(b))
    if size_a <= 0 or size_b <= 0:
        return 0.0
    return float(np.dot(a, b) / (size_a * size_b))


def has_content(fingerprint) -> bool:
    """Whether a fingerprint describes anything at all.

    Use this rather than comparing to zero by hand. A fingerprint of all
    zeros means "there was no text", and treating that as a real
    fingerprint would have it score 0.0 against everything -- which
    reads as a genuine poor match and is exactly the confusion the
    older projects warn about.
    """
    if fingerprint is None:
        return False
    return bool(np.any(np.asarray(fingerprint)))


def is_ready() -> bool:
    """Whether the model files are present, without loading them.

    For commands that want to say "the fast reader is not set up yet"
    rather than stopping.
    """
    return os.path.exists(config.FAST_READER_MODEL_PATH) and os.path.exists(
        config.FAST_READER_WORD_LIST
    )
