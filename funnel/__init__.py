"""Working out what a document is about.

    embedding.py      the fast reader -- runs on everything
    cross_encoder.py  the careful checker -- only on shortlisted pairs
    reporting.py      recording how close every decision was

Deliberately separate from scrapers/, which only fetches and stores text.
Keeping them apart means a change to how we read a website cannot quietly
change how things get filed, and the other way round.

Still to be built on top of this foundation: the router that picks
categories, the duplicate-and-merge step, the AI summary writer, and the
tool that works out the real cut-off numbers from the pilot.
"""
