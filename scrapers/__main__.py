"""
The commands for looking after the source list.

    python -m scrapers check     is my source list correct?
    python -m scrapers list      what are we reading, and when did we last?
    python -m scrapers apply     put my changes into the database
    python -m scrapers pdfs      read any PDF reports waiting to come in
    python -m scrapers probe     can these sources actually be read?
    python -m scrapers diagnose  WHY will this one not load?
    python -m scrapers read      go and read the websites

"check" is the one to run after editing the list. It never changes
anything, so it is completely safe.

"read" is the only one that goes out to the internet. It can be pointed
at one country, and told how many articles to take from each source:

    python -m scrapers read                  every source, 25 each
    python -m scrapers read China            just sources covering China
    python -m scrapers read China --max 5    ...and go easy on them
"""

import sys

import config
from scrapers import sources


GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
DIM = "\033[2m"
BOLD = "\033[1m"
OFF = "\033[0m"


def _plain(text: str) -> str:
    """Strips colour when output is being saved to a file rather than read."""
    if sys.stdout.isatty():
        return text
    for code in (GREEN, YELLOW, RED, DIM, BOLD, OFF):
        text = text.replace(code, "")
    return text


def say(text: str = "") -> None:
    print(_plain(text))


def _show_notes(notes) -> int:
    """Prints problems and warnings. Returns the number of real problems."""
    problems = sources.fatal_notes(notes)
    cautions = sources.warnings(notes)

    if problems:
        say(f"\n{RED}{BOLD}{len(problems)} thing(s) need fixing:{OFF}\n")
        for note in problems:
            where = f"line {note.line}" if note.line else "in the file"
            say(f"  {RED}x{OFF} {BOLD}{where}{OFF}: {note.message}\n")

    if cautions:
        say(f"\n{YELLOW}{len(cautions)} thing(s) worth a look:{OFF}\n")
        for note in cautions:
            where = f"line {note.line}" if note.line else "in the file"
            say(f"  {YELLOW}!{OFF} {BOLD}{where}{OFF}: {note.message}\n")

    return len(problems)


def command_check() -> int:
    """Reads the source list and reports anything wrong. Changes nothing."""
    say(f"{BOLD}Checking your source list{OFF}")
    say(f"{DIM}{config.SOURCE_LIST_PATH}{OFF}")

    try:
        entries, notes = sources.read_source_list()
    except sources.SourceListProblem as problem:
        say(f"\n{RED}{BOLD}The source list could not be read.{OFF}\n")
        say(str(problem))
        return 1

    websites = [e for e in entries if e["kind"] == "website"]
    pdfs = [e for e in entries if e["kind"] == "pdf"]
    switched_on = [e for e in entries if e.get("active")]

    say(
        f"\nFound {BOLD}{len(websites)}{OFF} website(s) and "
        f"{BOLD}{len(pdfs)}{OFF} PDF report(s). "
        f"{BOLD}{len(switched_on)}{OFF} switched on."
    )

    problem_count = _show_notes(notes)

    if problem_count:
        say(f"{RED}Nothing has been changed.{OFF} Fix the above and run this "
            f"again.\n")
        return 1

    say(f"\n{GREEN}{BOLD}All good.{OFF} Your source list is ready to use.")
    say(f"{DIM}To put it into the database, run:  python -m scrapers apply{OFF}\n")
    return 0


