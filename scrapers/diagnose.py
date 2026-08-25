"""
Working out WHY a source will not load.

    python -m scrapers diagnose                     every source in the list
    python -m scrapers diagnose https://a-site/     one address

The ordinary check (`python -m scrapers probe`) answers "can we read this".
This one answers "why not", which is a different and harder question --
and the answer decides what to do about it.

WHY A PLAIN "IT FAILED" IS NOT GOOD ENOUGH

Two sources can both fail and need opposite responses:

  * A site that REFUSES us, quickly and deliberately, is saying no. The
    right response is to stop asking and bring its material in by hand.
    Going around it would be circumvention.

  * A site that is simply FAR AWAY, dropping packets, or overloaded, is a
    networking problem. The right response is more patience, or asking
    from somewhere closer.

From here those look identical: both are just "failed". Measured on our
own list, sixteen PRC government sites hung for between twenty seconds and
nearly four minutes before giving up -- which is the second case, not the
first, and calls for a completely different fix.

So this walks down the layers and reports the FIRST one that breaks:

    1. does the name resolve            -> and to which addresses
    2. does a connection open           -> and how long that takes
    3. does the secure handshake work   -> certificate, protocol
    4. what does the server say         -> status, redirects, final address
    5. is there anything readable       -> size, article links

It also tries the obvious variants of an address, because ten of the
twenty were written as "http://" and may simply have been redirecting
somewhere we gave up before reaching.
"""

import socket
import ssl
import time
import urllib.parse

import requests

from scrapers.fetch import USER_AGENT, extract_article, find_article_links

# How long to wait at each stage.
#
# The connection stage is deliberately SHORTER than the request stage. A
# connection that has not opened in fifteen seconds is not about to; but a
# server that has accepted the connection may legitimately take a long
# time to answer, and cutting that off early is what made these look
# broken in the first place.
NAME_LOOKUP_SECONDS = 8
CONNECT_SECONDS = 15
REQUEST_SECONDS = 60

# What we tell the reader to do about each outcome. Kept here rather than
# scattered through the code so the advice can be read in one place and
# argued with.
WHAT_TO_DO = {
    "readable": "Nothing. Add it and go.",
    "slow but readable":
        "Add it, but raise its wait_seconds and take fewer articles per "
        "run. It works; it is just not quick.",
    "refusing us":
        "Mark it read_by_hand, like RAND. They have said no, and that is "
        "their call to make.",
    "no articles found":
        "Either we are pointed at the wrong page -- try their "
        "publications or analysis index rather than the homepage -- or the "
        "page builds itself in a browser and needs that path.",
    "connection hangs":
        "Nothing is refusing us; the connection never completes. This is "
        "distance or packet loss, not a decision. Worth retrying at a "
        "quieter hour, and the strongest case for reading it from a "
        "machine closer to it.",
    "connection refused":
        "Something is actively closing the door at the network level. "
        "Check the address is right; if it is, treat it as by-hand.",
    "name does not resolve":
        "The site has moved, been renamed, or is gone. Find its current "
        "address.",
    "secure handshake failed":
        "Their certificate or security settings are the problem, not us. "
        "Often means an out-of-date server. Try the plain http:// address.",
    "server error":
        "Their end is broken, not ours. Worth trying again another day "
        "before giving up on it.",
}


def variants_of(url: str) -> list:
    """The obvious other ways of writing the same address.

    Ten of the twenty failures were written as "http://". Sites routinely
    redirect that to the secure address, and if the redirect is slow we
    may have abandoned it before arriving. Trying both, and with and
    without the "www.", costs little and settles the question.

    Ordered most-likely-first, and we stop at the first one that works.
    """
    parts = urllib.parse.urlparse(url)
    if not parts.netloc:
        return [url]

    host = parts.netloc
    bare = host[4:] if host.startswith("www.") else host
    path = parts.path or "/"

    seen = []
    for scheme in ("https", "http"):
        for name in (host, bare, f"www.{bare}"):
            for at in (path, "/"):
                candidate = f"{scheme}://{name}{at}"
                if parts.query and at == path:
                    candidate += f"?{parts.query}"
                if candidate not in seen:
                    seen.append(candidate)
    return seen


