"""
Reading websites.

Visits the sources in your list, finds the individual articles on each
one, pulls out the actual writing, and saves each as a document.

    python -m scrapers read                    every source
    python -m scrapers read China              one country
    python -m scrapers read China --max 20     ...and go easy

HOW WE TRY TO BE A GOOD VISITOR

  * We say who we are in every request rather than pretending to be
    somebody's browser.
  * We read each site's robots file first and stay out of anywhere it
    asks us not to go.
  * We wait between pages, by the amount set for that source in
    scrapers/sources.yaml, and wait considerably longer if a site tells
    us we are going too fast.
  * We never fetch a page we already have.

None of this is politeness for its own sake. A source that blocks us is
a source we have lost, and these are not sites with an alternative.

THE PART THAT MATTERS MOST FOR QUALITY
Pulling the ARTICLE out of a page and leaving behind the menus, the
cookie banner, the "related stories" strip and the footer. If that
boilerplate ends up inside our documents, every page from a site starts
to resemble every other page from that site, and the duplicate-spotting
degrades without anybody noticing. We use a dedicated tool for this
(trafilatura) rather than a hand-rolled guess.

A page that yields too little text is SKIPPED and reported, never saved
as a nearly-empty document. This is the same rule scanned PDFs follow,
for the same reason: an empty document looks like a real source with
nothing in it, and quietly pollutes everything downstream.
"""

import time
import urllib.parse
import urllib.robotparser
from dataclasses import dataclass, field

import requests
import trafilatura
from bs4 import BeautifulSoup

from db.queries import (
    note_failed_read,
    note_successful_read,
    save_document,
    which_sources_to_read,
)

# We identify ourselves honestly. If a site owner wants to know who is
# reading them, or wants to get in touch, this is how.
USER_AGENT = (
    "CountryFeatureDatabase/1.0 (research aggregator; contact your administrator)"
)

# How long to wait for a page before giving up.
PAGE_TIMEOUT_SECONDS = 20

# Below this many characters we do not believe we found an article.
#
# Set by the same reasoning as the PDF equivalent: a page whose article
# did not extract properly usually still yields a scrap or two -- a
# headline, a date, a cookie notice. Zero would let those through as
# "readable" and produce a document containing the word "Subscribe".
MINIMUM_ARTICLE_CHARACTERS = 400

# How many articles to take from one source in a single run, unless told
# otherwise. A limit rather than everything, because the first run against
# a new source is exactly when a mistake is most expensive.
DEFAULT_ARTICLE_LIMIT = 25

# How many articles to try when checking whether a source is readable.
# We stop early as soon as one reads properly, so this is the cost of a
# doubtful site rather than of every site.
PROBE_SAMPLE_LIMIT = 4

# Paths that are almost never an article. Checked as a plain substring of
# the address, which is crude and deliberately so -- being too eager here
# would drop real articles, and anything wrongly kept gets caught by the
# too-short check anyway.
NOT_AN_ARTICLE = (
    "/tag/", "/tags/", "/category/", "/categories/", "/author/", "/authors/",
    "/search", "/login", "/signin", "/register", "/subscribe", "/donate",
    "/privacy", "/terms", "/cookie", "/contact", "/about", "/rss", "/feed",
    "/newsletter", "/events/", "/people/", "/staff/", "/jobs", "/careers",
)

# Endings we do not try to read as a web page. PDFs are deliberately in
# this list: there is already a proper path for reports, which asks a
# person for the trust rating and the country, and quietly hoovering up
# every linked PDF would bypass it.
NOT_A_WEB_PAGE = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip",
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".mp3", ".mp4", ".xml",
)


@dataclass
class ReadingResult:
    """What happened while reading one source."""

    source_name: str
    articles_saved: int = 0
    already_had: int = 0
    too_short: int = 0
    blocked_by_robots: int = 0
    failed: int = 0
    problem: str = None
    # What we actually waited between pages, which may be longer than the
    # source list asked for if the site itself requested more.
    wait_seconds_used: float = None
    skipped_reasons: list = field(default_factory=list)


