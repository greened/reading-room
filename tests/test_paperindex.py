from __future__ import annotations

import contextlib
import email.message
import io
import json
import os
import socket
import ssl
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(os.path.dirname(HERE), "bin")
sys.path.insert(0, BIN)

import paperindex as pi

API = os.path.join(HERE, "fixtures", "api")
_patches = []


def _no_network(*args, **kwargs):
    raise AssertionError("tests must not touch the network")


def setUpModule():
    for target in ("socket.socket.connect", "socket.create_connection",
                   "socket.getaddrinfo", "urllib.request.urlopen"):
        p = mock.patch(target, _no_network)
        p.start()
        _patches.append(p)
    p = mock.patch.dict(os.environ)
    p.start()
    _patches.append(p)
    os.environ.pop("PAPER_INDEX_MAILTO", None)


def tearDownModule():
    while _patches:
        _patches.pop().stop()


def fixture(name):
    with open(os.path.join(API, name), "rb") as f:
        return f.read()


class Resp(io.BytesIO):
    pass


class Short(Resp):
    """A Content-Length body that ends early: EOF with bytes still owed."""
    length = 10


class FakeOpener:
    """Answers each URL from routes: a body, an int status, an exception or a list of those."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def open(self, req, timeout=None):
        url = req.full_url
        self.calls.append((url, timeout, req.get_header("User-agent")))
        for prefix, answer in self.routes.items():
            if url.startswith(prefix):
                break
        else:
            answer = 404
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            code, headers = answer
            raise urllib.error.HTTPError(url, code, "x", headers, io.BytesIO(b""))
        if isinstance(answer, int):
            raise urllib.error.HTTPError(url, answer, "x", email.message.Message(), io.BytesIO(b""))
        return Resp(answer)

    def urls(self):
        return [c[0] for c in self.calls]


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def fetcher(routes):
    clock = Clock()
    return pi.Fetcher(opener=FakeOpener(routes), clock=clock, sleep=clock.sleep), clock


CROSSREF = "https://api.crossref.org/works/"
ARXIV = "https://export.arxiv.org/api/query"
S2_ID = "https://api.semanticscholar.org/graph/v1/paper/DOI:"
S2_ARXIV = "https://api.semanticscholar.org/graph/v1/paper/ARXIV:"
S2_MATCH = "https://api.semanticscholar.org/graph/v1/paper/search/match"


def rec(doi="10.1145/1538788.1538814", arxiv="2004.03082",
        title="Formal Verification of a Realistic Compiler (CompCert)"):
    key = "doi:" + doi if doi else "arxiv:" + arxiv if arxiv else "title:" + pi.norm_title(title)
    return {"key": key, "doi": doi, "arxiv": arxiv, "title": title}


class Ids(unittest.TestCase):
    def test_doi(self):
        cases = {
            "https://doi.org/10.1145/1538788.1538814": "10.1145/1538788.1538814",
            "https://dx.doi.org/10.1007/BFb0054170": "10.1007/bfb0054170",
            "https://dl.acm.org/doi/pdf/10.1145/321832.321835": "10.1145/321832.321835",
            "https://dl.acm.org/doi/10.1145/93542.93578": "10.1145/93542.93578",
            "https://doi.org/10.1016/0893-6080%2889%2990020-8": "10.1016/0893-6080(89)90020-8",
            "https://doi.org/10.1145/1.2.?x=1#frag": "10.1145/1.2",
            "https://example.org/10.1145/1538788.1538814": None,
            "https://dl.acm.org/citation.cfm?id=1": None,
            "https://doi.org/10.1145/1538788.1538814/": "10.1145/1538788.1538814",
        }
        for url, want in cases.items():
            with self.subTest(url=url):
                self.assertEqual(pi.doi_from_url(url), want)

    def test_arxiv(self):
        cases = {
            "https://arxiv.org/abs/2004.03082": "2004.03082",
            "https://arxiv.org/pdf/2004.03082v3": "2004.03082",
            "https://arxiv.org/pdf/1711.04422.pdf": "1711.04422",
            "https://arxiv.org/pdf/cs/0703073": "cs/0703073",
            "https://arxiv.org/abs/math.GT/0309136v1": "math.GT/0309136",
            "https://arxiv.org/list/cs.PL/recent": None,
            "https://example.org/abs/2004.03082": None,
        }
        for url, want in cases.items():
            with self.subTest(url=url):
                self.assertEqual(pi.arxiv_from_url(url), want)

    def test_norm_title_drops_annotation(self):
        self.assertEqual(pi.norm_title("Formal Verification of a *Realistic* Compiler (CompCert)"),
                         "formal verification of a realistic compiler")
        self.assertEqual(pi.norm_title("Gödel's Theorem"), "godel s theorem")


GUIDE_A = """# A

