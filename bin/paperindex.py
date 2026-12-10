"""Build and query an index of the papers listed in the reading guides.

index/papers.jsonl holds one record per distinct paper: metadata, the guides
that list it and where its abstract came from. Abstracts themselves live in
index/abstracts.jsonl, a git-ignored cache that build fills from Crossref,
arXiv and Semantic Scholar.
"""
from __future__ import annotations

import datetime
import glob
import html.parser
import http.client
import json
import math
import os
import re
import ssl
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from guide_parse import badge_kind, parse

PAPERS = "papers.jsonl"
ABSTRACTS = "abstracts.jsonl"
LANDMARK = "landmark-papers"

# ---- IDs -------------------------------------------------------------------

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s?#]+")
DOI_HOSTS = ("doi.org", "dx.doi.org", "www.doi.org")
ARXIV_HOSTS = ("arxiv.org", "www.arxiv.org", "export.arxiv.org")
ARXIV_NEW = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$")
ARXIV_OLD = re.compile(r"^([a-z][a-z.\-]*(?:\.[A-Z]{2})?/\d{7})(v\d+)?$")


def doi_from_url(url):
    u = urllib.parse.urlsplit(url)
    host, path = u.hostname or "", u.path
    if host in DOI_HOSTS:
        pass
    elif host == "dl.acm.org" and path.startswith("/doi/"):
        path = re.sub(r"^/doi/(pdf/)?", "/", path)
    else:
        return None
    m = DOI_RE.search(path)
    if not m:
        return None
    return urllib.parse.unquote(m.group(0)).lower().rstrip("./")


def arxiv_from_url(url):
    u = urllib.parse.urlsplit(url)
    if (u.hostname or "") not in ARXIV_HOSTS:
        return None
    m = re.match(r"^/(?:abs|pdf)/(.+?)(?:\.pdf)?/?$", u.path)
    if not m:
        return None
    for pat in (ARXIV_NEW, ARXIV_OLD):
        im = pat.match(m.group(1))
        if im:
            return im.group(1)
    return None


def norm_words(text):
    """Case-, accent- and punctuation-free words of text."""
    t = unicodedata.normalize("NFKD", strip_md(text).casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.findall(r"[0-9a-z]+", t))


