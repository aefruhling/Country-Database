"""
Checks the "why will this not load" diagnostic.

None of these go out to the internet. Each layer is stood in for, so the
tests are fast and give the same answer whether or not any real site is
having a bad day.

The thing being protected here is the DISTINCTION between failures. A site
refusing us and a site being slow both look like "failed" from outside,
and they call for opposite responses -- one we respect and stop asking,
the other we retry with more patience. A diagnostic that muddled them
would be worse than none, because it would invite the wrong fix.
"""

from scrapers import diagnose


# ---------------------------------------------------------------------------
# Trying the other spellings of an address
# ---------------------------------------------------------------------------

def test_both_secure_and_plain_addresses_are_tried():
    """Ten of the twenty failures were written as http://."""
    tried = diagnose.variants_of("http://www.example.gov.cn/some/page")
    assert any(v.startswith("https://") for v in tried)
    assert any(v.startswith("http://") for v in tried)


def test_the_www_is_tried_both_ways():
    with_www = diagnose.variants_of("https://www.example.org/page")
    assert any("://example.org" in v for v in with_www)

    without = diagnose.variants_of("https://example.org/page")
    assert any("://www.example.org" in v for v in without)


def test_the_bare_site_is_tried_as_well_as_the_page():
    tried = diagnose.variants_of("https://example.org/deep/page")
    assert any(v.endswith("/") for v in tried)


def test_the_address_as_written_is_tried_first():
    """It is the most likely to be right, and the one we were given."""
    tried = diagnose.variants_of("https://www.example.org/page")
    assert tried[0] == "https://www.example.org/page"


def test_no_duplicates_among_the_variants():
    tried = diagnose.variants_of("https://example.org/")
    assert len(tried) == len(set(tried))


# ---------------------------------------------------------------------------
# Standing in for each layer
# ---------------------------------------------------------------------------

def _pretend(monkeypatch, name=True, connects=True, hangs=False,
             handshake=True, status=200, html=None, timeout=False):
    monkeypatch.setattr(diagnose, "_does_the_name_resolve", lambda host: (
        {"ok": True, "addresses": ["1.2.3.4"], "seconds": 0.1} if name
        else {"ok": False, "problem": "cannot resolve", "seconds": 0.1}
    ))
    monkeypatch.setattr(diagnose, "_does_a_connection_open", lambda h, p: (
        {"ok": True, "seconds": 0.2} if connects
        else {"ok": False, "hung": hangs, "problem": "no answer", "seconds": 15.0}
    ))
    monkeypatch.setattr(diagnose, "_does_the_handshake_work", lambda h, p=443: (
        {"ok": True, "protocol": "TLSv1.3", "issued_by": "Someone",
         "seconds": 0.1} if handshake
        else {"ok": False, "problem": "certificate expired", "seconds": 0.1}
    ))
    page = html if html is not None else (
        '<html><body><main>'
        '<a href="/research/one-piece-of-writing">A piece</a>'
        '<a href="/research/another-piece-entirely">Another</a>'
        '</main></body></html>'
    )
    monkeypatch.setattr(diagnose, "_what_does_the_server_say", lambda url: (
        {"ok": False, "hung": True, "problem": "no reply", "seconds": 60.0}
        if timeout else
        {"ok": True, "status": status, "final_url": url, "redirected": False,
         "bytes": len(page), "html": page, "content_type": "text/html",
         "seconds": 0.3}
    ))


def test_a_working_site_reads_as_readable(monkeypatch):
    _pretend(monkeypatch)
    found = diagnose.diagnose("https://example.org/research/")
    assert found["verdict"] == "readable"
    assert found["layers"]["content"]["article_links"] >= 2


def test_a_name_that_does_not_resolve_says_so(monkeypatch):
    _pretend(monkeypatch, name=False)
    found = diagnose.diagnose("https://gone.example.org/")
    assert found["verdict"] == "name does not resolve"
    assert "moved" in found["advice"] or "gone" in found["advice"]