### Basics
*why*

1. **Shared Paper** — Ann · PLDI 2001 · 10pp · [DOI](https://doi.org/10.1000/AAA) · [PDF](https://x.org/a.pdf). Why A.
   - **A companion** — [web](https://x.org/c). Not a paper.
2. **Title Only Paper** — Bob · Workshop 1999 · 5pp. No links.
3. **Same Title, Other Paper** — Cy · ISCA 1995 · [DOI](https://doi.org/10.1000/CCC). One DOI.
4. **Chained** — Di · 2019 · [arXiv](https://arxiv.org/abs/1901.00001v2). Via arXiv.

## Reference shelf — books
- **FREE** **A Book** — Ed · 2010 · [PDF](https://x.org/book.pdf). Not a paper.
"""

GUIDE_B = """# B

### Elsewhere
1. **Shared paper** — Ann et al. · 2001 · [DOI](https://dx.doi.org/10.1000/aaa). Why B.
2. **Title only paper** — Bob · 1999. Same paper by title.
3. **Same title, other paper** — Cy · ISCA 1995 · [DOI](https://doi.org/10.2000/DDD). A conflicting DOI.
4. **Chained (Nickname)** — Di · ICML 2019 · [DOI](https://doi.org/10.3000/EEE) · [PDF](https://arxiv.org/pdf/1901.00001). DOI and arXiv.
"""

LANDMARK = """# L

### Survey
1. **Shared Paper (Landmark Name)** — A. Landmark · Conf 2001 · [DOI](https://doi.org/10.1000/aaa). Survey why. → topic-a/
"""


def make_root(tmp):
    for path, text in (("area/topic-a", GUIDE_A), ("area/topic-b", GUIDE_B),
                       ("area/landmark-papers", LANDMARK)):
        d = os.path.join(tmp, path)
        os.makedirs(d)
        with open(os.path.join(d, "README.md"), "w", encoding="utf-8") as f:
            f.write(text)
        open(os.path.join(d, "reading-guide.html"), "w").close()
    os.makedirs(os.path.join(tmp, "area", "not-a-topic"))
    with open(os.path.join(tmp, "area", "not-a-topic", "README.md"), "w") as f:
        f.write("# no guide\n1. **Ignored** — X · 2000.\n")
    return tmp


class Dedupe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)
        self.recs = pi.dedupe(pi.entries(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def test_keys(self):
        self.assertEqual(sorted(self.recs), [
            "doi:10.1000/aaa", "doi:10.1000/ccc", "doi:10.2000/ddd", "doi:10.3000/eee",
            "title:title only paper"])

    def test_shared_doi_merges_and_canonical_is_first_non_landmark(self):
        r = self.recs["doi:10.1000/aaa"]
        self.assertEqual(r["title"], "Shared Paper")
        self.assertEqual(r["authors"], "Ann")
        self.assertEqual(r["year"], 2001)
        self.assertEqual(r["best_link"], "https://x.org/a.pdf")
        self.assertEqual([g["path"] for g in r["guides"]],
                         ["area/landmark-papers", "area/topic-a", "area/topic-b"])
        self.assertEqual(r["guides"][0]["why"], "Survey why.")
        self.assertEqual((r["abstract_source"], r["fetched"]), (None, None))

    def test_arxiv_links_a_doi_entry(self):
        r = self.recs["doi:10.3000/eee"]
        self.assertEqual(r["arxiv"], "1901.00001")
        self.assertEqual(len(r["guides"]), 2)

    def test_title_merges_only_without_conflicting_ids(self):
        self.assertEqual(len(self.recs["title:title only paper"]["guides"]), 2)
        self.assertEqual(len(self.recs["doi:10.1000/ccc"]["guides"]), 1)
        self.assertEqual(len(self.recs["doi:10.2000/ddd"]["guides"]), 1)

    def test_arrow_is_stripped_only_in_landmark_guides(self):
        p = {"anchors": [], "venue": [], "title": "T", "authors": "A", "section": "S",
             "why": "Why. → topic-a/"}
        self.assertEqual(pi.entry("area/landmark-papers", p)["why"], "Why.")
        self.assertEqual(pi.entry("area/topic-a", p)["why"], "Why. → topic-a/")

    def test_books_companions_and_guideless_dirs_are_skipped(self):
        titles = {r["title"] for r in self.recs.values()}
        self.assertFalse(titles & {"A Book", "A companion", "Ignored"})


class Sanitize(unittest.TestCase):
    def test_jats(self):
        body = json.loads(fixture("crossref-jats.json"))["message"]["abstract"]
        got = pi.sanitize(body)
        self.assertTrue(got.startswith("This paper reports"), got)
        self.assertIn("Clight & a large", got)
        self.assertNotIn("<", got)

    def test_hostile(self):
        got = pi.sanitize(json.loads(fixture("hostile-script.json"))["message"]["abstract"])
        self.assertEqual(got, "Real text here.")
        self.assertIsNone(pi.sanitize('<!DOCTYPE x [<!ENTITY a "b">]><p>&a;</p>'))
        self.assertIsNone(pi.sanitize("<!ENTITY a 'b'>"))
        self.assertIsNone(pi.sanitize(None))
        self.assertIsNone(pi.sanitize(["list"]))
        self.assertIsNone(pi.sanitize("<p> </p>"))

    def test_abstract_heading(self):
        self.assertEqual(pi.sanitize("Abstract interpretation is a theory."),
                         "Abstract interpretation is a theory.")
        self.assertEqual(pi.sanitize("<jats:title>Abstract</jats:title><jats:p>Text</jats:p>"), "Text")
        self.assertEqual(pi.sanitize("<title>Abstract</title><p>Text</p>"), "Text")
        self.assertEqual(pi.sanitize("Abstract: Text"), "Text")
        self.assertEqual(pi.sanitize("ABSTRACT. Text"), "Text")
        self.assertEqual(pi.sanitize("<jats:p>Abstract</jats:p><jats:p>Text</jats:p>"), "Text")
        self.assertEqual(pi.sanitize("<p>Abstract interpretation is</p><p>sound.</p>"),
                         "Abstract interpretation is sound.")

    def test_input_is_cut_before_parsing(self):
        got = pi.sanitize("<p>" + "w" * (pi.MAX_ABSTRACT * 16) + "<!DOCTYPE x>")
        self.assertEqual(len(got), pi.MAX_ABSTRACT)

    def test_cap_and_whitespace(self):
        self.assertEqual(pi.sanitize("Abstract:  a\n\n b\tc"), "a b c")
        self.assertEqual(len(pi.sanitize("w" * 5000)), pi.MAX_ABSTRACT)

    def test_json_body_rejects_garbage(self):
        self.assertIsNone(pi.json_body(b"\xff\xfe not json"))
        self.assertIsNone(pi.json_body(b"[" * 100000 + b"]" * 100000))


class Transport(unittest.TestCase):
    def test_allowlist(self):
        self.assertEqual(pi.check_url("https://api.crossref.org/works/x"), "api.crossref.org")
        for bad in ("http://api.crossref.org/works/x", "https://evil.example/x",
                    "https://api.crossref.org:8443/x", "https://169.254.169.254/latest",
                    "file:///etc/passwd"):
            with self.subTest(url=bad), self.assertRaises(pi.Refused):
                pi.check_url(bad)

    def test_redirect_handler_checks_every_hop(self):
        h = pi.AllowlistRedirect()
        req = urllib.request.Request("https://api.crossref.org/works/a")
        ok = h.redirect_request(req, None, 302, "Found", {}, "https://api.crossref.org/works/b")
        self.assertEqual(ok.full_url, "https://api.crossref.org/works/b")
        for bad in ("https://evil.example/", "http://api.crossref.org/works/b",
                    "https://169.254.169.254/latest/meta-data/"):
            with self.subTest(url=bad), self.assertRaises(pi.Refused):
                h.redirect_request(req, None, 302, "Found", {}, bad)

    def test_refused_redirect_closes_the_response(self):
        fp = io.BytesIO(b"moved")
        req = urllib.request.Request("https://api.crossref.org/works/a")
        with self.assertRaises(pi.Refused):
            pi.AllowlistRedirect().redirect_request(req, fp, 302, "Found", {}, "https://evil.example/")
        self.assertTrue(fp.closed)

    def test_refused_redirect_is_no_answer(self):
        f, _ = fetcher({CROSSREF: pi.Refused("https://evil.example/")})
        self.assertIsNone(f.get(CROSSREF + "x"))

    def test_opener_verifies_tls_and_redirects(self):
        opener = pi.make_opener()
        https = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        ctx = https[0]._context
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertTrue(any(isinstance(h, pi.AllowlistRedirect) for h in opener.handlers))

    def test_user_agent(self):
        f, _ = fetcher({CROSSREF: b"{}"})
        f.get(CROSSREF + "x")
        self.assertEqual(f.opener.calls[0][1:], (20, pi.UA))
        with mock.patch.dict(os.environ, {"PAPER_INDEX_MAILTO": "me@example.org"}):
            self.assertEqual(pi.user_agent(), pi.UA + "; mailto:me@example.org")
        for bad in ("me@example.org\r\nX: y", "\x01", "me@ex\u00e4mple.org", "nobody", "a@b@c"):
            with self.subTest(mailto=bad), mock.patch.dict(os.environ, {"PAPER_INDEX_MAILTO": bad}):
                with self.assertRaises(SystemExit) as cm:
                    pi.user_agent()
                self.assertNotIn(bad.strip(), str(cm.exception))

    def test_body_cap(self):
        reads = []

        class Recording(Resp):
            def read1(self, amt=-1):
                reads.append(amt)
                return super().read1(amt)

        for size, want in ((pi.MAX_BODY * 3, None), (pi.MAX_BODY + 1, None), (pi.MAX_BODY, pi.MAX_BODY)):
            with self.subTest(size=size):
                reads.clear()
                f, _ = fetcher({})
                f.opener.open = lambda req, timeout=None: Recording(b"x" * size)
                got = f.get(CROSSREF + "x")
                self.assertEqual(None if got is None else len(got), want)
                self.assertTrue(reads)
                for amt in reads:
                    self.assertIsNotNone(amt)
                    self.assertLessEqual(amt, pi.MAX_BODY + 1)
                self.assertLessEqual(sum(reads), pi.MAX_BODY + 1 + pi.CHUNK)

    def test_total_deadline(self):
        f, clock = fetcher({})

        class Trickle:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, amt=None):
                raise AssertionError("read() blocks until amt bytes arrive")

            def read1(self, amt=-1):
                clock.t += pi.DEADLINE / 3
                return b"x"

        opens = []
        f.opener.open = lambda req, timeout=None: opens.append(req) or Trickle()
        with self.assertRaises(pi.TransportError):
            f.get(CROSSREF + "x")
        self.assertEqual(len(opens), 2)
        self.assertEqual(clock.slept, [1])

    def test_truncated_body_is_unknown(self):
        f, _ = fetcher({})
        opens = []
        f.opener.open = lambda req, timeout=None: opens.append(req) or Short(b"{}")
        with self.assertRaises(pi.TransportError):
            f.get(CROSSREF + "x")
        self.assertEqual(len(opens), pi.RETRIES + 1)

    def test_404_is_definitive(self):
        f, clock = fetcher({CROSSREF: 404})
        self.assertIsNone(f.get(CROSSREF + "x"))
        self.assertEqual(len(f.opener.calls), 1)
        self.assertEqual(clock.slept, [])

    def test_429_honours_capped_retry_after(self):
        msg = email.message.Message()
        msg["Retry-After"] = "120"
        f, clock = fetcher({S2_ID: [(429, msg), b'{"abstract": "x"}']})
        self.assertEqual(f.get(S2_ID + "x"), b'{"abstract": "x"}')
        self.assertIn(pi.MAX_RETRY_AFTER, clock.slept)

    def test_bad_retry_after_falls_back_to_backoff(self):
        for value in ("\xb2", "Wed, 21 Oct 2026 07:28:00 GMT", "99999", "-1"):
            with self.subTest(value=value):
                msg = email.message.Message()
                msg["Retry-After"] = value
                f, clock = fetcher({S2_ID: [(503, msg), b"ok"]})
                self.assertEqual(f.get(S2_ID + "x"), b"ok")
                self.assertEqual(clock.slept[0], 1)

    def test_transport_error_after_retries(self):
        f, clock = fetcher({CROSSREF: urllib.error.URLError("down")})
        with self.assertRaises(pi.TransportError):
            f.get(CROSSREF + "x")
        self.assertEqual(len(f.opener.calls), pi.RETRIES + 1)
        f, _ = fetcher({CROSSREF: [503, socket.timeout(), b"ok"]})
        self.assertEqual(f.get(CROSSREF + "x"), b"ok")
        # A socket timeout is TimeoutError on 3.10+, and keeps the full budget.
        f, _ = fetcher({CROSSREF: TimeoutError("socket")})
        with self.assertRaises(pi.TransportError):
            f.get(CROSSREF + "x")
        self.assertEqual(len(f.opener.calls), pi.RETRIES + 1)

    def test_per_host_spacing(self):
        f, clock = fetcher({ARXIV: b"", CROSSREF: b""})
        f.get(ARXIV + "?a")
        f.get(CROSSREF + "a")
        self.assertEqual(clock.slept, [])
        clock.t += 1.0
        f.get(ARXIV + "?b")
        self.assertEqual(clock.slept, [2.0])
        clock.t += 5.0
        f.get(ARXIV + "?c")
        f.get(CROSSREF + "b")
        self.assertEqual(clock.slept, [2.0])


class Sources(unittest.TestCase):
    def test_crossref_first(self):
        f, _ = fetcher({CROSSREF: fixture("crossref-jats.json")})
        src, text = pi.fetch_abstract(f, rec())
        self.assertEqual(src, "crossref")
        self.assertEqual(f.opener.urls(), [CROSSREF + "10.1145/1538788.1538814"])

    def test_falls_through_in_order(self):
        f, _ = fetcher({CROSSREF: fixture("crossref-noabstract.json"),
                        ARXIV: fixture("arxiv-atom.xml")})
        src, text = pi.fetch_abstract(f, rec())
        self.assertEqual(src, "arxiv")
        self.assertEqual(text, "An e-graph efficiently represents a congruence relation over many "
                               "expressions, so that a <rewrite> never loses a term.")
        self.assertEqual([u.split("?")[0] for u in f.opener.urls()], [CROSSREF + "10.1145/1538788.1538814", ARXIV])

    def test_nothing_anywhere_is_negative(self):
        f, _ = fetcher({CROSSREF: fixture("crossref-noabstract.json"), ARXIV: fixture("arxiv-error.xml"),
                        S2_ID: fixture("s2-null.json"), S2_ARXIV: 404,
                        S2_MATCH: fixture("s2-match-mismatch.json")})
        self.assertEqual(pi.fetch_abstract(f, rec()), (None, None))
        urls = f.opener.urls()
        self.assertEqual(len(urls), 5)
        self.assertTrue(urls[2].startswith(S2_ID) and urls[3].startswith(S2_ARXIV) and urls[4].startswith(S2_MATCH))
        self.assertIn("query=Formal+Verification+of+a+Realistic+Compiler&", urls[4])

    def test_s2_by_id(self):
        f, _ = fetcher({S2_ID: fixture("s2-hit.json")})
        self.assertEqual(pi.fetch_abstract(f, rec(arxiv=None)), ("s2", "S2 abstract for CompCert."))

    def test_s2_title_needs_exact_normalised_match(self):
        f, _ = fetcher({S2_MATCH: fixture("s2-match-hit.json")})
        self.assertEqual(pi.fetch_abstract(f, rec(doi=None, arxiv=None)), ("s2-title", "Matched by title."))
        self.assertEqual(len(f.opener.calls), 1)

    def test_hostile_atom_is_rejected(self):
        f, _ = fetcher({ARXIV: fixture("hostile-doctype.xml")})
        self.assertEqual(pi.fetch_abstract(f, rec(doi=None, title="Unmatched")), (None, None))

    def test_arxiv_without_closing_tags_is_negative(self):
        for body in (b"<feed><entry><summary>x</summary>", b"<entry>" + b"<summary" * 1000 + b"</entry>"):
            with self.subTest(body=body[:40]):
                f, _ = fetcher({ARXIV: body})
                self.assertIsNone(pi.from_arxiv(f, rec(doi=None)))

    def test_unreachable_source_makes_the_answer_unknown(self):
        f, _ = fetcher({CROSSREF: urllib.error.URLError("down")})
        with self.assertRaises(pi.TransportError):
            pi.fetch_abstract(f, rec(arxiv=None))


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)
        self.index = os.path.join(self.root, "index")

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, answers, **kw):
        """Run build with fetch_abstract answering from answers (key -> result or exception)."""
        asked = []

        def fake(f, r):
            asked.append(r["key"])
            got = answers.get(r["key"], (None, None))
            if isinstance(got, BaseException):
                raise got
            return got

        with mock.patch.object(pi, "fetch_abstract", fake):
            recs = pi.build(self.root, fetcher=object(), log=lambda m: None, **kw)
        return recs, asked

    def papers(self):
        return {r["key"]: r for r in pi.read_jsonl(os.path.join(self.index, pi.PAPERS))}

    def test_offline_fetches_nothing(self):
        recs, asked = self.build({}, offline=True)
        self.assertEqual(asked, [])
        self.assertEqual(len(self.papers()), 5)

    def test_cache_lifecycle(self):
        hit = ("crossref", "An abstract.")
        _, asked = self.build({"doi:10.1000/aaa": hit, "doi:10.1000/ccc": pi.TransportError("x")})
        self.assertEqual(len(asked), 5)
        p = self.papers()
        self.assertEqual(p["doi:10.1000/aaa"]["abstract_source"], "crossref")
        self.assertIsNotNone(p["doi:10.1000/aaa"]["fetched"])
        self.assertNotIn("abstract", p["doi:10.1000/aaa"])
        self.assertIsNone(p["doi:10.2000/ddd"]["abstract_source"])
        self.assertIsNotNone(p["doi:10.2000/ddd"]["fetched"])
        self.assertIsNone(p["doi:10.1000/ccc"]["fetched"])
        self.assertEqual(pi.load_abstracts(self.index), {"doi:10.1000/aaa": "An abstract."})

        _, asked = self.build({})
        self.assertEqual(asked, ["doi:10.1000/ccc"])

        _, asked = self.build({}, retry_missing=True)
        self.assertEqual(sorted(asked), ["doi:10.1000/ccc", "doi:10.2000/ddd", "doi:10.3000/eee",
                                         "title:title only paper"])

        os.remove(os.path.join(self.index, pi.ABSTRACTS))
        _, asked = self.build({"doi:10.1000/aaa": hit})
        self.assertIn("doi:10.1000/aaa", asked)
        self.assertEqual(pi.load_abstracts(self.index), {"doi:10.1000/aaa": "An abstract."})

    def test_truncated_body_leaves_the_record_unfetched(self):
        f, _ = fetcher({})
        f.opener.open = lambda req, timeout=None: Short(b"{}")
        pi.build(self.root, fetcher=f, log=lambda m: None, only=["doi:10.1000/aaa"])
        self.assertIsNone(self.papers()["doi:10.1000/aaa"]["fetched"])
        self.assertEqual(pi.load_abstracts(self.index), {})

    def test_limit_and_only(self):
        _, asked = self.build({}, limit=2)
        self.assertEqual(asked, ["doi:10.1000/aaa", "doi:10.1000/ccc"])
        _, asked = self.build({}, only=["area/topic-b"])
        self.assertEqual(asked, ["doi:10.2000/ddd", "doi:10.3000/eee", "title:title only paper"])
        _, asked = self.build({}, retry_missing=True, only=["doi:10.1000/ccc", "area/topic"])
        self.assertEqual(asked, ["doi:10.1000/ccc"])

    def test_interrupt_keeps_earlier_fetches(self):
        hit = ("crossref", "An abstract.")
        with self.assertRaises(KeyboardInterrupt):
            self.build({"doi:10.1000/aaa": hit, "doi:10.1000/ccc": KeyboardInterrupt()})
        p = self.papers()
        self.assertEqual(p["doi:10.1000/aaa"]["abstract_source"], "crossref")
        self.assertIsNotNone(p["doi:10.1000/aaa"]["fetched"])
        self.assertIsNone(p["doi:10.1000/ccc"]["fetched"])
        self.assertEqual(pi.load_abstracts(self.index), {"doi:10.1000/aaa": "An abstract."})

    def test_output_is_sorted_and_stable(self):
        self.build({}, offline=True)
        path = os.path.join(self.index, pi.PAPERS)
        with open(path, encoding="utf-8") as f:
            first = f.read()
        lines = first.splitlines()
        self.assertEqual(lines, sorted(lines, key=lambda l: json.loads(l)["key"]))
        self.assertEqual(list(json.loads(lines[0])), sorted(json.loads(lines[0])))
        self.build({}, offline=True)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), first)
        self.assertEqual([n for n in os.listdir(self.index) if n.endswith(".tmp")], [])


class Query(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(pi.tokens("The Graphs of Policies, and a class"), ["graph", "policy", "class"])

    def test_bm25_prefers_rarer_and_denser_terms(self):
        docs = [pi.tokens("register allocation graph coloring"),
                pi.tokens("graph neural networks"),
                pi.tokens("register register allocation spilling")]
        s = pi.bm25(docs, pi.tokens("register"))
        self.assertEqual(s[1], 0.0)
        self.assertGreater(s[0], 0)
        self.assertGreater(s[2], s[0])
        self.assertEqual(pi.bm25([], ["x"]), [])

    def test_query_ranks_and_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_root(tmp)
            pi.build(tmp, offline=True, log=lambda m: None)
            pi.write_jsonl(os.path.join(tmp, "index", pi.ABSTRACTS),
                           [{"key": "doi:10.2000/ddd", "abstract": "Spilling registers in loops."}])
            hits = pi.query(tmp, "spilling registers")
            self.assertEqual([r["key"] for _, r, _ in hits], ["doi:10.2000/ddd"])
            self.assertEqual(hits[0][2], "Spilling registers in loops.")
            self.assertEqual(pi.query(tmp, "spilling", area="area/topic-a"), [])
            keys = [r["key"] for _, r, _ in pi.query(tmp, "paper", n=2)]
            self.assertEqual(len(keys), 2)


class Cli(unittest.TestCase):
    def run_cli(self, *argv):
        import importlib.util
        spec = importlib.util.spec_from_file_location("paper_index_cli", os.path.join(BIN, "paper-index.py"))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_build_query_watch(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_root(tmp)
            rc, _, err = self.run_cli("--root", tmp, "query", "paper")
            self.assertEqual(rc, 1)
            self.assertIn("build", err)
            self.assertEqual(self.run_cli("--root", tmp, "build", "--offline")[0], 0)
            rc, out, _ = self.run_cli("--root", tmp, "query", "--json", "-n", "1", "chained")
            self.assertEqual(rc, 0)
            hit = json.loads(out)
            self.assertEqual(hit["key"], "doi:10.3000/eee")
            self.assertIn("score", hit)
            self.assertIsNone(hit["abstract"])
            rc, out, _ = self.run_cli("--root", tmp, "query", "--abstract", "chained")
            self.assertIn("(no abstract)", out)
            self.assertEqual(self.run_cli("--root", tmp, "watch")[0], 2)


if __name__ == "__main__":
    unittest.main()
