"""
Checks which models are installed and what they can actually read.

    python -m funnel.check_models

Run this after swapping a model in. It loads whatever is present, reads
the same few sentences in English and in Chinese, and reports whether the
results are usable -- rather than leaving you to find out later that half
the sources score like noise.

WHY THIS EXISTS
An English-only model given Chinese text does not fail. It returns a
number, confidently, and the number is close to meaningless. Measured on
the English models: a Chinese naval document scored 0.29 against the
naval category and 0.12 against agriculture -- barely a separation, and
below the cut-off for being filed at all. The careful checker scored it
0.002 where the English equivalent scored 0.345.

Nothing about that looks like a failure from the outside. This command is
how you see it.
"""

import sys

import config

GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
DIM = "\033[2m"
BOLD = "\033[1m"
OFF = "\033[0m"


def _plain(text: str) -> str:
    if sys.stdout.isatty():
        return text
    for code in (GREEN, YELLOW, RED, DIM, BOLD, OFF):
        text = text.replace(code, "")
    return text


def say(text: str = "") -> None:
    print(_plain(text))


# The same meaning, written three ways. A model that reads both languages
# should score all three similarly against the naval description, and
# should recognise the English and Chinese versions as the same story.
NAVAL_DESCRIPTION = (
    "This is about navies and sea power: warships, destroyers, frigates, "
    "aircraft carriers, submarines, shipyards, naval bases, fleet size and "
    "tonnage, and maritime patrol."
)
FARMING_DESCRIPTION = (
    "This is about agriculture, crops, harvests, farmland and food production."
)

SAMPLES = [
    ("English, naval",
     "China commissioned two new Type 055 destroyers at Dalian shipyard, "
     "adding significantly to its surface fleet tonnage."),
    ("Chinese, naval",
     "中国海军在大连造船厂列装两艘新型055型驱逐舰，显著增加了水面舰艇总吨位。"),
    ("Russian, naval",
     "Военно-морской флот получил два новых эсминца, что значительно "
     "увеличило общий тоннаж надводных кораблей."),
    ("English, farming",
     "Argentina's wheat harvest fell sharply after a prolonged drought "
     "across the growing region."),
]


def main() -> int:
    from funnel import cross_encoder as careful
    from funnel import embedding as fast

    say(f"\n{BOLD}Which models are installed{OFF}\n")
    for label, path, word_list, version in [
        ("fast reader", config.FAST_READER_MODEL_PATH,
         config.FAST_READER_WORD_LIST, config.FAST_READER_VERSION),
        ("careful checker", config.CAREFUL_CHECKER_MODEL_PATH,
         config.CAREFUL_CHECKER_WORD_LIST, config.CAREFUL_CHECKER_VERSION),
    ]:
        import os
        there = os.path.exists(path)
        mark = f"{GREEN}found{OFF}" if there else f"{RED}missing{OFF}"
        size = f"{os.path.getsize(path) / 1e6:.0f}MB" if there else ""
        say(f"  {mark}  {label}")
        say(f"         {DIM}{os.path.basename(path)}  {size}{OFF}")
        say(f"         {DIM}word list: {os.path.basename(word_list)}{OFF}")
        say(f"         {DIM}recorded against every fingerprint as: "
            f"{version}{OFF}")

    if not (fast.is_ready() and careful.is_ready()):
        say(f"\n{RED}Cannot test further -- a model is missing.{OFF}\n")
        return 1

    claims_many = config.MODELS_READ_MANY_LANGUAGES
    say(f"\n  These models claim to read "
        f"{'MANY LANGUAGES' if claims_many else 'ENGLISH ONLY'}"
        f"{DIM}, judging by their file names.{OFF}")

    # --- The fast reader ---------------------------------------------
    say(f"\n{BOLD}Fast reader: does each sample match the right category?{OFF}")
    say(f"{DIM}Higher against naval than farming is correct. The gap between "
        f"them is what matters.{OFF}\n")

    naval = fast.read_category_description(NAVAL_DESCRIPTION)
    farming = fast.read_category_description(FARMING_DESCRIPTION)

    fingerprints = {}
    for label, text in SAMPLES:
        vector = fast.read_text(text)
        fingerprints[label] = vector
        to_naval = fast.how_similar(vector, naval)
        to_farming = fast.how_similar(vector, farming)
        gap = to_naval - to_farming

        judgement = (
            f"{GREEN}clear{OFF}" if gap > 0.25
            else f"{YELLOW}weak{OFF}" if gap > 0.10
            else f"{RED}unusable{OFF}"
        )
        if "farming" in label:
            judgement = f"{GREEN}correct{OFF}" if gap < 0 else f"{RED}wrong way round{OFF}"

        say(f"  {label:<18} naval {to_naval:+.4f}   farming {to_farming:+.4f}"
            f"   gap {gap:+.4f}   {judgement}")

    # --- Across languages --------------------------------------------
    say(f"\n{BOLD}Do the same story in two languages look alike?{OFF}")
    say(f"{DIM}This is what decides whether a Chinese source and an English "
        f"one reporting the same event can ever be linked.{OFF}\n")

    english = fingerprints["English, naval"]
    for label in ("Chinese, naval", "Russian, naval"):
        score = fast.how_similar(english, fingerprints[label])
        judgement = (
            f"{GREEN}linked{OFF}" if score > 0.70
            else f"{YELLOW}marginal{OFF}" if score > 0.50
            else f"{RED}not linked{OFF}"
        )
        say(f"  English vs {label:<16} {score:+.4f}   {judgement}")

    # --- The careful checker ------------------------------------------
    say(f"\n{BOLD}Careful checker: does each sample belong in naval?{OFF}\n")
    for label, text in SAMPLES:
        score = careful.does_this_belong_here(text, NAVAL_DESCRIPTION)
        say(f"  {label:<18} {score}")

    say(f"\n{BOLD}What this means{OFF}")
    if claims_many:
        say(f"  {DIM}If the Chinese and Russian rows above look like the "
            f"English one, the swap worked{OFF}")
        say(f"  {DIM}and every fingerprint made by the old models now needs "
            f"redoing:{OFF}")
        say(f"      python backfill.py all")
    else:
        say(f"  {YELLOW}These models read English only.{OFF}")
        say(f"  {DIM}Non-English documents will be scored, and the numbers "
            f"will not mean much.{OFF}")
    say("")
    return 0


if __name__ == "__main__":
    sys.exit(main())