class _PolitenessKeeper:
    """Remembers when we last visited each site, and its robots rules.

    One of these per run. Keeping the state here rather than in a
    global means a test can make its own without leaking anything into
    the next test.
    """

    def __init__(self):
        self._last_visited = {}
        self._robots = {}

    @staticmethod
    def _host_of(url: str) -> str:
        parts = urllib.parse.urlparse(url)
        return f"{parts.scheme}://{parts.netloc}"

    def wait_if_needed(self, url: str, wait_seconds: float) -> None:
        host = self._host_of(url)
        last = self._last_visited.get(host)
        if last is not None:
            still_to_wait = wait_seconds - (time.monotonic() - last)
            if still_to_wait > 0:
                time.sleep(still_to_wait)
        self._last_visited[host] = time.monotonic()

    def note_a_visit(self, url: str) -> None:
        self._last_visited[self._host_of(url)] = time.monotonic()

    def _rules_for(self, host: str):
        """Reads a site's robots file once per run. Returns (rules, wait).

        WE FETCH IT OURSELVES, WITH OUR OWN NAME ON THE REQUEST, rather
        than letting Python's built-in reader do it. That reader sends
        Python's default identity, which a great many sites block outright
        -- and a blocked robots file counts as "stay out of everywhere".
        The result is that we quietly excluded ourselves from sites that
        were perfectly happy for us to read them.

        Measured on our own source list: this affected the CSIS China
        Power Project, whose robots file actually says we may read
        anything, and which we were skipping entirely.
        """
        if host in self._robots:
            return self._robots[host]

        answer = (None, None)
        try:
            response = requests.get(
                f"{host}/robots.txt",
                timeout=PAGE_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            )
            if response.status_code in (401, 403):
                # The site is explicitly refusing to show us its rules.
                # The standard says treat that as "stay out", and we do.
                # Working around a refusal would be exactly the wrong
                # thing, so instead we skip the source and say so, and a
                # person can decide whether to ask them for access.
                answer = ("refused", None)
            elif response.status_code < 400:
                rules = urllib.robotparser.RobotFileParser()
                rules.parse(response.text.splitlines())
                answer = (rules, self._stated_delay(response.text))
            # Anything else -- most often a 404 -- means the site has no
            # robots file and so has not asked us to stay out of anywhere.
        except Exception:
            # Unreachable. We allow the visit: treating one hiccup as a
            # refusal would silently cost us a source for good.
            answer = (None, None)

        self._robots[host] = answer
        return answer

    @staticmethod
    def _stated_delay(robots_text: str):
        """How long the site asks us to wait between pages, if it says.

        READ OUT OF THE FILE BY HAND, rather than using Python's built-in
        reader, because that reader throws the value away whenever it is
        written with a decimal point. It checks whether the text is all
        digits before converting, and "100.00" is not, so the request is
        silently ignored.

        This is not hypothetical: the Jamestown Foundation, already on
        our source list, writes exactly "Crawl-delay: 100.00". Relying on
        the built-in reader means ignoring a hundred-second request from
        a source we want to keep.
        """
        applies_to_us = False
        longest = None

        for raw_line in (robots_text or "").splitlines():
            line = raw_line.split("#")[0].strip()
            if not line or ":" not in line:
                continue

            key, _, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip()

            if key == "user-agent":
                agent = value.lower()
                applies_to_us = agent == "*" or agent in USER_AGENT.lower()
            elif key == "crawl-delay" and applies_to_us:
                try:
                    asked_for = float(value)
                except ValueError:
                    continue
                if asked_for >= 0:
                    longest = asked_for if longest is None else max(longest, asked_for)

        return longest

    def are_we_allowed(self, url: str) -> bool:
        """Whether the site's own rules permit us to read this page."""
        rules, _wait = self._rules_for(self._host_of(url))

        if rules == "refused":
            return False
        if rules is None:
            return True

        try:
            return rules.can_fetch(USER_AGENT, url)
        except Exception:
            return True

    def how_long_to_wait(self, url: str, our_setting: float) -> float:
        """How long to wait before the next page on this site.

        Whichever is longer: what the source list says, or what the site
        itself asks for. Sites state this in their robots file and it is
        a real request, not a suggestion.

        Worth knowing before a bulk run: measured on our own source list,
        the Jamestown Foundation asks for a hundred seconds between
        pages. Twenty-five articles from them is therefore about
        forty minutes, not a minute and a half. That is not something to
        work around -- it is the price of being allowed to read them at
        all -- but it does need planning for.
        """
        _rules, stated = self._rules_for(self._host_of(url))
        if stated is None:
            return our_setting
        return max(our_setting, stated)


