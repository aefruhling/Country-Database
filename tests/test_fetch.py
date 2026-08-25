"""
Checks the website reader.

None of these tests go out to the internet. They work on saved copies of
pages, which is both faster and means the tests give the same answer
whether or not a real site has been redesigned this week.
"""

import pytest

from scrapers import fetch

# A page shaped like a real think tank article: a navigation bar, a
# cookie banner, the actual writing, a "related" strip and a footer.
# The point of the test is that only the middle part survives.
AN_ARTICLE_PAGE = """
<!doctype html>
<html><head><title>PRC Naval Modernisation | Example Institute</title></head>
<body>
  <nav>
    <a href="/">Home</a> <a href="/research/">Research</a>
    <a href="/about">About us</a> <a href="/people/">Our people</a>
    <a href="/donate">Donate</a> <a href="/newsletter">Newsletter</a>
  </nav>
  <div id="cookie-banner">
    We use cookies to improve your experience. By continuing to browse
    this site you agree to our use of cookies. Accept all cookies.
  </div>
  <article>
    <h1>PRC Naval Modernisation Continues Through 2025</h1>
    <p>The People's Liberation Army Navy continued expansion of its surface
    fleet through 2025, with two additional Type 055 destroyers entering
    service at Dalian. Total displacement of commissioned surface combatants
    rose to an estimated 1.9 million tonnes, up from 1.7 million tonnes in
    the previous assessment period.</p>
    <p>Submarine construction at the Bohai shipyard proceeded more slowly
    than analysts had projected. The nuclear attack submarine force is
    assessed at twelve hulls, unchanged from the prior year, with two
    further units believed to be fitting out.</p>
    <p>Carrier aviation reached a milestone with the commissioning of the
    third aircraft carrier, which completed sea trials in late 2025. Air
    wing integration is expected to continue through 2027.</p>
  </article>
  <aside class="related">
    <h3>Related research</h3>
    <a href="/research/something-else">Another piece entirely</a>
  </aside>
  <footer>
    <p>Example Institute. All rights reserved. Privacy policy. Terms of use.
    Follow us on social media. Sign up to our newsletter for weekly updates.</p>
  </footer>
</body></html>
"""

AN_INDEX_PAGE = """
<!doctype html>
<html><body>
  <nav>
    <a href="/about">About</a>
    <a href="/people/jane-smith">Jane Smith</a>
    <a href="/donate">Donate</a>
    <a href="/tag/china">China tag</a>
  </nav>
  <main>
    <a href="/research/prc-naval-modernisation-2026">PRC Naval Modernisation</a>
    <a href="/research/semiconductor-controls-review">Semiconductor Controls</a>
    <a href="https://example.org/research/third-piece">A third piece</a>
    <a href="https://somewhere-else.com/their-article">Somebody else's site</a>
    <a href="/reports/annual-review.pdf">Annual review (PDF)</a>
    <a href="#top">Back to top</a>
    <a href="mailto:someone@example.org">Email us</a>
  </main>
</body></html>
"""

A_LISTING_PAGE = """
<!doctype html>
<html><body><main>
  <h1>Research</h1>
  <a href="/a">One</a> <a href="/b">Two</a> <a href="/c">Three</a>
</main></body></html>
"""


# ---------------------------------------------------------------------------
# Pulling the article out of a page
# ---------------------------------------------------------------------------

def test_the_article_survives_and_the_furniture_does_not():
    """The single biggest quality risk in the project."""
    found = fetch.extract_article(AN_ARTICLE_PAGE, "https://example.org/research/a")

    assert found["enough"] is True
    assert "Type 055 destroyers" in found["text"]
    assert "1.9 million tonnes" in found["text"]

    # And none of the surrounding furniture came with it.
    text = found["text"].lower()
    for furniture in ["cookies", "all rights reserved", "donate",
                      "sign up to our newsletter", "privacy policy"]:
        assert furniture not in text, f"{furniture!r} leaked into the article"


def test_the_title_is_found():
    found = fetch.extract_article(AN_ARTICLE_PAGE, "https://example.org/research/a")
    assert found["title"]
    assert "Naval" in found["title"]