def command_list() -> int:
    """Shows every source and when it was last read."""
    from db import connection
    from db.queries import source_inventory

    with connection() as conn:
        rows = source_inventory(conn)

    if not rows:
        say(f"\n{YELLOW}Nothing in the database yet.{OFF}")
        say("Run:  python -m scrapers apply\n")
        return 0

    say(f"\n{BOLD}What we are reading{OFF}\n")
    header = (
        f"  {'':2} {'NAME':<38} {'TRUST':>5}  {'COUNTRIES':<20} "
        f"{'DOCS':>5}  LAST READ"
    )
    say(f"{DIM}{header}{OFF}")
    say(f"{DIM}  {'-' * 96}{OFF}")

    for row in rows:
        (slug, name, fetch_mode, rank, active, last_read, docs,
         failures, last_error, covers_all, codes) = row

        mark = f"{GREEN}on{OFF}" if active else f"{DIM}--{OFF}"
        where = "everywhere" if covers_all else (codes or "(none set)")
        when = last_read.strftime("%Y-%m-%d %H:%M") if last_read else "never"

        name_shown = name if len(name) <= 38 else name[:35] + "..."
        kind_mark = {
            "pdf": " [pdf]",
            "rendered": " [browser]",
            "by_hand": " [by hand]",
            "imported": " [imported]",
        }.get(fetch_mode, "")

        # A source we never visit has not "never been read" -- there is
        # nothing waiting to happen, so saying "never" would read as a
        # problem rather than as the arrangement.
        if fetch_mode in ("by_hand", "imported") and last_read is None:
            when = "not applicable"

        say(
            f"  {mark} {name_shown:<38} {rank:>5}  {where:<20} "
            f"{docs:>5}  {when}{DIM}{kind_mark}{OFF}"
        )

        if failures:
            say(
                f"     {RED}failed {failures} time(s) in a row{OFF}"
                f"{DIM} -- {(last_error or '')[:70]}{OFF}"
            )

    switched_off = sum(1 for r in rows if not r[4])
    by_hand = sum(1 for r in rows if r[4] and r[2] == "by_hand")
    never_read = sum(
        1 for r in rows if r[4] and r[5] is None and r[2] not in ("by_hand", "pdf")
    )

    say("")
    if switched_off:
        say(f"{DIM}{switched_off} source(s) switched off. Everything ever "
            f"saved from them is still here.{OFF}")
    if by_hand:
        say(f"{DIM}{by_hand} source(s) are read by hand -- we never visit "
            f"them automatically.{OFF}")
        say(f"{DIM}Download their reports in your browser and drop them into "
            f"sources/uploads/.{OFF}")
    if never_read:
        say(f"{YELLOW}{never_read} source(s) have never been read yet.{OFF}")
    say("")
    return 0


def command_apply() -> int:
    """Puts the source list into the database."""
    from db import connection

    say(f"{BOLD}Applying your source list{OFF}\n")

    try:
        entries, notes = sources.read_source_list()
    except sources.SourceListProblem as problem:
        say(f"{RED}The source list could not be read.{OFF}\n")
        say(str(problem))
        return 1

    if _show_notes(notes):
        say(f"{RED}Nothing has been changed.{OFF} Fix the problems above "
            f"first.\n")
        return 1

    with connection() as conn:
        summary = sources.apply_to_database(conn, entries)

    say(f"  {GREEN}added{OFF}        {summary['added']}")
    say(f"  {DIM}updated{OFF}      {summary['updated']}")
    if summary["countries_added"]:
        say(f"  {GREEN}new countries{OFF} {summary['countries_added']}")

    if summary["switched_off"]:
        say(f"\n  {YELLOW}switched off  {summary['switched_off']}{OFF}"
            f"{DIM} (no longer in your list){OFF}")
        for slug in summary["switched_off_names"]:
            say(f"    {DIM}- {slug}{OFF}")
        say(f"\n  {DIM}Nothing was deleted. Everything ever saved from those "
            f"sources is still here,{OFF}")
        say(f"  {DIM}because our records cite it. We simply stop reading "
            f"from them.{OFF}")

    say(f"\n{GREEN}{BOLD}Done.{OFF}\n")
    return 0


def command_pdfs() -> int:
    """Reads any PDF reports that are waiting."""
    from scrapers import pdf_intake

    return pdf_intake.read_waiting_pdfs()