def bare_title(title):
    """title without a trailing "(Name)" annotation."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", strip_md(title)) or strip_md(title)


def norm_title(title):
    return norm_words(bare_title(title))


def strip_md(s):
    return re.sub(r"[*`]", "", s).strip()


# ---- guides -> records -----------------------------------------------------

def topics(root):
    """Topic dirs (relative, sorted): <area>/<topic> with a README.md and a generated guide."""
    out = []
    for readme in glob.glob(os.path.join(root, "*", "*", "README.md")):
        d = os.path.dirname(readme)
        if os.path.exists(os.path.join(d, "reading-guide.html")):
            out.append(os.path.relpath(d, root).replace(os.sep, "/"))
    return sorted(out)


def entries(root):
    """Every numbered paper in every guide, in sorted topic order."""
    out = []
    for path in topics(root):
        with open(os.path.join(root, path, "README.md"), encoding="utf-8") as f:
            doc = parse(f.read().splitlines())
        for kind, sec in doc["blocks"]:
            if kind != "section":
                continue
            for p in sec["papers"]:
                out.append(entry(path, p))
    return out


def entry(path, p):
    doi = arxiv = None
    best = None
    for label, url in p["anchors"]:
        doi = doi or doi_from_url(url)
        arxiv = arxiv or arxiv_from_url(url)
        if best is None and badge_kind(label, url)[0] == "pdf":
            best = url
    if best is None and p["anchors"]:
        best = p["anchors"][0][1]
    years = re.findall(r"\b(1[89]\d\d|20\d\d)\b", " ".join(p["venue"]))
    landmark = path.rsplit("/", 1)[-1] == LANDMARK
    why = p["why"]
    if landmark:
        # A landmark survey ends its why with an arrow to the subtopic dir.
        why = re.sub(r"\s*→\s*[\w./-]+/?\s*$", "", why)
    return {
        "path": path,
        "landmark": landmark,
        "title": strip_md(p["title"]),
        "authors": p["authors"],
        "venue": " · ".join(p["venue"]),
        "year": int(years[-1]) if years else None,
        "doi": doi,
        "arxiv": arxiv,
        "best_link": best,
        "section": strip_md(p["section"]),
        "why": why,
    }


def dedupe(es):
    """Group entries naming the same paper into metadata records.

    Entries sharing a DOI or arXiv id are one paper. Groups with the same
    normalised title merge too, unless both carry DOIs (or arXiv ids) and
    those disagree.
    """
    parent = list(range(len(es)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[max(a, b)] = min(a, b)

    seen = {}
    for i, e in enumerate(es):
        for k in ("doi", "arxiv"):
            if e[k]:
                tag = (k, e[k])
                if tag in seen:
                    union(seen[tag], i)
                else:
                    seen[tag] = i

    def ids(root_i):
        got = {"doi": set(), "arxiv": set()}
        for j, e in enumerate(es):
            if find(j) == root_i:
                for k in got:
                    if e[k]:
                        got[k].add(e[k])
        return got

    by_title = {}
    for i, e in enumerate(es):
        by_title.setdefault(norm_title(e["title"]), []).append(i)
    for idxs in by_title.values():
        for i in idxs[1:]:
            a, b = find(idxs[0]), find(i)
            if a == b:
                continue
            ia, ib = ids(a), ids(b)
            if any(ia[k] and ib[k] and not ia[k] & ib[k] for k in ia):
                continue
            union(a, b)

    groups = {}
    for i in range(len(es)):
        groups.setdefault(find(i), []).append(es[i])
    records = {}
    for members in groups.values():
        rec = record(members)
        if rec["key"] in records:
            raise RuntimeError(f"two papers share the index key {rec['key']}")
        records[rec["key"]] = rec
    return records


def record(members):
    canon = next((e for e in members if not e["landmark"]), members[0])
    doi = canon["doi"] or next((e["doi"] for e in members if e["doi"]), None)
    arxiv = canon["arxiv"] or next((e["arxiv"] for e in members if e["arxiv"]), None)
    if doi:
        key = "doi:" + doi
    elif arxiv:
        key = "arxiv:" + arxiv
    else:
        key = "title:" + norm_title(canon["title"])
    guides = sorted(({"path": e["path"], "section": e["section"], "why": e["why"]} for e in members),
                    key=lambda g: (g["path"], g["section"], g["why"]))
    return {"key": key, "title": canon["title"], "authors": canon["authors"],
            "venue": canon["venue"], "year": canon["year"], "doi": doi, "arxiv": arxiv,
            "best_link": canon["best_link"], "guides": guides,
            "abstract_source": None, "fetched": None}


# ---- storage ---------------------------------------------------------------

def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    """Replace path atomically with rows, one sorted-key JSON object per line."""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix="." + os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def save(index_dir, records, abstracts):
    keys = sorted(records)
    write_jsonl(os.path.join(index_dir, PAPERS), [records[k] for k in keys])
    write_jsonl(os.path.join(index_dir, ABSTRACTS),
                [{"key": k, "abstract": abstracts[k]} for k in keys if k in abstracts])


def load_abstracts(index_dir):
    out = {}
    for row in read_jsonl(os.path.join(index_dir, ABSTRACTS)):
        if isinstance(row.get("key"), str) and isinstance(row.get("abstract"), str):
            out[row["key"]] = row["abstract"]
    return out


# ---- sanitising ------------------------------------------------------------

MAX_ABSTRACT = 4000
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
DTD = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.I)


# Crossref wraps the heading "Abstract" in a title element.
SKIP_TAGS = ("script", "style", "title", "jats:title")


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip, self.seen = [], 0, False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1
        self.parts.append(" ")

    def handle_data(self, data):
        if self.skip:
            return
        # A bare heading in its own element, such as <jats:p>Abstract</jats:p>.
        if not self.seen and data.strip():
            self.seen = True
            if data.strip().casefold() == "abstract":
                return
        self.parts.append(data)


def sanitize(text):
    """Plain text from an abstract carrying markup, or None if it is unusable."""
    if not isinstance(text, str):
        return None
    # The cap leaves room for markup around a full-length abstract.
    text = text[:MAX_ABSTRACT * 16]
    if DTD.search(text):
        return None
    p = _Text()
    p.feed(text)
    p.close()
    t = CONTROL.sub("", "".join(p.parts))
    t = " ".join(t.split())
    t = re.sub(r"^abstract\s*[:.—–-]\s*", "", t, flags=re.I)
    t = t[:MAX_ABSTRACT].rstrip()
    return t or None


def json_body(body):
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return None


# ---- fetching --------------------------------------------------------------

ALLOWED = {"api.crossref.org": 1.0, "export.arxiv.org": 3.0, "api.semanticscholar.org": 1.1}
TIMEOUT = 20
DEADLINE = 60
CHUNK = 64 * 1024
MAX_BODY = 2 * 1024 * 1024
RETRIES = 3
MAX_RETRY_AFTER = 60
UA = "reading-room-paper-index (+https://github.com/greened/reading-room)"
S2_FIELDS = "title,abstract"


class TransportError(Exception):
    """A source could not be reached, so its answer is unknown."""


class Refused(Exception):
    """A URL or redirect outside the allowlist."""


class Overrun(Exception):
    """A body read ran past DEADLINE."""


def check_url(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in ALLOWED or u.port not in (None, 443):
        raise Refused(url)
    return u.hostname


class AllowlistRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            check_url(urllib.parse.urljoin(req.full_url, newurl))
        except Refused:
            if fp is not None:
                fp.close()
            raise
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def user_agent():
    mailto = os.environ.get("PAPER_INDEX_MAILTO", "").strip()
    if not mailto:
        return UA
    if not re.fullmatch(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,189}", mailto):
        raise SystemExit("PAPER_INDEX_MAILTO must be a plain ASCII email address, "
                         "such as name@example.org")
    return f"{UA}; mailto:{mailto}"


def make_opener():
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(AllowlistRedirect(), urllib.request.HTTPSHandler(context=ctx))


class Fetcher:
    """HTTPS GETs to the allowlisted APIs, spaced per host, with bounded retries."""

    def __init__(self, opener=None, clock=time.monotonic, sleep=time.sleep):
        self.opener = opener or make_opener()
        self.clock, self.sleep = clock, sleep
        self.ua = user_agent()
        self.last = {}

    def _wait(self, host):
        if host in self.last:
            gap = self.last[host] + ALLOWED[host] - self.clock()
            if gap > 0:
                self.sleep(gap)
        self.last[host] = self.clock()

    def _read(self, resp, start):
        """Up to MAX_BODY + 1 bytes of resp, read in chunks."""
        chunks, size = [], 0
        while size <= MAX_BODY:
            chunk = resp.read1(min(CHUNK, MAX_BODY + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            # DEADLINE bounds the body read. Waiting for headers inside open()
            # is bounded only by TIMEOUT per socket operation.
            if self.clock() - start > DEADLINE:
                raise Overrun(f"no complete answer within {DEADLINE}s")
        # A short Content-Length body ends with b"" rather than an error.
        length = getattr(resp, "length", None)
        if size <= MAX_BODY and isinstance(length, int) and length > 0:
            raise http.client.IncompleteRead(b"".join(chunks), length)
        return b"".join(chunks)

    def get(self, url):
        """Body bytes, or None when the source definitively has nothing.

        Raises TransportError when the answer is unknown after retries.
        """
        host = check_url(url)
        overruns = 0
        for attempt in range(RETRIES + 1):
            self._wait(host)
            delay = 2 ** attempt
            start = self.clock()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.ua})
                with self.opener.open(req, timeout=TIMEOUT) as resp:
                    body = self._read(resp, start)
                return None if len(body) > MAX_BODY else body
            except Refused:
                return None
            except urllib.error.HTTPError as e:
                retry_after = e.headers.get("Retry-After", "") if e.headers else ""
                e.close()
                if e.code != 429 and e.code < 500:
                    return None
                if re.fullmatch(r"[0-9]{1,4}", retry_after.strip()):
                    delay = int(retry_after.strip())
            except Overrun:
                # Each overrun costs a full DEADLINE, so retry it only once.
                overruns += 1
                if overruns > 1:
                    break
            except (OSError, http.client.HTTPException):
                pass
            if attempt < RETRIES:
                self.sleep(min(delay, MAX_RETRY_AFTER))
        raise TransportError(url)


def from_crossref(f, rec):
    if not rec["doi"]:
        return None
    body = f.get("https://api.crossref.org/works/" + urllib.parse.quote(rec["doi"], safe="/"))
    data = json_body(body) if body else None
    msg = data.get("message") if isinstance(data, dict) else None
    return sanitize(msg.get("abstract")) if isinstance(msg, dict) else None


def from_arxiv(f, rec):
    if not rec["arxiv"]:
        return None
    body = f.get("https://export.arxiv.org/api/query?" +
                 urllib.parse.urlencode({"id_list": rec["arxiv"], "max_results": "1"}))
    if not body:
        return None
    text = body.decode("utf-8", "replace")
    if DTD.search(text):
        return None
    # find() keeps the scan linear when a closing tag is missing.
    m = re.search(r"<entry\b", text)
    end = text.find("</entry>", m.end()) if m else -1
    if end < 0:
        return None
    entry = text[m.start():end]
    if "arxiv.org/api/errors" in entry:
        return None
    s = re.search(r"<summary\b[^<>]*>", entry)
    stop = entry.find("</summary>", s.end()) if s else -1
    return sanitize(entry[s.end():stop]) if stop >= 0 else None


def _s2_abstract(data, want_title=None):
    if not isinstance(data, dict):
        return None
    if want_title is not None:
        got = data.get("title")
        if not isinstance(got, str) or norm_title(got) not in want_title:
            return None
    return sanitize(data.get("abstract"))


def from_s2_id(f, rec):
    for prefix, ident in (("DOI:", rec["doi"]), ("ARXIV:", rec["arxiv"])):
        if not ident:
            continue
        body = f.get("https://api.semanticscholar.org/graph/v1/paper/" +
                     urllib.parse.quote(prefix + ident, safe=":/") + "?fields=" + S2_FIELDS)
        got = _s2_abstract(json_body(body)) if body else None
        if got:
            return got
    return None


def from_s2_title(f, rec):
    want = {norm_title(rec["title"]), norm_words(rec["title"])}
    body = f.get("https://api.semanticscholar.org/graph/v1/paper/search/match?" +
                 urllib.parse.urlencode({"query": bare_title(rec["title"]), "fields": S2_FIELDS}))
    data = json_body(body) if body else None
    hits = data.get("data") if isinstance(data, dict) else None
    if not isinstance(hits, list) or not hits:
        return None
    return _s2_abstract(hits[0], want)


SOURCES = (("crossref", from_crossref), ("arxiv", from_arxiv),
           ("s2", from_s2_id), ("s2-title", from_s2_title))


def fetch_abstract(f, rec):
    """(source, abstract), (None, None) when every source has nothing.

    Raises TransportError when no source answered and at least one was unreachable.
    """
    unreachable = False
    for name, fn in SOURCES:
        try:
            got = fn(f, rec)
        except TransportError:
            unreachable = True
            continue
        if got:
            return name, got
    if unreachable:
        raise TransportError(rec["key"])
    return None, None


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- build -----------------------------------------------------------------

def wants_fetch(rec, abstracts, retry_missing):
    if rec["key"] in abstracts:
        return False
    if rec["fetched"] is None or rec["abstract_source"] is not None:
        return True
    return retry_missing


def in_area(rec, area):
    """Whether rec is listed under area, an area or <area>/<topic> path."""
    area = area.rstrip("/")
    return any(g["path"] == area or g["path"].startswith(area + "/") for g in rec["guides"])


def matches_only(rec, only):
    return any(rec["key"] == o or in_area(rec, o) for o in only)


def build(root, offline=False, limit=None, retry_missing=False, only=(), fetcher=None, log=None):
    """Rebuild index/papers.jsonl from the guides and fill abstracts.jsonl.

    Fetch state carries over by key from the previous papers.jsonl. Returns
    the records.
    """
    log = log or (lambda msg: print(msg, file=sys.stderr))
    index_dir = os.path.join(root, "index")
    records = dedupe(entries(root))
    for old in read_jsonl(os.path.join(index_dir, PAPERS)):
        rec = records.get(old.get("key")) if isinstance(old, dict) and isinstance(old.get("key"), str) else None
        source, fetched = (old.get("abstract_source"), old.get("fetched")) if rec else (None, None)
        if rec and isinstance(fetched, str) and (source is None or source in dict(SOURCES)):
            rec["abstract_source"], rec["fetched"] = source, fetched
    abstracts = load_abstracts(index_dir)
    todo = [] if offline else [r for k, r in sorted(records.items())
                               if wants_fetch(r, abstracts, retry_missing)
                               and (not only or matches_only(r, only))]
    if limit is not None:
        todo = todo[:limit]
    log(f"{len(records)} papers, {len(abstracts)} cached abstracts, {len(todo)} to fetch")
    f = None
    try:
        for i, rec in enumerate(todo, 1):
            f = f or fetcher or Fetcher()
            try:
                source, text = fetch_abstract(f, rec)
            except TransportError:
                log(f"[{i}/{len(todo)}] {rec['key']}: unreachable, will retry")
                continue
            rec["abstract_source"], rec["fetched"] = source, now()
            if text:
                abstracts[rec["key"]] = text
            log(f"[{i}/{len(todo)}] {rec['key']}: {source or 'none'}")
    finally:
        save(index_dir, records, abstracts)
    return records


# ---- query -----------------------------------------------------------------

STOP = frozenset("""a an and are as at be by for from in into is it of on or that the
their this to via with without""".split())


def tokens(text):
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in STOP:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def doc_tokens(rec, abstract):
    parts = [rec["title"], rec["title"], abstract or ""]
    for g in rec["guides"]:
        parts += [g["why"], g["section"]]
    return tokens(" ".join(parts))


def bm25(docs, query, k1=1.5, b=0.75):
    """Score each token list in docs against the query tokens."""
    n = len(docs)
    if not n:
        return []
    avg = sum(len(d) for d in docs) / n or 1.0
    df = {}
    for d in docs:
        for t in set(d):
            df[t] = df.get(t, 0) + 1
    scores = []
    for d in docs:
        tf = {}
        for t in d:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for q in set(query):
            if q not in tf:
                continue
            idf = math.log((n - df[q] + 0.5) / (df[q] + 0.5) + 1)
            s += idf * tf[q] * (k1 + 1) / (tf[q] + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return scores


def query(root, text, n=10, area=None):
    """The top n (score, record, abstract) hits for text, best first."""
    index_dir = os.path.join(root, "index")
    recs = read_jsonl(os.path.join(index_dir, PAPERS))
    if area:
        recs = [r for r in recs if in_area(r, area)]
    abstracts = load_abstracts(index_dir)
    scores = bm25([doc_tokens(r, abstracts.get(r["key"])) for r in recs], tokens(text))
    hits = [(s, r) for s, r in zip(scores, recs) if s > 0]
    hits.sort(key=lambda h: (-h[0], h[1]["key"]))
    return [(s, r, abstracts.get(r["key"])) for s, r in hits[:n]]