def test_a_listing_page_is_recognised_as_not_an_article():
    """Otherwise every menu page becomes a document that matches nothing."""
    found = fetch.extract_article(A_LISTING_PAGE, "https://example.org/research/")
    assert found["enough"] is False
    assert found["characters"] < fetch.MINIMUM_ARTICLE_CHARACTERS


def test_an_empty_page_is_handled_without_falling_over():
    found = fetch.extract_article("", "https://example.org/")
    assert found["enough"] is False
    assert found["text"] == ""


def test_a_page_that_is_not_really_html_is_handled():
    found = fetch.extract_article("just some plain text", "https://example.org/")
    assert found["enough"] is False


# ---------------------------------------------------------------------------
# Finding the articles on an index page
# ---------------------------------------------------------------------------

def test_article_links_are_found_and_menu_links_are_not():
    links = fetch.find_article_links(AN_INDEX_PAGE, "https://example.org/research/")

    assert "https://example.org/research/prc-naval-modernisation-2026" in links
    assert "https://example.org/research/semiconductor-controls-review" in links
    assert "https://example.org/research/third-piece" in links

    joined = " ".join(links)
    assert "/about" not in joined
    assert "/donate" not in joined
    assert "/people/" not in joined
    assert "/tag/" not in joined


def test_we_stay_on_the_site_we_were_pointed_at():
    """Following links off it would turn one source into all of the web."""
    links = fetch.find_article_links(AN_INDEX_PAGE, "https://example.org/research/")
    assert not any("somewhere-else.com" in link for link in links)


def test_pdfs_and_images_are_left_alone():
    """There is already a proper path for reports that asks a person
    for the trust rating and the country. Hoovering up linked PDFs
    would go round it."""
    links = fetch.find_article_links(AN_INDEX_PAGE, "https://example.org/research/")
    assert not any(link.endswith(".pdf") for link in links)


def test_anchors_and_email_links_are_ignored():
    links = fetch.find_article_links(AN_INDEX_PAGE, "https://example.org/research/")
    assert not any(link.startswith("mailto:") for link in links)
    assert not any("#" in link for link in links)


def test_the_same_link_twice_is_only_returned_once():
    page = """<html><body><main>
        <a href="/research/the-same-piece">Once</a>
        <a href="/research/the-same-piece">And again</a>
    </main></body></html>"""
    links = fetch.find_article_links(page, "https://example.org/research/")
    assert len(links) == 1


def test_a_limit_is_respected():
    links = fetch.find_article_links(
        AN_INDEX_PAGE, "https://example.org/research/", limit=2
    )
    assert len(links) == 2


# ---------------------------------------------------------------------------
# Being a good visitor
# ---------------------------------------------------------------------------

def test_we_wait_between_pages_on_the_same_site():
    import time

    keeper = fetch._PolitenessKeeper()
    keeper.note_a_visit("https://example.org/one")

    started = time.monotonic()
    keeper.wait_if_needed("https://example.org/two", wait_seconds=0.3)
    waited = time.monotonic() - started

    assert waited >= 0.25


def test_we_do_not_wait_between_different_sites():
    import time

    keeper = fetch._PolitenessKeeper()
    keeper.note_a_visit("https://example.org/one")

    started = time.monotonic()
    keeper.wait_if_needed("https://somewhere-else.org/one", wait_seconds=5)
    assert time.monotonic() - started < 0.2


def test_an_unreachable_robots_file_does_not_stop_us_reading():
    """One hiccup must not silently cost us a source for good."""
    keeper = fetch._PolitenessKeeper()
    keeper._robots["https://example.org"] = (None, None)
    assert keeper.are_we_allowed("https://example.org/anything") is True


def test_robots_rules_are_obeyed():
    import urllib.robotparser

    rules = urllib.robotparser.RobotFileParser()
    rules.parse(["User-agent: *", "Disallow: /private/"])

    keeper = fetch._PolitenessKeeper()
    keeper._robots["https://example.org"] = (rules, None)

    assert keeper.are_we_allowed("https://example.org/research/a") is True
    assert keeper.are_we_allowed("https://example.org/private/a") is False


