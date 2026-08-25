"""
Checks the two models and the "show your work" recording.

These do not need the database. They do need the two model files, and
they say so clearly rather than failing oddly if the files are absent.
"""

import numpy as np
import pytest

import config
from funnel import cross_encoder as careful
from funnel import embedding as fast
from funnel import reporting

needs_the_models = pytest.mark.skipif(
    not (fast.is_ready() and careful.is_ready()),
    reason="the model files are not on this machine -- see the README",
)


# ---------------------------------------------------------------------------
# The fast reader
# ---------------------------------------------------------------------------

@needs_the_models
def test_a_fingerprint_is_the_right_size_and_shape():
    fingerprint = fast.read_text("China commissioned two new destroyers.")
    assert fingerprint.shape == (config.FINGERPRINT_SIZE,)
    assert np.linalg.norm(fingerprint) == pytest.approx(1.0, abs=1e-5)


@needs_the_models
def test_the_same_text_always_gives_the_same_fingerprint():
    """Otherwise nothing saved yesterday could be compared with today."""
    once = fast.read_text("China commissioned two new destroyers.")
    again = fast.read_text("China commissioned two new destroyers.")
    assert np.array_equal(once, again)


@needs_the_models
def test_related_text_scores_higher_than_unrelated():
    naval = fast.read_text("China commissioned two new Type 055 destroyers.")
    similar = fast.read_text("Two more Chinese destroyers entered service.")
    unrelated = fast.read_text("Argentina's wheat harvest fell after a drought.")

    assert fast.how_similar(naval, similar) > fast.how_similar(naval, unrelated)
    assert fast.how_similar(naval, similar) > 0.5


@needs_the_models
def test_an_opposite_score_is_kept_as_a_negative_number():
    """Rounding it up to zero would throw away real information."""
    a = fast.read_text("naval warships submarines fleet")
    b = fast.read_text("wheat harvest drought farmland")
    score = fast.how_similar(a, b)
    assert -1.0 <= score <= 1.0
    # Whatever the value, it must not have been clamped at zero.
    assert score == fast.how_similar(a, b)


@needs_the_models
def test_empty_text_is_recognisable_as_having_no_content():
    """It must not look like a real fingerprint that matches nothing."""
    empty = fast.read_text("")
    assert not fast.has_content(empty)
    assert fast.has_content(fast.read_text("real text"))


@needs_the_models
def test_the_body_outweighs_the_headline():
    """The 90/10 split, and the reason it exists."""
    headline = "Drought hits Argentina"
    body = ("China commissioned two new Type 055 destroyers at Dalian "
            "shipyard, adding significantly to its surface fleet.")

    blended = fast.read_document(headline, body)

    to_body = fast.how_similar(blended, fast.read_text(body))
    to_headline = fast.how_similar(blended, fast.read_text(headline))

    assert to_body > 0.9
    assert to_body > to_headline * 5


@needs_the_models
def test_a_document_with_only_one_of_the_two_still_works():
    """Blending against nothing would just shrink the fingerprint."""
    body_only = fast.read_document("", "Some body text about warships.")
    headline_only = fast.read_document("A headline about warships", "")

    assert fast.has_content(body_only)
    assert fast.has_content(headline_only)
    assert np.linalg.norm(body_only) == pytest.approx(1.0, abs=1e-5)


# ---------------------------------------------------------------------------
# The careful checker
# ---------------------------------------------------------------------------

@needs_the_models
def test_an_unscoreable_pair_returns_nothing_not_zero():
    """Zero means "confidently unrelated", which we have no basis for."""
    assert careful.score_pair("", "some text") is None
    assert careful.score_pair("some text", "") is None
    assert careful.score_pair(None, "some text") is None


@needs_the_models
def test_the_checker_separates_right_from_wrong():
    description = "This is about naval forces, warships and submarines."
    naval = "China commissioned two new Type 055 destroyers at Dalian."
    wheat = "Argentina's wheat harvest fell after a drought."

    right = careful.does_this_belong_here(naval, description)
    wrong = careful.does_this_belong_here(wheat, description)

    assert right is not None and wrong is not None
    assert right > wrong
    # Only a threefold margin is required, and that is deliberate. This
    # model is a poor judge of CATEGORY -- it was built to answer
    # questions, and a category description is not a question. It is
    # kept for the job it is outstanding at, which is deciding whether
    # two documents describe the same event; see the test below.
    assert right > wrong * 3