def fetch_page(url: str, timeout: int = PAGE_TIMEOUT_SECONDS) -> tuple:
    """Fetches one page. Returns (html, status code).

    Raises for anything that means we should stop trying this source for
    now, rather than hammering a site that is already struggling.
    """
    response = requests.get(
        url,
        timeout=timeout,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en",
        },
    )

    # "Slow down" and "I am overloaded". Backing off here is the
    # difference between a site tolerating us and blocking us.
    if response.status_code in (429, 503):
        raise TooFast(
            f"{url} asked us to slow down (code {response.status_code}). "
            "Raise wait_seconds for this source in scrapers/sources.yaml."
        )

    response.raise_for_status()
    return response.text, response.status_code


class TooFast(Exception):
    """A site asked us to slow down."""


def find_article_links(html: str, page_url: str, limit: int = None) -> list:
    """Finds the links on an index page that look like individual articles.

    This is guesswork and is meant to be. Sites organise themselves
    however they like, so the rules below are deliberately loose: keep
    anything on the same site that is not obviously a menu item, and let
    the too-short check further on throw out whatever slipped past. Being
    strict here would silently lose real articles, which is the mistake
    that is hard to notice.

    Links are returned in the order they appear, which on nearly every
    news or research site means newest first.
    """
    soup = BeautifulSoup(html, "lxml")
    here = urllib.parse.urlparse(page_url)

    found = []
    seen = set()

    for anchor in soup.find_all("a", href=True):
        address = anchor["href"].strip()
        if not address or address.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue

        full = urllib.parse.urljoin(page_url, address)
        full, _fragment = urllib.parse.urldefrag(full)
        there = urllib.parse.urlparse(full)

        if there.scheme not in ("http", "https"):
            continue
        # Stay on the site we were pointed at. Following links off it
        # would quietly turn one approved source into all of the web.
        if there.netloc != here.netloc:
            continue
        if full.rstrip("/") == page_url.rstrip("/"):
            continue

        lowered = full.lower()
        if lowered.endswith(NOT_A_WEB_PAGE):
            continue
        if any(fragment in lowered for fragment in NOT_AN_ARTICLE):
            continue
        # A bare section page ("/research/") is a list of articles, not an
        # article. Anything with real depth or a long final part is more
        # likely to be a piece of writing.
        path_parts = [part for part in there.path.split("/") if part]
        if not path_parts:
            continue
        if len(path_parts) < 2 and len(path_parts[-1]) < 12:
            continue

        if full in seen:
            continue
        seen.add(full)
        found.append(full)

        if limit and len(found) >= limit:
            break

    return found