def test_being_told_to_slow_down_is_a_clear_message(monkeypatch):
    class Refused:
        status_code = 429
        text = ""

        def raise_for_status(self):
            raise AssertionError("should have stopped before this")

    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: Refused())

    with pytest.raises(fetch.TooFast) as problem:
        fetch.fetch_page("https://example.org/a")

    assert "slow down" in str(problem.value)
    assert "wait_seconds" in str(problem.value)      # says what to change


def test_we_say_who_we_are(monkeypatch):
    """Rather than pretending to be somebody's browser."""
    sent = {}

    class Fine:
        status_code = 200
        text = "<html></html>"

        def raise_for_status(self):
            pass

    def remember(url, **kwargs):
        sent.update(kwargs.get("headers", {}))
        return Fine()

    monkeypatch.setattr(fetch.requests, "get", remember)
    fetch.fetch_page("https://example.org/a")

    assert "CountryFeatureDatabase" in sent["User-Agent"]


# ---------------------------------------------------------------------------
# Reading a whole source, without touching the internet
# ---------------------------------------------------------------------------

@pytest.fixture
def a_web_source(conn):
    source_id = conn.execute(
        """
        INSERT INTO sources (slug, name, url, fetch_mode, reliability_rank,
                             wait_seconds)
             VALUES ('example', 'Example Institute',
                     'https://example.org/research/', 'page', 2, 0)
          RETURNING id
        """
    ).fetchone()[0]
    country_id = conn.execute(
        "INSERT INTO countries (code, name) VALUES ('CHN', 'China') RETURNING id"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO source_countries (source_id, country_id) VALUES (%s, %s)",
        (source_id, country_id),
    )
    return {
        "source_id": source_id,
        "name": "Example Institute",
        "url": "https://example.org/research/",
        "fetch_mode": "page",
        "wait_seconds": 0,
        "country_id": country_id,
        "applies_to_all_countries": False,
    }


def _pretend_the_web(monkeypatch, pages):
    """Answers fetches from a dictionary instead of the internet."""
    def answer(url, timeout=None):
        if url not in pages:
            raise Exception(f"404 for {url}")
        return pages[url], 200

    monkeypatch.setattr(fetch, "fetch_page", answer)

    keeper = fetch._PolitenessKeeper()
    monkeypatch.setattr(keeper, "are_we_allowed", lambda url: True)
    return keeper


def test_reading_a_source_saves_the_articles(conn, a_web_source, monkeypatch):
    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    })

    result = fetch.read_one_source(conn, a_web_source, politeness=keeper)

    assert result.articles_saved == 3
    assert result.problem is None

    rows = conn.execute(
        "SELECT origin_ref, title, original_text, kind FROM documents"
    ).fetchall()
    assert len(rows) == 3
    assert all(row[3] == "web" for row in rows)
    assert all("Type 055" in row[2] for row in rows)
    # And the country came from the source list, since this source is
    # tagged with one country.
    assert conn.execute(
        "SELECT count(*) FROM document_countries"
    ).fetchone()[0] == 3


def test_reading_the_same_source_twice_fetches_nothing_new(
    conn, a_web_source, monkeypatch
):
    pages = {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    }
    keeper = _pretend_the_web(monkeypatch, pages)
    fetch.read_one_source(conn, a_web_source, politeness=keeper)

    visited = []
    original = fetch.fetch_page

    def remember(url, timeout=None):
        visited.append(url)
        return original(url, timeout)

    monkeypatch.setattr(fetch, "fetch_page", remember)
    again = fetch.read_one_source(conn, a_web_source, politeness=keeper)

    assert again.articles_saved == 0
    assert again.already_had == 3
    # Only the index page was visited. The articles cost the site nothing.
    assert visited == ["https://example.org/research/"]


def test_a_source_needing_a_browser_says_so_rather_than_failing(
    conn, a_web_source, monkeypatch
):
    a_web_source["fetch_mode"] = "rendered"
    result = fetch.read_one_source(conn, a_web_source)

    assert result.articles_saved == 0
    assert "full browser" in result.problem
    assert "needs_javascript" in result.problem