def test_a_hanging_connection_is_not_called_a_refusal(monkeypatch):
    """The whole point of this tool. A hang is distance, not a decision."""
    _pretend(monkeypatch, connects=False, hangs=True)
    found = diagnose.diagnose("https://slow.example.gov.cn/")

    assert found["verdict"] == "connection hangs"
    assert "refus" not in found["verdict"]
    # The advice must say plainly that nobody is saying no to us.
    assert "refusing" in found["advice"] or "not a decision" in found["advice"]
    assert "closer" in found["advice"]


def test_a_refused_connection_is_distinguished_from_a_hang(monkeypatch):
    _pretend(monkeypatch, connects=False, hangs=False)
    found = diagnose.diagnose("https://closed.example.org/")
    assert found["verdict"] == "connection refused"


def test_a_server_saying_403_is_a_refusal(monkeypatch):
    """RAND is this case, and it must be recognisably different from slow."""
    _pretend(monkeypatch, status=403)
    found = diagnose.diagnose("https://example.org/")

    assert found["verdict"] == "refusing us"
    assert "read_by_hand" in found["advice"]
    assert "their call" in found["advice"]


def test_a_broken_certificate_is_reported_as_theirs_not_ours(monkeypatch):
    """Asked about one address only, so the fallback does not mask it."""
    _pretend(monkeypatch, handshake=False)
    found = diagnose.diagnose_one_address("https://oldserver.example.org/")
    assert found["verdict"] == "secure handshake failed"
    assert "http://" in diagnose.WHAT_TO_DO["secure handshake failed"]


def test_a_broken_certificate_falls_back_to_the_plain_address(monkeypatch):
    """And when it does, that IS the answer -- the site is readable.

    A site whose secure certificate is broken but whose plain address
    works is not a site we cannot read. Reporting it as a failure would
    send somebody to fix a problem that has already solved itself, which
    is why the fallback runs before any verdict is given.
    """
    _pretend(monkeypatch, handshake=False)
    found = diagnose.diagnose("https://oldserver.example.org/")

    assert found["verdict"] in ("readable", "slow but readable")
    assert found["worked_as"].startswith("http://")


def test_a_server_error_is_not_confused_with_a_refusal(monkeypatch):
    _pretend(monkeypatch, status=503)
    found = diagnose.diagnose("https://example.org/")
    assert found["verdict"] == "server error"
    assert "their end" in found["advice"].lower()


def test_a_page_with_no_articles_suggests_the_two_real_causes(monkeypatch):
    _pretend(monkeypatch, html="<html><body><p>Nothing here.</p></body></html>")
    found = diagnose.diagnose("https://example.org/")

    assert found["verdict"] == "no articles found"
    # Both explanations, because we genuinely cannot tell which it is.
    assert "wrong page" in found["advice"]
    assert "browser" in found["advice"]


def test_a_data_feed_is_recognised_as_not_a_website(monkeypatch):
    """UN Comtrade is this: an address with no page behind it."""
    _pretend(monkeypatch)
    monkeypatch.setattr(diagnose, "_what_does_the_server_say", lambda url: {
        "ok": True, "status": 200, "final_url": url, "redirected": False,
        "bytes": 40, "html": "", "content_type": "application/json",
        "seconds": 0.2,
    })
    found = diagnose.diagnose("https://api.example.org/")

    assert found["verdict"] == "no articles found"
    assert "data feed" in found.get("note", "")


def test_a_slow_but_working_site_is_marked_slow_not_broken(monkeypatch):
    """Because those need opposite responses."""
    _pretend(monkeypatch)
    monkeypatch.setattr(diagnose, "_does_a_connection_open",
                        lambda h, p: {"ok": True, "seconds": 9.0})
    monkeypatch.setattr(diagnose, "_what_does_the_server_say", lambda url: {
        "ok": True, "status": 200, "final_url": url, "redirected": False,
        "bytes": 500, "content_type": "text/html",
        "html": '<html><body><main><a href="/research/a-real-piece">A</a>'
                '<a href="/research/another-real-piece">B</a></main></body></html>',
        "seconds": 12.0,
    })
    found = diagnose.diagnose("https://slow.example.org/research/")

    assert found["verdict"] == "slow but readable"
    assert "raise its wait_seconds" in found["advice"]