def extract_article(html: str, url: str = None) -> dict:
    """Pulls the article out of a page, leaving the furniture behind.

    Returns the title, the text, and the publication date if the page
    states one. `enough` says whether we believe we actually found an
    article -- callers must check it rather than saving whatever came
    back.
    """
    text = None
    title = None
    published = None

    try:
        extracted = trafilatura.extract(
            html,
            url=url,
            include_comments=False,     # reader comments are not the article
            include_tables=True,        # but tables often ARE the figures
            favor_precision=True,       # when unsure, leave it out
            with_metadata=True,
            output_format="json",
        )
        if extracted:
            import json

            parsed = json.loads(extracted)
            text = (parsed.get("text") or "").strip()
            title = (parsed.get("title") or "").strip() or None
            published = (parsed.get("date") or "").strip() or None
    except Exception:
        # Falls through to the simpler attempt below. A tool failing on
        # one odd page should not lose us the page.
        text = None

    if not text:
        # Last resort: strip the obvious furniture and take what is left.
        # Worse than the proper extraction, but better than nothing, and
        # the length check still guards what gets saved.
        soup = BeautifulSoup(html, "lxml")
        for unwanted in soup(["script", "style", "nav", "header", "footer",
                              "aside", "form", "noscript"]):
            unwanted.decompose()
        body = soup.find("article") or soup.find("main") or soup.body or soup
        text = " ".join(body.get_text(" ", strip=True).split())
        if not title and soup.title:
            title = soup.title.get_text(strip=True) or None

    characters = len(" ".join((text or "").split()))

    return {
        "title": title,
        "text": text or "",
        "published": published,
        "characters": characters,
        "enough": characters >= MINIMUM_ARTICLE_CHARACTERS,
    }


def read_one_source(
    conn,
    source,
    reading_run_id=None,
    article_limit: int = DEFAULT_ARTICLE_LIMIT,
    politeness: _PolitenessKeeper = None,
    on_progress=None,
) -> ReadingResult:
    """Reads one source: its index page, then the articles listed on it.

    `source` is one of the entries which_sources_to_read() hands back.
    """
    politeness = politeness or _PolitenessKeeper()
    result = ReadingResult(source_name=source["name"])

    # Written the long way round on purpose. The obvious shorthand --
    # `source.get("wait_seconds") or 3` -- treats a wait of zero as "not
    # set" and silently substitutes three seconds, so a source
    # deliberately set to wait no time at all would quietly wait anyway.
    wait_seconds = source.get("wait_seconds")
    wait_seconds = 3.0 if wait_seconds is None else float(wait_seconds)
    index_url = source.get("url")

    if not index_url:
        result.problem = "no web address set for this source"
        return result

    if source.get("fetch_mode") == "by_hand":
        # Should not normally get here -- which_sources_to_read leaves
        # these out. Handled anyway so that calling this directly with
        # one cannot accidentally visit a site we have undertaken not to.
        result.problem = (
            "this source is marked as read by hand, so we never visit it. "
            "Its reports are downloaded by a person and dropped into "
            "sources/uploads/."
        )
        return result

    if source.get("fetch_mode") == "rendered":
        result.problem = (
            "this source needs a full browser to read, which is not built yet. "
            "Its needs_javascript setting is true."
        )
        return result

    if not politeness.are_we_allowed(index_url):
        result.problem = (
            "this site's own rules ask us not to read it, so we have not. "
            "If we should have access, that is a conversation to have with "
            "them rather than something to work around."
        )
        result.blocked_by_robots += 1
        return result

    # The site may ask for longer between pages than our source list does.
    # Whichever is longer wins.
    wait_seconds = politeness.how_long_to_wait(index_url, wait_seconds)
    result.wait_seconds_used = wait_seconds

    try:
        politeness.wait_if_needed(index_url, wait_seconds)
        html, _status = fetch_page(index_url)
    except Exception as problem:
        result.problem = str(problem)
        result.failed += 1
        note_failed_read(conn, source["source_id"], problem)
        return result

    links = find_article_links(html, index_url, limit=article_limit * 3)

    # Anything we already have, we do not fetch again. Checked before
    # visiting rather than after, so a repeat run costs a site nothing.
    already_known = {
        row[0]
        for row in conn.execute(
            "SELECT origin_ref FROM documents WHERE source_id = %s",
            (source["source_id"],),
        )
    }

    saved_this_time = 0

    for link in links:
        if saved_this_time >= article_limit:
            break

        if link in already_known:
            result.already_had += 1
            continue

        if not politeness.are_we_allowed(link):
            result.blocked_by_robots += 1
            continue

        try:
            politeness.wait_if_needed(link, wait_seconds)
            article_html, status = fetch_page(link)
        except TooFast as problem:
            # Stop reading this source entirely rather than carrying on.
            result.problem = str(problem)
            note_failed_read(conn, source["source_id"], problem)
            break
        except Exception as problem:
            result.failed += 1
            result.skipped_reasons.append(f"{link}: {problem}")
            continue

        article = extract_article(article_html, link)

        if not article["enough"]:
            result.too_short += 1
            result.skipped_reasons.append(
                f"{link}: only {article['characters']} characters of article "
                "found -- probably a listing page rather than a piece of writing"
            )
            continue

        _document_id, was_new = save_document(
            conn,
            source_id=source["source_id"],
            origin_ref=link,
            original_text=article["text"],
            kind="web",
            url=link,
            title=article["title"],
            reading_run_id=reading_run_id,
            http_status=status,
            published_at=_a_date_or_nothing(article["published"]),
            country_ids=(
                [source["country_id"]]
                # A source that covers everywhere cannot tell us which
                # country an article is about -- that has to be decided
                # per article, later, by a person or by the filing step.
                if not source.get("applies_to_all_countries")
                else []
            ),
        )

        if was_new:
            result.articles_saved += 1
            saved_this_time += 1
        else:
            result.already_had += 1

        if on_progress:
            on_progress(result)

    if result.articles_saved or not result.problem:
        note_successful_read(conn, source["source_id"], result.articles_saved)

    return result