def test_an_unreachable_site_is_recorded_against_the_source(
    conn, a_web_source, monkeypatch
):
    keeper = _pretend_the_web(monkeypatch, {})       # nothing answers
    result = fetch.read_one_source(conn, a_web_source, politeness=keeper)

    assert result.failed == 1
    assert result.problem

    row = conn.execute(
        "SELECT consecutive_failures, last_error FROM sources WHERE id = %s",
        (a_web_source["source_id"],),
    ).fetchone()
    assert row[0] == 1
    assert row[1]


def test_one_broken_article_does_not_lose_the_others(
    conn, a_web_source, monkeypatch
):
    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        # the second one is missing entirely
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    })

    result = fetch.read_one_source(conn, a_web_source, politeness=keeper)

    assert result.articles_saved == 2
    assert result.failed == 1


def test_a_wire_service_article_gets_no_country_from_the_source_list(
    conn, a_web_source, monkeypatch
):
    """It has to be decided per article, which is why labelling asks."""
    a_web_source["applies_to_all_countries"] = True

    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    })

    fetch.read_one_source(conn, a_web_source, politeness=keeper)

    assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM document_countries").fetchone()[0] == 0


def test_the_article_limit_is_respected(conn, a_web_source, monkeypatch):
    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    })

    result = fetch.read_one_source(
        conn, a_web_source, article_limit=2, politeness=keeper
    )
    assert result.articles_saved == 2


def test_a_whole_run_is_recorded(conn, a_web_source, monkeypatch):
    _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    })
    monkeypatch.setattr(
        fetch._PolitenessKeeper, "are_we_allowed", lambda self, url: True
    )

    summary = fetch.run_a_reading(conn, countries=["China"], mode="targeted")

    assert summary["articles_saved"] == 3

    run = conn.execute(
        "SELECT mode, status, documents_read, finished_at FROM reading_runs "
        " WHERE id = %s", (summary["run_id"],)
    ).fetchone()
    assert run[0] == "targeted"
    assert run[1] == "finished"
    assert run[2] == 3
    assert run[3] is not None

    # And every document knows which run brought it in.
    assert conn.execute(
        "SELECT count(*) FROM documents WHERE reading_run_id = %s",
        (summary["run_id"],),
    ).fetchone()[0] == 3


def test_a_bad_date_on_a_page_is_ignored_rather_than_guessed():
    """A wrong date files the contents at the wrong point in time."""
    assert fetch._a_date_or_nothing("2026-03-14") is not None
    assert fetch._a_date_or_nothing("last March") is None
    assert fetch._a_date_or_nothing("") is None
    assert fetch._a_date_or_nothing(None) is None


def test_a_wait_of_zero_really_means_zero(conn, a_web_source, monkeypatch):
    """Zero must not be mistaken for "not set" and quietly become three.

    Worth a test of its own because the natural way to write this in
    Python gets it wrong, and the symptom -- everything being slower
    than it should be -- is easy to blame on the network instead.
    """
    import time

    a_web_source["wait_seconds"] = 0
    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    })

    started = time.monotonic()
    result = fetch.read_one_source(conn, a_web_source, politeness=keeper)
    took = time.monotonic() - started

    assert result.articles_saved == 3
    assert took < 2, f"waited {took:.1f}s when it was told not to wait at all"


# ---------------------------------------------------------------------------
# Reading a site's own rules properly
# ---------------------------------------------------------------------------

class _Answer:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text


def test_the_robots_file_is_fetched_under_our_own_name(monkeypatch):
    """Python's built-in reader sends its own identity, which sites block
    -- and a blocked robots file counts as "stay out of everywhere". That
    silently excluded us from a site that was happy for us to read it."""
    asked = {}

    def answer(url, timeout=None, headers=None):
        asked["url"] = url
        asked["agent"] = (headers or {}).get("User-Agent")
        return _Answer(200, "User-agent: *\nDisallow:\n")

    monkeypatch.setattr(fetch.requests, "get", answer)

    keeper = fetch._PolitenessKeeper()
    assert keeper.are_we_allowed("https://example.org/research/a") is True
    assert asked["url"] == "https://example.org/robots.txt"
    assert "CountryFeatureDatabase" in asked["agent"]


