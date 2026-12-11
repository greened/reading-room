#!/usr/bin/env python3
"""Generate a topic's reading-guide.html (+ fetch.sh) from its README.md.

The README is the single source of truth; the HTML is a faithful render of it, so
the two never drift. Every guide — subtopic list, area survey, or a rich guide like
machine-learning/transformers — uses the one grammar below and the shared house
style (lib/guide.css).

GRAMMAR  (Markdown that also reads well on GitHub)
--------------------------------------------------
    # Title                       → <h1>; first paragraph after it → .sub;
                                     further paragraphs before a section → .lead

    > **Lead-in.** body…          → blockquote whose first line is bold → a .why box

    ## Reading order              → optional wrapper heading (skipped as a header)

    ### Section title             → <h2>; an italic-only line right under it → .grouphdr
    *why this section is here*

    - **Companion** — [Label](url). note.     (a bullet BEFORE any numbered paper in
                                               a section → a "watch/read first" .comp list)

    1. **Title** — Authors · Venue Year · 15pp · [Label](url) · [Label](url). Why.
       - **Companion** — [Label](url). note.   (indented bullet → nested .comp list)

    ## Reference shelf — books    → a .refs list; bullets:
    - **FREE**/**BUY** **Title** — Author (Year) · 320pp · note. [Label](url)

    ## Key terms                  → a .notekey glossary; bullets: - **term** — definition.

    <!--html--> …raw HTML… <!--/html-->    → emitted verbatim, in document order
                                             (bespoke boxes: equations, diagrams — sparingly)

Field rules inside a paper/companion line:
  * `Npp` (e.g. 15pp) → a page count, shown in the badge (PDF·15pp).
  * `[Label](url)` → a link; its kind sets the badge — youtube→VIDEO, doi.org/"DOI"→DOI
    (paywalled), "PS"→PS (open, PostScript),
    *.pdf|arxiv.org|pdf|page|arxiv|openai|tr|book→PDF (open), else WEB.
  * remaining `·`-separated text → authors (first) then venue/date (.meta line).
  The badge is the entry's best OPEN link if any, else DOI/WEB; the why-sentence is the
  prose after the last link. Open links are collected into fetch.sh.

Usage: bin/gen-guide.py <topic-dir> [<css-relative-path>]
"""
import os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from guide_parse import BOLD, LINK, badge_kind, parse, parse_fields

d = sys.argv[1].rstrip("/")
css = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else "../../lib/guide.css"
lines = open(os.path.join(d, "README.md"), encoding="utf-8").read().splitlines()


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def inline(s):
    """Render **bold**/*italic* and [links]; escape the rest."""
    out, last = [], 0
    for m in LINK.finditer(s):
        out.append(("t", s[last:m.start()])); out.append(("a", (m.group(1), m.group(2)))); last = m.end()
    out.append(("t", s[last:]))
    r = []
    for kind, val in out:
        if kind == "a":
            r.append(f'<a href="{val[1]}">{esc(val[0])}</a>')
        else:
            t = esc(val)
            t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
            t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", t)
            r.append(t)
    return "".join(r)


def primary_badge(anchors, pages, book=False):
    if book:
        kind, txt = "book", "BOOK"
    elif anchors:
        chosen = None
        for l, u in anchors:
            k, t = badge_kind(l, u)
            if k == "pdf":
                chosen = (k, t); break
            chosen = chosen or (k, t)
        kind, txt = chosen
    else:
        kind, txt = "web", "DOI"
    if pages and kind in ("pdf", "web", "book"):
        txt = f"{txt}&middot;{pages}pp"
    return f'<span class="badge b-{kind}">{txt}</span>'


def anchors_html(anchors):
    return " &middot; ".join(f'<a href="{u}">{esc(l)}</a>' for l, u in anchors)


def companion_html(raw):
    """A companion/watch bullet: **Name** — [Label](url). note."""
    bm = BOLD.match(raw.strip())
    name = bm.group(1) if bm else ""
    a, v, p, anchors, why = parse_fields(raw.strip()[bm.end():] if bm else raw)
    if anchors:
        badge = primary_badge(anchors, p)
    elif name.rstrip().endswith("/"):
        badge = '<span class="badge b-web">DIR</span>'   # a "Going deeper" subtopic pointer
    else:
        badge = '<span class="badge b-web">WEB</span>'
    extra = f" {inline(why)}" if why else ""
    tail = f' {anchors_html(anchors)}' if anchors else ""
    return f'<li>{badge}<b>{esc(name)}</b>{(" &mdash; " + inline(a)) if a else ""}{extra}{tail}</li>'