def _a_date_or_nothing(value):
    """Accepts a date if it really is one, otherwise records nothing.

    A wrong date is much worse than a missing one: it would file the
    article's contents at the wrong point in time, which is the one thing
    a dated history must not get wrong.
    """
    if not value:
        return None
    import datetime

    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def probe_source(url: str, wait_seconds: float = 3,
                 politeness: _PolitenessKeeper = None) -> dict:
    """Checks whether a source can actually be read, without saving anything.

    For use BEFORE adding a source to the list, because "we can reach it"
    turned out not to be safe to assume -- RAND blocks automated reading
    of their whole site, and there is no way to tell from the outside
    without asking.

    Deliberately gentle: it fetches the listing page and ONE article from
    it, and nothing else. Enough to answer the question, not enough to be
    a nuisance to somebody we have not even decided to read yet.

    Nothing is written to the database. This only ever looks.
    """
    politeness = politeness or _PolitenessKeeper()

    finding = {
        "url": url,
        "reachable": False,
        "allowed": None,
        "wait_they_ask_for": None,
        "article_links_found": 0,
        "sample_characters": 0,
        "sample_title": None,
        "verdict": None,
        "explanation": None,
    }

    if not url or not str(url).strip().lower().startswith(("http://", "https://")):
        finding["verdict"] = "bad address"
        finding["explanation"] = (
            "That does not look like a web address. It should start with "
            "https://"
        )
        return finding

    finding["allowed"] = politeness.are_we_allowed(url)
    finding["wait_they_ask_for"] = politeness.how_long_to_wait(url, wait_seconds)

    if not finding["allowed"]:
        finding["verdict"] = "by hand"
        finding["explanation"] = (
            "This site's rules ask us not to read it automatically. Add it "
            "with read_by_hand: true and bring its reports in as PDFs."
        )
        return finding

    try:
        politeness.wait_if_needed(url, finding["wait_they_ask_for"])
        html, _status = fetch_page(url)
        finding["reachable"] = True
    except Exception as problem:
        finding["verdict"] = "unreachable"
        finding["explanation"] = f"We could not fetch that page: {problem}"
        return finding

    links = find_article_links(html, url, limit=60)
    finding["article_links_found"] = len(links)

    if not links:
        # Very often this means the page builds itself in the browser, so
        # what we received had no links in it yet.
        finding["verdict"] = "no articles found"
        finding["explanation"] = (
            "We reached the page but found no article links on it. Either "
            "this is not a listing page, or the page fills itself in inside "
            "a browser -- try needs_javascript: true once that path exists."
        )
        return finding

    # Sample a few, and keep the best.
    #
    # NOT just the first one. The first link on a listing page is often
    # still a menu item that slipped past the filtering, and judging a
    # whole source on it condemns sites that are perfectly readable --
    # measured: the Institute for the Study of War was being written off
    # on the strength of a page called "Map Room".
    #
    # We stop as soon as one reads properly, so a site that works costs
    # one sample and only a doubtful one costs three. That matters on a
    # site asking a hundred seconds between pages.
    for candidate in links[: PROBE_SAMPLE_LIMIT]:
        if not politeness.are_we_allowed(candidate):
            continue
        try:
            politeness.wait_if_needed(candidate, finding["wait_they_ask_for"])
            article_html, _status = fetch_page(candidate)
        except Exception:
            continue

        article = extract_article(article_html, candidate)
        if article["characters"] > finding["sample_characters"]:
            finding["sample_characters"] = article["characters"]
            finding["sample_title"] = article["title"]
            finding["sample_url"] = candidate

        if article["enough"]:
            break

    if finding["sample_characters"] >= MINIMUM_ARTICLE_CHARACTERS:
        finding["verdict"] = "readable"
        finding["explanation"] = (
            f"Found {len(links)} article link(s), and a sample article read "
            f"cleanly ({finding['sample_characters']:,} characters)."
        )
    elif finding["sample_characters"] > 0:
        finding["verdict"] = "thin"
        finding["explanation"] = (
            f"Found {len(links)} link(s), but the sample article only gave "
            f"{finding['sample_characters']} characters. Either the pieces "
            "are very short, or the writing is not where we expect it."
        )
    else:
        finding["verdict"] = "thin"
        finding["explanation"] = (
            f"Found {len(links)} link(s), but no readable text came out of "
            "the sample. Worth looking at by hand before adding."
        )

    return finding