def test_an_empty_disallow_means_we_may_read_everything(monkeypatch):
    """"Disallow:" with nothing after it permits everything. Getting this
    backwards is what the built-in reader effectively did."""
    monkeypatch.setattr(
        fetch.requests, "get",
        lambda *a, **k: _Answer(200, "User-agent: *\nDisallow:\n"),
    )
    keeper = fetch._PolitenessKeeper()
    assert keeper.are_we_allowed("https://example.org/anything") is True


def test_a_site_refusing_to_show_its_rules_is_left_alone(monkeypatch):
    """Not worked around. If we should have access, that is a
    conversation to have with them."""
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: _Answer(403, "no"))
    keeper = fetch._PolitenessKeeper()
    assert keeper.are_we_allowed("https://example.org/anything") is False


def test_no_robots_file_at_all_means_we_may_read(monkeypatch):
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: _Answer(404))
    keeper = fetch._PolitenessKeeper()
    assert keeper.are_we_allowed("https://example.org/anything") is True


def test_a_site_asking_for_longer_between_pages_gets_it(monkeypatch):
    """Measured on our own list: Jamestown asks for 100 seconds."""
    monkeypatch.setattr(
        fetch.requests, "get",
        lambda *a, **k: _Answer(200, "User-agent: *\nCrawl-delay: 100.00\n"),
    )
    keeper = fetch._PolitenessKeeper()
    assert keeper.how_long_to_wait("https://example.org/a", our_setting=3) == 100


def test_our_own_setting_wins_when_it_is_the_longer_one(monkeypatch):
    monkeypatch.setattr(
        fetch.requests, "get",
        lambda *a, **k: _Answer(200, "User-agent: *\nCrawl-delay: 1\n"),
    )
    keeper = fetch._PolitenessKeeper()
    assert keeper.how_long_to_wait("https://example.org/a", our_setting=10) == 10


def test_the_robots_file_is_only_fetched_once_per_site(monkeypatch):
    times = {"count": 0}

    def answer(*a, **k):
        times["count"] += 1
        return _Answer(200, "User-agent: *\nDisallow:\n")

    monkeypatch.setattr(fetch.requests, "get", answer)
    keeper = fetch._PolitenessKeeper()
    for path in ("a", "b", "c"):
        keeper.are_we_allowed(f"https://example.org/{path}")
    keeper.how_long_to_wait("https://example.org/d", 3)

    assert times["count"] == 1


def test_a_refused_source_says_so_in_words_a_person_can_act_on(
    conn, a_web_source, monkeypatch
):
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: _Answer(403, ""))
    result = fetch.read_one_source(conn, a_web_source)

    assert result.articles_saved == 0
    assert result.blocked_by_robots == 1
    assert "ask us not to read it" in result.problem
    assert "conversation to have with them" in result.problem


def test_a_by_hand_source_is_never_visited(conn, a_web_source, monkeypatch):
    """Belt and braces: it should never reach here, and if it does we
    still do not visit a site we have undertaken not to."""
    a_web_source["fetch_mode"] = "by_hand"

    visited = []
    monkeypatch.setattr(
        fetch, "fetch_page",
        lambda url, timeout=None: (visited.append(url), ("", 200))[1],
    )

    result = fetch.read_one_source(conn, a_web_source)

    assert visited == []
    assert result.articles_saved == 0
    assert "read by hand" in result.problem
    assert "sources/uploads" in result.problem


def test_a_by_hand_source_never_accumulates_failures(conn, a_web_source):
    """It is not broken. It is an arrangement, and must not look like a
    source somebody has neglected to fix."""
    a_web_source["fetch_mode"] = "by_hand"
    for _ in range(3):
        fetch.read_one_source(conn, a_web_source)

    failures = conn.execute(
        "SELECT consecutive_failures FROM sources WHERE id = %s",
        (a_web_source["source_id"],),
    ).fetchone()[0]
    assert failures == 0


def test_a_sweep_leaves_by_hand_sources_out_entirely(conn, monkeypatch):
    conn.execute(
        """
        INSERT INTO sources (slug, name, url, fetch_mode, reliability_rank)
             VALUES ('blocked', 'A Blocked Institute',
                     'https://example.org/', 'by_hand', 2)
        """
    )
    country_id = conn.execute(
        "INSERT INTO countries (code, name) VALUES ('CHN','China') RETURNING id"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO source_countries (source_id, country_id) "
        "SELECT id, %s FROM sources WHERE slug = 'blocked'", (country_id,)
    )

    visited = []
    monkeypatch.setattr(
        fetch, "fetch_page",
        lambda url, timeout=None: (visited.append(url), ("", 200))[1],
    )

    summary = fetch.run_a_reading(conn, countries=["China"])

    assert visited == []
    assert summary["sources_tried"] == 0


