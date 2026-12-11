"""Parse a topic README.md (the README grammar in AGENTS.md) into plain data.

parse(lines) returns the document structure with text left as raw Markdown.
Escaping and HTML are left to the caller.
"""
from __future__ import annotations

import re

LINK = re.compile(r"\[([^\]]+)\]\((https?://(?:[^()\s]|\([^()\s]*\))*)\)")
PP = re.compile(r"^\s*(\d+)\s*pp\s*$", re.I)
BOLD = re.compile(r"\*\*(.+?)\*\*")


def badge_kind(label, url):
    lo, u = label.lower(), url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "vid", "VIDEO"
    if "doi.org" in u or lo == "doi":
        return "web", "DOI"
    if lo == "ps":
        return "pdf", "PS"
    if u.endswith(".pdf") or "arxiv.org" in u or lo in ("pdf", "page", "arxiv", "openai", "tr", "book"):
        return "pdf", "PDF"
    return "web", "WEB"


def parse_fields(rest):
    """'— Authors · Venue · 15pp · [L](u) · [L](u). Why.' → (authors, venue list, pages, anchors, why)."""
    rest = re.sub(r"^\s*[—–-]\s*", "", rest.strip())
    links = list(LINK.finditer(rest))
    if links:
        head, why = rest[:links[-1].end()], rest[links[-1].end():]
    else:
        head, why = rest, ""
    why = re.sub(r"^[\.\s·]+", "", why).strip()
    authors, venue, pages, anchors = "", [], "", []
    for idx, f in enumerate([x.strip() for x in head.split("·")]):
        if not f:
            continue
        if LINK.search(f):                       # pull links out; keep any leftover text
            anchors += [(m.group(1), m.group(2)) for m in LINK.finditer(f)]
            f = LINK.sub("", f).strip(" .·—–-")
            if not f:
                continue
        if PP.match(f):
            pages = PP.match(f).group(1)
        elif idx == 0 and not authors:
            authors = f
        else:
            venue.append(f)
    return authors, venue, pages, anchors, why


def parse(lines):
    """Parse README lines into a dict.

    Keys: title, sub, lead (list), callouts (list), books, terms and blocks.
    blocks is the document order: ('section', sec) | ('books', books) |
    ('terms', terms) | ('raw', str). A section is {head, rationale, watch,
    papers}. watch and each paper's comps hold raw companion bullet text. A
    paper is {title, authors, venue (list), pages, anchors, why, comps,
    section}, where section is its section's head.
    """
    title, sub, lead, callouts = "Reading list", "", [], []
    blocks = []
    books, terms = [], []
    cur = None
    mode = "intro"
    i, n = 0, len(lines)

    for j in range(n):
        m = re.match(r"#\s+(.+)$", lines[j])
        if m:
            title = m.group(1).strip(); i = j + 1; break

    def open_section(head, rationale=""):
        sec = {"head": head, "rationale": rationale, "watch": [], "papers": []}
        blocks.append(("section", sec))
        return sec

    while i < n:
        line = lines[i]; s = line.strip()
        indent = len(line) - len(line.lstrip())

        if s == "<!--html-->":
            buf = []; i += 1
            while i < n and lines[i].strip() != "<!--/html-->":
                buf.append(lines[i]); i += 1
            blocks.append(("raw", "\n".join(buf))); i += 1; continue

        m2 = re.match(r"##\s+(.+)$", line)
        m3 = re.match(r"###\s+(.+)$", line)
        if m3:
            rationale = ""
            if i + 1 < n:
                nx = lines[i + 1].strip()
                if nx.startswith("*") and not nx.startswith("**") and nx.endswith("*"):
                    rationale = nx.strip("*").strip(); i += 1
            cur = open_section(m3.group(1).strip(), rationale); mode = "body"; i += 1; continue
        if m2:
            h = m2.group(1).strip(); hl = h.lower()
            if hl.startswith(("reading order", "reading list")):
                mode = "body"; i += 1; continue
            if hl.startswith(("reference shelf", "books")):
                mode = "books"; blocks.append(("books", books)); i += 1; continue
            if hl.startswith(("key terms", "glossary")):
                mode = "terms"; blocks.append(("terms", terms)); i += 1; continue
            cur = open_section(h, ""); mode = "body"; i += 1; continue

        if s.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i])); i += 1
            callouts.append(" ".join(x.strip() for x in buf if x.strip())); continue

        bm = re.match(r"\s*-\s+(.*)$", line)   # allow leading indent (nested companions)
        pm = re.match(r"(\d+)\.\s+(.*)$", line)

        if mode == "books" and bm:
            body = bm.group(1); tag = ""
            tm = re.match(r"\*\*(FREE|BUY)\*\*\s+", body)
            if tm:
                tag = tm.group(1); body = body[tm.end():]
            b = BOLD.match(body)
            bt = b.group(1) if b else body
            a, v, p, anchors, why = parse_fields(body[b.end():] if b else body)
            books.append({"tag": tag, "title": bt, "authors": a, "venue": v, "pages": p, "anchors": anchors, "why": why})
            i += 1; continue

        if mode == "terms" and bm:
            b = BOLD.match(bm.group(1))
            if b:
                terms.append((b.group(1), bm.group(1)[b.end():].lstrip(" —–-").rstrip(".")))
            i += 1; continue

        if pm or (bm and BOLD.match((bm.group(1) or ""))):
            raw = pm.group(2) if pm else bm.group(1)
            if bm and indent >= 2 and cur and cur["papers"]:
                cur["papers"][-1]["comps"].append(raw); i += 1; continue
            if bm and indent >= 2 and cur:
                cur["watch"].append(raw); i += 1; continue
            if cur is None:
                cur = open_section("", "")
            if bm and not cur["papers"] and BOLD.match(raw):
                # top-level bold bullet before papers in a section = watch/companion
                cur["watch"].append(raw); i += 1; continue
            b = BOLD.match(raw)
            if not b:
                i += 1; continue
            a, v, p, anchors, why = parse_fields(raw[b.end():])
            cur["papers"].append({"title": b.group(1), "authors": a, "venue": v,
                                  "pages": p, "anchors": anchors, "why": why, "comps": [],
                                  "section": cur["head"]})
            i += 1; continue

        if s and mode == "intro":
            para = [s]
            while i + 1 < n and lines[i + 1].strip() and not re.match(r"(#|>|-\s|\d+\.\s|<!--)", lines[i + 1].strip()):
                i += 1; para.append(lines[i].strip())
            txt = " ".join(para)
            if not sub:
                sub = txt
            else:
                lead.append(txt)
            i += 1; continue

        i += 1

    return {"title": title, "sub": sub, "lead": lead, "callouts": callouts,
            "blocks": blocks, "books": books, "terms": terms}