def _does_the_name_resolve(host: str, attempts: int = 2) -> dict:
    """Looks up a name, TRYING MORE THAN ONCE.

    The retry is not belt-and-braces. Observed on the first run of this
    against the PRC sites: the same host reported "hangs" for one address
    and "name does not resolve" for another, moments apart. A name either
    resolves or it does not, so the difference was a lookup timing out
    rather than genuinely failing -- and reporting the two inconsistently
    would send somebody looking for a renamed site that had not moved.

    One failed lookup is weather. Two is a finding.
    """
    started = time.monotonic()
    last_problem = ""

    for attempt in range(attempts):
        socket.setdefaulttimeout(NAME_LOOKUP_SECONDS)
        try:
            found = socket.getaddrinfo(host, None)
            addresses = sorted({entry[4][0] for entry in found})
            return {
                "ok": True,
                "addresses": addresses,
                "attempts": attempt + 1,
                "seconds": round(time.monotonic() - started, 1),
            }
        except Exception as problem:
            last_problem = str(problem)[:120]
        finally:
            socket.setdefaulttimeout(None)

    return {
        "ok": False,
        "problem": f"{last_problem} (tried {attempts} times)",
        "attempts": attempts,
        "seconds": round(time.monotonic() - started, 1),
    }


def _does_a_connection_open(host: str, port: int) -> dict:
    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=CONNECT_SECONDS):
            return {"ok": True, "seconds": round(time.monotonic() - started, 1)}
    except socket.timeout:
        return {"ok": False, "hung": True,
                "problem": f"no answer within {CONNECT_SECONDS} seconds",
                "seconds": round(time.monotonic() - started, 1)}
    except Exception as problem:
        return {"ok": False, "hung": False, "problem": str(problem)[:120],
                "seconds": round(time.monotonic() - started, 1)}


def _does_the_handshake_work(host: str, port: int = 443) -> dict:
    started = time.monotonic()
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=CONNECT_SECONDS) as raw:
            with context.wrap_socket(raw, server_hostname=host) as secure:
                certificate = secure.getpeercert() or {}
                issuer = ""
                for group in certificate.get("issuer", ()):
                    for key, value in group:
                        if key == "organizationName":
                            issuer = value
                return {
                    "ok": True,
                    "protocol": secure.version(),
                    "issued_by": issuer,
                    "seconds": round(time.monotonic() - started, 1),
                }
    except Exception as problem:
        return {"ok": False, "problem": str(problem)[:140],
                "seconds": round(time.monotonic() - started, 1)}


def _what_does_the_server_say(url: str) -> dict:
    started = time.monotonic()
    try:
        response = requests.get(
            url,
            timeout=REQUEST_SECONDS,
            allow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en",
            },
        )
        return {
            "ok": True,
            "status": response.status_code,
            "final_url": response.url,
            "redirected": response.url.rstrip("/") != url.rstrip("/"),
            "bytes": len(response.content),
            "html": response.text if "html" in
                    response.headers.get("content-type", "").lower() else "",
            "content_type": response.headers.get("content-type", ""),
            "seconds": round(time.monotonic() - started, 1),
        }
    except requests.exceptions.Timeout:
        return {"ok": False, "hung": True,
                "problem": f"no reply within {REQUEST_SECONDS} seconds",
                "seconds": round(time.monotonic() - started, 1)}
    except Exception as problem:
        return {"ok": False, "hung": False, "problem": str(problem)[:140],
                "seconds": round(time.monotonic() - started, 1)}