def command_read() -> int:
    """Goes out and reads the websites in the source list."""
    from db import connection
    from scrapers import fetch

    countries = [
        word for word in sys.argv[2:] if not word.startswith("-")
    ] or None

    article_limit = fetch.DEFAULT_ARTICLE_LIMIT
    if "--max" in sys.argv:
        try:
            article_limit = int(sys.argv[sys.argv.index("--max") + 1])
        except (IndexError, ValueError):
            say(f"{RED}--max needs a number after it, like: --max 10{OFF}")
            return 1

    where = f" about {', '.join(countries)}" if countries else ""
    say(f"{BOLD}Reading websites{where}{OFF}")
    say(f"{DIM}Up to {article_limit} articles per source. "
        f"This goes out to the internet, and pauses between pages "
        f"so we stay welcome.{OFF}\n")

    def report(result):
        if result.problem:
            say(f"  {YELLOW}skipped{OFF} {result.source_name}")
            say(f"          {DIM}{result.problem}{OFF}")
            return

        bits = [f"{GREEN}{result.articles_saved} new{OFF}"]
        if result.already_had:
            bits.append(f"{DIM}{result.already_had} already had{OFF}")
        if result.too_short:
            bits.append(f"{DIM}{result.too_short} not articles{OFF}")
        if result.blocked_by_robots:
            bits.append(f"{YELLOW}{result.blocked_by_robots} off limits{OFF}")
        if result.failed:
            bits.append(f"{RED}{result.failed} failed{OFF}")
        say(f"  {result.source_name:<40} " + "  ".join(bits))

    with connection() as conn:
        summary = fetch.run_a_reading(
            conn,
            countries=countries,
            mode="targeted" if countries else "sweep",
            article_limit=article_limit,
            on_source=report,
        )

    say(f"\n{BOLD}{summary['articles_saved']} new article(s) saved{OFF} "
        f"from {summary['sources_tried']} source(s).")

    if summary["too_short"]:
        say(f"{DIM}{summary['too_short']} page(s) had too little writing on "
            f"them to be articles -- usually listing pages.{OFF}")
    if summary["blocked_by_robots"]:
        say(f"{DIM}{summary['blocked_by_robots']} page(s) were off limits "
            f"according to the site's own rules. We respected that.{OFF}")

    if summary["articles_saved"]:
        say(f"\n{DIM}Next: python backfill.py all   "
            f"(so they can be searched){OFF}")
    say("")
    return 0


def command_probe() -> int:
    """Checks whether sources can actually be read. Saves nothing.

        python -m scrapers probe                    every source in the list
        python -m scrapers probe https://a-site/    one address, before adding it

    Worth running on any source BEFORE committing to it. Whether a site
    allows automated reading is not something that can be told from the
    outside, and it is better to find out now than halfway through a
    gathering run.
    """
    from db import connection
    from scrapers import fetch

    given = [word for word in sys.argv[2:] if not word.startswith("-")]

    if given:
        to_check = [{"name": address, "url": address} for address in given]
    else:
        try:
            entries, _notes = sources.read_source_list()
        except sources.SourceListProblem as problem:
            say(f"{RED}{problem}{OFF}")
            return 1
        to_check = [
            {"name": entry["name"], "url": entry["url"], "kind": entry["fetch_mode"]}
            for entry in entries
            if entry["kind"] == "website" and entry.get("url")
        ]

    if not to_check:
        say(f"{YELLOW}Nothing to check.{OFF}")
        return 0

    say(f"{BOLD}Checking whether {len(to_check)} source(s) can be read{OFF}")
    say(f"{DIM}Nothing is saved. Each site gets one listing page and one "
        f"sample article, no more.{OFF}\n")

    keeper = fetch._PolitenessKeeper()
    verdicts = {}

    for source in to_check:
        if source.get("kind") == "by_hand":
            say(f"  {DIM}by hand{OFF}      {source['name']}")
            say(f"               {DIM}already marked as read by hand -- "
                f"not checked{OFF}\n")
            verdicts["by hand"] = verdicts.get("by hand", 0) + 1
            continue

        found = fetch.probe_source(source["url"], politeness=keeper)
        verdicts[found["verdict"]] = verdicts.get(found["verdict"], 0) + 1

        colour = {
            "readable": GREEN,
            "by hand": YELLOW,
            "needs browser": YELLOW,
            "thin": YELLOW,
            "no articles found": YELLOW,
            "unreachable": RED,
            "bad address": RED,
        }.get(found["verdict"], "")

        say(f"  {colour}{found['verdict']:<12}{OFF} {source['name']}")
        say(f"               {DIM}{found['explanation']}{OFF}")

        asked = found.get("wait_they_ask_for")
        if asked and asked > 5:
            minutes = (asked * 25) / 60
            say(f"               {YELLOW}asks for {asked:.0f}s between pages"
                f"{OFF}{DIM} -- 25 articles would take about "
                f"{minutes:.0f} minutes{OFF}")
        if found.get("sample_title"):
            say(f"               {DIM}sample: {found['sample_title'][:60]}{OFF}")
        say("")

    say(f"{BOLD}Summary{OFF}")
    for verdict, count in sorted(verdicts.items(), key=lambda pair: -pair[1]):
        say(f"  {count:>3}  {verdict}")

    if verdicts.get("by hand"):
        say(f"\n{DIM}Anything marked \"by hand\" should get "
            f"read_by_hand: true in the source list.{OFF}")
    say("")
    return 0