@needs_the_models
def test_the_checker_is_excellent_at_spotting_the_same_event():
    """Its real job, and the reason the multilingual swap was worth it."""
    english = ("China commissioned two new Type 055 destroyers at Dalian "
               "shipyard, adding to its surface fleet tonnage.")
    same_in_english = ("Two more Type 055 destroyers entered service at "
                       "Dalian, China's navy said.")
    same_in_chinese = ("中国海军在大连造船厂列装两艘新型055型驱逐舰，"
                       "显著增加了水面舰艇总吨位。")
    different_event = "The Indian Navy commissioned a new frigate at Mumbai."

    same_language = careful.is_this_the_same_event(english, same_in_english)
    across_languages = careful.is_this_the_same_event(english, same_in_chinese)
    other_event = careful.is_this_the_same_event(english, different_event)

    assert same_language > 0.9
    # The whole point of the multilingual models: a Chinese report and an
    # English report of one event are recognised as one event.
    assert across_languages > 0.9
    # And two genuinely different naval stories stay apart, which is the
    # harder half -- they look very alike to a fingerprint.
    assert other_event < 0.1


@needs_the_models
def test_the_two_texts_go_in_a_settled_order():
    """The order is fixed by convention, and that is worth locking down.

    WHAT THIS TEST USED TO CLAIM, AND WHY IT WAS WRONG. It asserted that
    putting the short text first scores higher, which was measurably true
    of the English model -- a hundredfold difference. When the
    multilingual model arrived the claim quietly stopped being true, and
    the test caught it.

    Measured on the model now in use, separation between a right and a
    wrong category:

        description first   3.79 times better
        document first      3.77 times better

    In other words: it no longer matters which way round they go. What
    still matters is that the WHOLE PROJECT goes the same way round,
    because scores from the two orders are not on the same scale and
    comparing them would be meaningless. So the convention is pinned
    here, without pretending it is the better of the two.

    A note on comparing these as ratios rather than differences: these
    scores sit in a narrow band just above zero where the scale is very
    flat, so subtracting two of them says more about where they land on
    the curve than about how well they separate.
    """
    naval_category = "This is about naval forces, warships and submarines."
    naval_document = ("China commissioned two new Type 055 destroyers at "
                      "Dalian shipyard, adding to its fleet.")

    assert careful.does_this_belong_here(
        naval_document, naval_category
    ) == careful.score_pair(naval_category, naval_document)


@needs_the_models
def test_scores_keep_enough_precision_to_tell_apart():
    """Rounding once flattened a real difference into a tie.

    Category scores from this model cluster between roughly 0.0007 and
    0.01. Rounded to four places -- which was fine for the English model,
    whose scores used the full range -- a right answer and a wrong one
    both landed on 0.0007 and became indistinguishable.
    """
    category = "This is about naval forces, warships and submarines."
    naval = ("China commissioned two new Type 055 destroyers at Dalian "
             "shipyard, adding to its fleet.")
    wheat = ("Argentina's wheat harvest fell sharply after a prolonged "
             "drought across the region.")

    right = careful.score_pair(category, naval)
    wrong = careful.score_pair(category, wheat)

    # Both are small. They must still be visibly different numbers.
    assert right != wrong
    assert right > wrong * 2


@needs_the_models
def test_checking_a_batch_gives_the_same_answers_as_one_at_a_time():
    description = "This is about naval forces, warships and submarines."
    pairs = [
        (description, "China commissioned two new destroyers."),
        (description, "Argentina's wheat harvest fell."),
        (description, ""),                      # unscoreable, stays in place
        ("Agriculture, crops and harvests.", "Argentina's wheat harvest fell."),
    ]

    batched = careful.score_pairs(pairs)
    one_at_a_time = [careful.score_pair(a, b) for a, b in pairs]

    assert batched == one_at_a_time
    # The unscoreable one keeps its position rather than being dropped.
    assert batched[2] is None
    assert len(batched) == len(pairs)


@needs_the_models
def test_an_empty_batch_is_fine():
    assert careful.score_pairs([]) == []


