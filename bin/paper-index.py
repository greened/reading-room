#!/usr/bin/env python3
"""Index the papers in the reading guides and search them.

Usage:
    bin/paper-index.py build [--offline] [--limit N] [--retry-missing] [--only KEY_OR_PATH]...
    bin/paper-index.py query [-n N] [--area PATH] [--abstract] [--json] WORDS...
    bin/paper-index.py watch

build writes index/papers.jsonl and the git-ignored index/abstracts.jsonl.
Set PAPER_INDEX_MAILTO to add a contact address to the User-Agent.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import textwrap

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paperindex

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def positive(s):
    n = int(s)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(prog="paper-index.py", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=ROOT, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="rebuild the index from the guides and fetch missing abstracts")
    b.add_argument("--offline", action="store_true", help="rebuild metadata only, fetch nothing")
    b.add_argument("--limit", type=positive, help="fetch at most N papers")
    b.add_argument("--retry-missing", action="store_true",
                   help="refetch papers whose earlier lookups found no abstract")
    b.add_argument("--only", action="append", default=[], metavar="KEY_OR_PATH",
                   help="fetch only this index key or papers under this area/topic path")

    q = sub.add_parser("query", help="rank papers against a free-text query")
    q.add_argument("words", nargs="+")
    q.add_argument("-n", type=positive, default=10, help="number of hits")
    q.add_argument("--area", help="restrict to an area or <area>/<topic> path")
    q.add_argument("--abstract", action="store_true", help="print each hit's abstract")
    q.add_argument("--json", action="store_true", help="print hits as JSON lines")

    sub.add_parser("watch", help="not implemented yet")

    a = ap.parse_args(argv)
    if a.cmd == "build":
        paperindex.build(a.root, offline=a.offline, limit=a.limit,
                         retry_missing=a.retry_missing, only=a.only)
        return 0
    if a.cmd == "watch":
        print("paper-index.py: watch is not implemented yet", file=sys.stderr)
        return 2

    if not os.path.exists(os.path.join(a.root, "index", paperindex.PAPERS)):
        print("paper-index.py: no index/papers.jsonl, run `bin/paper-index.py build` first", file=sys.stderr)
        return 1
    hits = paperindex.query(a.root, " ".join(a.words), n=a.n, area=a.area)
    for score, rec, abstract in hits:
        if a.json:
            print(json.dumps(dict(rec, score=round(score, 4), abstract=abstract),
                             sort_keys=True, ensure_ascii=False))
            continue
        year = f" ({rec['year']})" if rec["year"] else ""
        print(f"{score:6.2f}  {rec['title']}{year}")
        print(f"        {rec['key']}  {rec['best_link'] or ''}".rstrip())
        print("        " + ", ".join(sorted({g["path"] for g in rec["guides"]})))
        if a.abstract:
            print(textwrap.fill(abstract or "(no abstract)", width=88,
                                initial_indent="        ", subsequent_indent="        "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
