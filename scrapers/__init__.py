"""Getting information in: the source list, and reading from it.

    sources.py     reads and checks scrapers/sources.yaml
    pdf_intake.py  pulls the text out of uploaded PDF reports
    __main__.py    the commands you type

Everything here has one job: fetch, clean, and save the text as a
document. Deciding what a document is ABOUT happens afterwards, in
funnel/ -- keeping the two apart means a change to how we read a website
cannot quietly change how things get filed.
"""