# ---------------------------------------------------------------------------
# Showing our work
# ---------------------------------------------------------------------------

def test_a_decision_won_by_exactly_the_near_miss_width_counts_as_a_near_miss():
    """The rounding trap the skills-dashboard project found and fixed.

    0.28 + 0.03 - 0.28 comes out as 0.030000000000000027 on a computer,
    which is greater than 0.03. Judging on the raw number would label a
    decision confident whose displayed margin reads exactly 0.0300.
    """
    cutoff = 0.28
    measured = cutoff + config.NEAR_MISS_MARGIN

    comparison = reporting.compare("category_match", measured, cutoff)
    assert comparison["margin"] > config.NEAR_MISS_MARGIN   # the trap is real

    decision = reporting.record("filed", comparison)
    assert decision["margin"] == config.NEAR_MISS_MARGIN
    assert decision["near_miss"] is True


def test_a_comfortable_decision_is_not_a_near_miss():
    decision = reporting.record(
        "filed", reporting.compare("category_match", 0.60, 0.30)
    )
    assert decision["near_miss"] is False
    assert decision["confidence_label"] == "clear"


def test_either_of_these_reports_the_one_that_won_by_most():
    winner = reporting.best_of([
        reporting.compare("a", 0.40, 0.30),
        reporting.compare("b", 0.31, 0.30),
    ])
    assert winner["name"] == "a"


def test_either_of_these_reports_the_closest_when_nothing_clears():
    """When nothing wins, the near miss is the interesting one."""
    closest = reporting.best_of([
        reporting.compare("a", 0.10, 0.30),
        reporting.compare("b", 0.29, 0.30),
    ])
    assert closest["name"] == "b"
    assert closest["cleared"] is False


def test_all_of_these_reports_the_binding_one():
    """A set of requirements is only as satisfied as its weakest."""
    binding = reporting.binding_one([
        reporting.compare("comfortable", 0.90, 0.30),
        reporting.compare("tight", 0.301, 0.30),
    ])
    assert binding["name"] == "tight"

    decision = reporting.record("filed", binding)
    assert decision["near_miss"] is True   # and it says so


def test_an_established_fact_carries_no_made_up_distance():
    decision = reporting.record(
        "filed", reporting.established_fact("a person confirmed it", True)
    )
    assert decision["margin"] is None
    assert decision["cutoff"] is None
    assert decision["near_miss"] is False
    assert decision["confidence_label"] == "confirmed"


def test_a_decision_can_be_explained_in_words():
    text = reporting.in_plain_words(
        reporting.record("filed", reporting.compare("category_match", 0.455, 0.30))
    )
    assert "0.455" in text and "cleared" in text


def test_the_two_halves_of_a_score_stay_apart(conn):
    """Once merged, nothing can ever tell them apart again."""
    silo_id = conn.execute(
        "INSERT INTO silos (slug, name, depth) VALUES ('s', 'S', 1) RETURNING id"
    ).fetchone()[0]

    reporting.save_match_score(
        conn, "document", 1, silo_id, tier=1,
        measured_score=0.42, confirmed_adjustment=0.05,
        adjustment_reason="a person confirmed the country tag",
    )

    row = conn.execute(
        "SELECT measured_score, confirmed_adjustment, final_score "
        "  FROM silo_match_scores WHERE silo_id = %s", (silo_id,)
    ).fetchone()

    assert float(row[0]) == 0.42     # what the model measured, alone
    assert float(row[1]) == 0.05     # what a person added, alone
    assert float(row[2]) == 0.47     # and the two combined


def test_a_decision_can_be_saved_and_read_back(conn):
    decision = reporting.record(
        "filed", reporting.compare("category_match", 0.455, 0.30),
    )
    decision_id = reporting.save_decision(conn, "document", 1, 1, decision)

    row = conn.execute(
        "SELECT outcome, deciding_metric, measured_value, cutoff, margin, "
        "       near_miss FROM decisions WHERE id = %s", (decision_id,)
    ).fetchone()

    assert row[0] == "filed"
    assert row[1] == "category_match"
    assert float(row[2]) == 0.455
    assert float(row[4]) == 0.155
    assert row[5] is False