# ---------------------------------------------------------------------------
# Checking whether a source can be read at all, before committing to it
# ---------------------------------------------------------------------------

def test_probe_says_readable_for_a_working_source(monkeypatch):
    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
    })
    found = fetch.probe_source("https://example.org/research/", wait_seconds=0,
                               politeness=keeper)

    assert found["verdict"] == "readable"
    assert found["article_links_found"] >= 3
    assert found["sample_characters"] > fetch.MINIMUM_ARTICLE_CHARACTERS


def test_probe_keeps_looking_past_a_menu_item(monkeypatch):
    """The first link on a listing page is often still a menu item.
    Judging a whole source on it wrote off a site that reads perfectly
    well -- measured on the Institute for the Study of War, condemned on
    the strength of a page called "Map Room"."""
    index = """<html><body><main>
        <a href="/research/map-room">Map Room</a>
        <a href="/research/the-real-article">The Real Article</a>
    </main></body></html>"""

    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": index,
        "https://example.org/research/map-room": "<html><body><p>Maps.</p></body></html>",
        "https://example.org/research/the-real-article": AN_ARTICLE_PAGE,
    })
    found = fetch.probe_source("https://example.org/research/", wait_seconds=0,
                               politeness=keeper)

    assert found["verdict"] == "readable"
    assert "the-real-article" in found["sample_url"]


def test_probe_stops_as_soon_as_one_reads_properly(monkeypatch):
    """So a site asking 100 seconds between pages costs one sample."""
    fetched = []
    pages = {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
        "https://example.org/research/semiconductor-controls-review": AN_ARTICLE_PAGE,
        "https://example.org/research/third-piece": AN_ARTICLE_PAGE,
    }

    def answer(url, timeout=None):
        fetched.append(url)
        return pages[url], 200

    monkeypatch.setattr(fetch, "fetch_page", answer)
    keeper = fetch._PolitenessKeeper()
    monkeypatch.setattr(keeper, "are_we_allowed", lambda url: True)

    fetch.probe_source("https://example.org/research/", wait_seconds=0,
                               politeness=keeper)

    # The listing page plus exactly one article.
    assert len(fetched) == 2


def test_probe_reports_a_refusal_as_by_hand(monkeypatch):
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: _Answer(403, ""))
    found = fetch.probe_source("https://example.org/research/")

    assert found["verdict"] == "by hand"
    assert "read_by_hand" in found["explanation"]


def test_probe_reports_an_unreachable_site(monkeypatch):
    keeper = _pretend_the_web(monkeypatch, {})
    found = fetch.probe_source("https://example.org/research/", wait_seconds=0,
                               politeness=keeper)
    assert found["verdict"] == "unreachable"


def test_probe_reports_a_page_with_no_articles_on_it(monkeypatch):
    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/": "<html><body><p>Just a page.</p></body></html>",
    })
    found = fetch.probe_source("https://example.org/", wait_seconds=0, politeness=keeper)

    assert found["verdict"] == "no articles found"
    assert "needs_javascript" in found["explanation"]


def test_probe_rejects_something_that_is_not_a_web_address():
    found = fetch.probe_source("understandingwar.org")
    assert found["verdict"] == "bad address"
    assert "https://" in found["explanation"]


def test_probe_saves_nothing(conn, monkeypatch):
    """It only ever looks. Nothing about it may touch the record."""
    before = conn.execute("SELECT count(*) FROM documents").fetchone()[0]

    keeper = _pretend_the_web(monkeypatch, {
        "https://example.org/research/": AN_INDEX_PAGE,
        "https://example.org/research/prc-naval-modernisation-2026": AN_ARTICLE_PAGE,
    })
    fetch.probe_source("https://example.org/research/", wait_seconds=0,
                               politeness=keeper)

    assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] == before