def command_diagnose() -> int:
    """Works out WHY a source will not load, layer by layer.

        python -m scrapers diagnose                    every source
        python -m scrapers diagnose https://a-site/    one address

    Slower than `probe` and far more informative. Use it when something
    will not load and you need to know whether that is their decision or
    our problem -- because those call for opposite responses.
    """
    from scrapers import diagnose as checker

    given = [word for word in sys.argv[2:] if not word.startswith("-")]

    if given:
        addresses = given
    else:
        try:
            entries, _notes = sources.read_source_list()
        except sources.SourceListProblem as problem:
            say(f"{RED}{problem}{OFF}")
            return 1
        addresses = [
            entry["url"] for entry in entries
            if entry["kind"] == "website" and entry.get("url")
            and entry["fetch_mode"] != "by_hand"
        ]

    say(f"{BOLD}Working out why {len(addresses)} address(es) will or will not "
        f"load{OFF}")
    say(f"{DIM}Nothing is saved. Each one is patient -- up to a minute -- so "
        f"this takes a while.{OFF}\n")

    colours = {
        "readable": GREEN,
        "slow but readable": GREEN,
        "refusing us": YELLOW,
        "no articles found": YELLOW,
        "connection hangs": RED,
        "connection refused": RED,
        "name does not resolve": RED,
        "secure handshake failed": RED,
        "server error": RED,
    }

    tally = {}
    for address in addresses:
        finding = checker.diagnose(address)
        verdict = finding["verdict"]
        tally[verdict] = tally.get(verdict, 0) + 1
        colour = colours.get(verdict, "")

        say(f"  {colour}{verdict:<22}{OFF} {address[:70]}")

        layers = finding.get("layers", {})
        bits = []
        if "name" in layers and layers["name"].get("ok"):
            bits.append(f"resolves to {len(layers['name']['addresses'])} address(es)")
        if "connection" in layers and layers["connection"].get("ok"):
            bits.append(f"connects in {layers['connection']['seconds']}s")
        if "handshake" in layers and layers["handshake"].get("ok"):
            bits.append(f"{layers['handshake'].get('protocol')}")
        if "server" in layers and layers["server"].get("ok"):
            server = layers["server"]
            bits.append(f"HTTP {server['status']} in {server['seconds']}s")
        if "content" in layers:
            bits.append(f"{layers['content']['article_links']} article links")
        if bits:
            say(f"      {DIM}{' · '.join(bits)}{OFF}")

        for layer in ("name", "connection", "handshake", "server"):
            if layer in layers and not layers[layer].get("ok"):
                say(f"      {DIM}failed at: {layers[layer].get('problem')}{OFF}")
                break

        if finding.get("note"):
            say(f"      {YELLOW}{finding['note']}{OFF}")
        if finding.get("advice"):
            say(f"      {DIM}-> {finding['advice']}{OFF}")
        say("")

    say(f"{BOLD}Summary{OFF}")
    for verdict, count in sorted(tally.items(), key=lambda pair: -pair[1]):
        say(f"  {colours.get(verdict, '')}{count:>3}  {verdict}{OFF}")

    hanging = tally.get("connection hangs", 0)
    if hanging:
        say(f"\n{DIM}{hanging} address(es) hang rather than refusing. Nothing "
            f"is saying no to us there --{OFF}")
        say(f"{DIM}the connection simply never completes. That is distance or "
            f"packet loss, and it is{OFF}")
        say(f"{DIM}the case for reading them from a machine closer to them.{OFF}")

    refusing = tally.get("refusing us", 0)
    if refusing:
        say(f"\n{DIM}{refusing} address(es) are refusing us outright. Those "
            f"should be marked read_by_hand{OFF}")
        say(f"{DIM}rather than worked around.{OFF}")
    say("")
    return 0


def command_help() -> int:
    say(__doc__)
    return 0


COMMANDS = {
    "check": command_check,
    "list": command_list,
    "apply": command_apply,
    "sync": command_apply,      # a name people reach for
    "pdfs": command_pdfs,
    "read": command_read,
    "probe": command_probe,
    "diagnose": command_diagnose,
    "help": command_help,
}


def main() -> int:
    what = sys.argv[1].lower() if len(sys.argv) > 1 else "help"

    if what not in COMMANDS:
        say(f"{RED}There is no command called \"{what}\".{OFF}\n")
        say(f"Try one of: {', '.join(sorted(set(COMMANDS) - {'sync'}))}\n")
        return 1

    try:
        return COMMANDS[what]()
    except KeyboardInterrupt:
        say("\nStopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