def run_a_reading(
    conn,
    countries=None,
    silos=None,
    mode: str = "sweep",
    article_limit: int = DEFAULT_ARTICLE_LIMIT,
    on_source=None,
) -> dict:
    """Reads every source that matches, and records the run.

    `mode` is 'sweep' for the slow wide pass or 'targeted' for one
    country in a hurry. It is recorded because the two are treated
    differently further down the line.
    """
    pairings = which_sources_to_read(conn, countries=countries, silos=silos)

    # One source may be paired with several countries. We read it once.
    by_source = {}
    for pairing in pairings:
        by_source.setdefault(pairing["source_id"], pairing)

    run_id = conn.execute(
        """
        INSERT INTO reading_runs (mode, requested_countries, requested_silos)
             VALUES (%s, %s, %s) RETURNING id
        """,
        (mode, countries or None, silos or None),
    ).fetchone()[0]

    politeness = _PolitenessKeeper()
    results = []

    for source in by_source.values():
        result = read_one_source(
            conn, source, reading_run_id=run_id,
            article_limit=article_limit, politeness=politeness,
        )
        results.append(result)
        if on_source:
            on_source(result)

    total_saved = sum(r.articles_saved for r in results)

    conn.execute(
        """
        UPDATE reading_runs
           SET finished_at = now(), documents_read = %s, status = 'finished'
         WHERE id = %s
        """,
        (total_saved, run_id),
    )

    return {
        "run_id": run_id,
        "sources_tried": len(results),
        "articles_saved": total_saved,
        "already_had": sum(r.already_had for r in results),
        "too_short": sum(r.too_short for r in results),
        "blocked_by_robots": sum(r.blocked_by_robots for r in results),
        "failed": sum(r.failed for r in results),
        "results": results,
    }