# ---------------------------------------------------------------------------
# Not paying the same timeout over and over
# ---------------------------------------------------------------------------

def test_a_host_that_hangs_is_only_tried_once(monkeypatch):
    """Trying more paths on a host that will not connect is pure waiting.

    Without this, a hanging site costs fifteen seconds for every spelling
    we try -- and the path has nothing to do with whether a connection
    opens.
    """
    attempts = {"count": 0}

    monkeypatch.setattr(diagnose, "_does_the_name_resolve", lambda host: {
        "ok": True, "addresses": ["1.2.3.4"], "seconds": 0.1})

    def count_and_hang(host, port):
        attempts["count"] += 1
        return {"ok": False, "hung": True, "problem": "no answer",
                "seconds": 15.0}

    monkeypatch.setattr(diagnose, "_does_a_connection_open", count_and_hang)

    diagnose.diagnose("http://www.slow.example.gov.cn/some/deep/page")

    # Several spellings were tried, but each host-and-port only once.
    tried = diagnose.variants_of("http://www.slow.example.gov.cn/some/deep/page")
    distinct_hosts_and_ports = len({
        (diagnose.urllib.parse.urlparse(v).hostname,
         diagnose.urllib.parse.urlparse(v).port
         or (443 if v.startswith("https") else 80))
        for v in tried
    })
    assert attempts["count"] == distinct_hosts_and_ports
    assert attempts["count"] < len(tried)


def test_a_working_variant_stops_the_search_and_says_to_fix_the_address(
    monkeypatch
):
    """Finding that only https:// works is worth telling somebody."""
    monkeypatch.setattr(diagnose, "_does_the_name_resolve", lambda host: {
        "ok": True, "addresses": ["1.2.3.4"], "seconds": 0.1})
    monkeypatch.setattr(diagnose, "_does_a_connection_open",
                        lambda h, p: {"ok": True, "seconds": 0.1})
    monkeypatch.setattr(diagnose, "_does_the_handshake_work",
                        lambda h, p=443: {"ok": True, "protocol": "TLSv1.3",
                                          "issued_by": "X", "seconds": 0.1})

    page = ('<html><body><main><a href="/research/a-real-piece">A</a>'
            '<a href="/research/another-real-piece">B</a></main></body></html>')

    def only_secure_works(url):
        if url.startswith("https://"):
            return {"ok": True, "status": 200, "final_url": url,
                    "redirected": False, "bytes": 400, "html": page,
                    "content_type": "text/html", "seconds": 0.2}
        return {"ok": False, "hung": False, "problem": "reset", "seconds": 0.1}

    monkeypatch.setattr(diagnose, "_what_does_the_server_say", only_secure_works)

    found = diagnose.diagnose("http://example.org/research/")

    assert found["verdict"] in ("readable", "slow but readable")
    assert found["worked_as"].startswith("https://")
    assert "worth correcting in the source list" in found["note"]


def test_a_name_lookup_is_tried_more_than_once(monkeypatch):
    """One failed lookup is weather. Two is a finding.

    On the first real run, the same host reported "hangs" for one address
    and "does not resolve" for another moments later -- which would have
    sent somebody hunting for a renamed site that had not moved.
    """
    import socket as real_socket

    tries = {"count": 0}

    def flaky(host, *args, **kwargs):
        tries["count"] += 1
        if tries["count"] == 1:
            raise real_socket.gaierror("temporary failure")
        return [(2, 1, 6, "", ("1.2.3.4", 0))]

    monkeypatch.setattr(diagnose.socket, "getaddrinfo", flaky)

    found = diagnose._does_the_name_resolve("wobbly.example.org")

    assert found["ok"] is True
    assert found["attempts"] == 2
    assert found["addresses"] == ["1.2.3.4"]


def test_a_name_that_never_resolves_says_how_many_times_we_asked(monkeypatch):
    import socket as real_socket

    def always_fails(host, *args, **kwargs):
        raise real_socket.gaierror("no such host")

    monkeypatch.setattr(diagnose.socket, "getaddrinfo", always_fails)

    found = diagnose._does_the_name_resolve("gone.example.org")

    assert found["ok"] is False
    assert "tried 2 times" in found["problem"]