def diagnose_one_address(url: str, remember: dict = None) -> dict:
    """Walks the layers for exactly one address. No variants tried.

    `remember` caches what we have already learnt about a host so that
    trying several addresses on the same site does not pay the same
    timeout over and over. Without it, a host that hangs costs fifteen
    seconds for every path we try on it -- and since paths are irrelevant
    to whether a connection opens, that is pure waiting.
    """
    remember = remember if remember is not None else {}

    parts = urllib.parse.urlparse(url)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)

    finding = {"url": url, "layers": {}}

    if host not in remember:
        remember[host] = _does_the_name_resolve(host)
    name = remember[host]
    finding["layers"]["name"] = name
    if not name["ok"]:
        finding["verdict"] = "name does not resolve"
        return finding

    if (host, port) not in remember:
        remember[(host, port)] = _does_a_connection_open(host, port)
    connection = remember[(host, port)]
    finding["layers"]["connection"] = connection
    if not connection["ok"]:
        finding["verdict"] = (
            "connection hangs" if connection.get("hung") else "connection refused"
        )
        return finding

    if parts.scheme == "https":
        handshake = _does_the_handshake_work(host, port)
        finding["layers"]["handshake"] = handshake
        if not handshake["ok"]:
            finding["verdict"] = "secure handshake failed"
            return finding

    answer = _what_does_the_server_say(url)
    finding["layers"]["server"] = answer
    if not answer["ok"]:
        finding["verdict"] = (
            "connection hangs" if answer.get("hung") else "server error"
        )
        return finding

    if answer["status"] in (401, 403, 407, 451):
        finding["verdict"] = "refusing us"
        return finding
    if answer["status"] >= 500:
        finding["verdict"] = "server error"
        return finding
    if answer["status"] >= 400:
        finding["verdict"] = "no articles found"
        return finding

    if not answer["html"]:
        finding["verdict"] = "no articles found"
        finding["note"] = (
            f"the server sent {answer['content_type'] or 'something'} rather "
            "than a web page -- this may be a data feed rather than a site"
        )
        return finding

    links = find_article_links(answer["html"], answer["final_url"], limit=60)
    article = extract_article(answer["html"], answer["final_url"])
    finding["layers"]["content"] = {
        "article_links": len(links),
        "characters_on_this_page": article["characters"],
    }

    if not links:
        finding["verdict"] = "no articles found"
        return finding

    # It works. The only question left is whether it works quickly enough
    # to be practical.
    total = (
        connection["seconds"] + answer["seconds"]
        + finding["layers"].get("handshake", {}).get("seconds", 0)
    )
    finding["verdict"] = "slow but readable" if total > 10 else "readable"
    finding["seconds_total"] = round(total, 1)
    return finding


def diagnose(url: str, try_variants: bool = True) -> dict:
    """Diagnoses an address, trying the obvious other spellings of it.

    Stops at the first spelling that reads properly. When none do, reports
    the most informative failure rather than the last one -- "they are
    refusing us" tells you more than "the name did not resolve" for a
    misspelled variant we invented ourselves.
    """
    addresses = variants_of(url) if try_variants else [url]

    remember = {}
    attempts = []
    for candidate in addresses:
        finding = diagnose_one_address(candidate, remember)
        attempts.append(finding)
        if finding["verdict"] in ("readable", "slow but readable"):
            finding["as_given"] = url
            finding["worked_as"] = candidate
            finding["attempts"] = len(attempts)
            finding["advice"] = WHAT_TO_DO[finding["verdict"]]
            if candidate.rstrip("/") != url.rstrip("/"):
                finding["note"] = (
                    f"the address as written did not work, but {candidate} "
                    "does -- worth correcting in the source list"
                )
            return finding

    # Nothing worked. Report the failure that says the most.
    most_telling = [
        "refusing us", "no articles found", "secure handshake failed",
        "server error", "connection refused", "connection hangs",
        "name does not resolve",
    ]
    best = min(
        attempts,
        key=lambda f: most_telling.index(f["verdict"])
        if f["verdict"] in most_telling else 99,
    )
    best["as_given"] = url
    best["attempts"] = len(attempts)
    best["advice"] = WHAT_TO_DO.get(best["verdict"], "")
    return best