# ---- parse -----------------------------------------------------------------
doc = parse(lines)
title, sub, lead, callouts = doc["title"], doc["sub"], doc["lead"], doc["callouts"]
blocks, books, terms = doc["blocks"], doc["books"], doc["terms"]
pdfs = []
for kind, payload in blocks:
    if kind != "section":
        continue
    payload["watch"] = [companion_html(w) for w in payload["watch"]]
    for p in payload["papers"]:
        p["venue"] = " &middot; ".join(esc(v) for v in p["venue"])
        p["comps"] = [companion_html(c) for c in p["comps"]]
        for l, u in p["anchors"]:
            # A page or book link is usually a landing page, so fetch only a direct PDF.
            landing = l.lower() in ("page", "book") and not u.lower().endswith(".pdf")
            if badge_kind(l, u)[0] == "pdf" and not landing:
                pdfs.append((p["title"], u, l.lower() == "ps"))
for bk in books:
    bk["venue"] = " &middot; ".join(esc(v) for v in bk["venue"])

# ---- render ----------------------------------------------------------------
npapers = sum(len(b[1]["papers"]) for b in blocks if b[0] == "section")
totpp = sum(int(pp["pages"]) for b in blocks if b[0] == "section" for pp in b[1]["papers"] if pp["pages"])
kinds = set()
for b in blocks:
    if b[0] == "section":
        for pp in b[1]["papers"]:
            for l, u in pp["anchors"]:
                kinds.add(badge_kind(l, u)[0])
legend = []
if "pdf" in kinds:
    legend.append('<span class="badge b-pdf">PDF</span>open copy (see <span class="file">fetch.sh</span>)')
if "web" in kinds:
    legend.append('<span class="badge b-web">DOI</span>publisher link only')
if "vid" in kinds:
    legend.append('<span class="badge b-vid">VIDEO</span>')
tally = f"{npapers} papers"
if totpp:
    tally += f" &middot; &asymp; <b>{totpp} pp</b> of primary reading"
tally += (". &nbsp; Legend: " + " &middot; ".join(legend)) if legend else "."

out = ['<!DOCTYPE html>', '<html lang="en">', '<head>', '<meta charset="utf-8">',
       f'<title>{esc(title)}</title>', f'<link rel="stylesheet" href="{css}">', '</head>', '<body>', '',
       f'<h1>{esc(title)}</h1>']
if sub:
    out.append(f'<p class="sub">{inline(sub)}</p>')
for p in lead:
    out.append(f'<p class="lead">{inline(p)}</p>')
out.append(f'<p class="tally">{tally}</p>')
for c in callouts:
    out.append(f'<div class="why">{inline(c)}</div>')
out.append('')

counter = 0
for kind, payload in blocks:
    if kind == "raw":
        out.append(payload); out.append(''); continue
    if kind == "books":
        if not books:
            continue
        out.append('<h2>Reference shelf &mdash; books</h2>')
        out.append('<p class="grouphdr">The standard texts for the area; free copies linked where a legal one exists.</p>')
        out.append('<ul class="refs">')
        for bk in books:
            badge = primary_badge(bk["anchors"], bk["pages"], book=(bk["tag"] != "BUY"))
            if bk["tag"] == "BUY":
                badge = f'<span class="badge b-buy">BUY{("&middot;" + bk["pages"] + "pp") if bk["pages"] else ""}</span>'
            meta = f' ({bk["venue"]})' if bk["venue"] else ""
            au = f' &mdash; {inline(bk["authors"])}' if bk["authors"] else ""
            why = f' &middot; {inline(bk["why"])}' if bk["why"] else ""
            tail = f' {anchors_html(bk["anchors"])}' if bk["anchors"] else ""
            out.append(f'  <li>{badge}<b>{esc(bk["title"])}</b>{au}{meta}{why}{tail}</li>')
        out.append('</ul>'); out.append(''); continue
    if kind == "terms":
        if not terms:
            continue
        out.append('<h2>Key terms</h2>')
        out.append('<p class="grouphdr">Vocabulary used across this list.</p>')
        defs = " &nbsp; ".join(f'<b>{esc(t)}</b> &mdash; {inline(dfn)}' for t, dfn in terms)
        out.append(f'<div class="notekey">{defs}</div>'); out.append(''); continue

    sec = payload
    if sec["head"]:
        out.append(f'<h2>{inline(sec["head"])}</h2>')
    if sec["rationale"]:
        out.append(f'<p class="grouphdr">{inline(sec["rationale"])}</p>')
    if sec["watch"]:
        out.append('<ul class="comp">')
        out += ["  " + w for w in sec["watch"]]
        out.append('</ul>')
    if sec["papers"]:
        start = counter + 1
        attr = f' start="{start}"' + (f' style="counter-reset:item {counter};"' if counter else "")
        out.append(f'<ol class="papers"{attr}>')
        for p in sec["papers"]:
            counter += 1
            badge = primary_badge(p["anchors"], p["pages"])
            metaline = badge + p["venue"]
            if p["venue"] and p["anchors"]:
                metaline += " &middot; "
            metaline += anchors_html(p["anchors"])
            out.append('  <li>')
            out.append(f'    <span class="title">{inline(p["title"])}</span>' + (f' &mdash; {inline(p["authors"])}' if p["authors"] else ""))
            out.append(f'    <div class="meta">{metaline}</div>')
            if p["why"]:
                out.append(f'    <div class="why-here">{inline(p["why"])}</div>')
            if p["comps"]:
                out.append('    <ul class="comp">')
                out += ["      " + c for c in p["comps"]]
                out.append('    </ul>')
            out.append('  </li>')
        out.append('</ol>')
    out.append('')

out += ['</body>', '</html>', '']
open(os.path.join(d, "reading-guide.html"), "w", encoding="utf-8").write("\n".join(out))

# ---- fetch.sh --------------------------------------------------------------
def slug(t):
    return re.sub(r"[^A-Za-z0-9]+", "-", t)[:48].strip("-")
fl = ['#!/usr/bin/env bash',
      '# Auto-generated by bin/gen-guide.py. Downloads the open PDFs for this list.',
      'set -uo pipefail', 'cd "$(dirname "$0")"', 'OUT=pdfs; mkdir -p "$OUT"',
      '# Some hosts (HAL, Springer, the Wayback Machine) answer a "Mozilla" UA with a bot check. Others (oracle.com) refuse a UA without it.',
      "UAS=('reading-room-fetch' 'Mozilla/5.0')",
      'dl(){ local u="$1" f="$OUT/$2" ua; for ua in "${UAS[@]}"; do',
      '  if curl -fsSL --connect-timeout 20 --max-time 300 -A "$ua" -o "$f" "$u" && [ "$(head -c4 "$f")" = "%PDF" ]; then echo "ok   $2"; return; fi',
      '  done; echo "FAIL $2"; rm -f "$f"; }']
if any(ps for _, _, ps in pdfs):
    fl += ['# Converts a PostScript copy to PDF when ps2pdf is installed, else keeps the .ps.',
           'dlps(){ local u="$1" f="$OUT/$2.ps" ua; for ua in "${UAS[@]}"; do',
           '  if curl -fsSL --connect-timeout 20 --max-time 300 -A "$ua" -o "$f" "$u" && [ "$(head -c2 "$f")" = "%!" ]; then',
           '    if command -v ps2pdf >/dev/null && ps2pdf "$f" "$OUT/$2.pdf"; then rm -f "$f"; echo "ok   $2.pdf"; else echo "ok   $2.ps"; fi; return',
           '  fi; done; echo "FAIL $2.ps"; rm -f "$f"; }']
for t, u, ps in pdfs:
    u = re.sub(r"^(https?://arxiv\.org)/abs/", r"\1/pdf/", u)  # the abstract page is HTML
    fl.append(f'dlps "{u}" "{slug(t)}"' if ps else f'dl "{u}" "{slug(t)}.pdf"')
fl.append('echo "done -> $OUT/"')
fp = os.path.join(d, "fetch.sh")
open(fp, "w", encoding="utf-8").write("\n".join(fl) + "\n")
os.chmod(fp, 0o755)
print(f"{d}: {npapers} papers ({totpp} pp), {len(pdfs)} open PDFs, {len(books)} books, {len(terms)} terms")
