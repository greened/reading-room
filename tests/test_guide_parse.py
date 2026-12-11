from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(os.path.dirname(HERE), "bin")
sys.path.insert(0, BIN)

import guide_parse

GUIDES = os.path.join(HERE, "fixtures", "guides")
GOLDEN = os.path.join(HERE, "fixtures", "golden")


def read_lines(name):
    with open(os.path.join(GUIDES, name, "README.md"), encoding="utf-8") as f:
        return f.read().splitlines()


def papers(doc):
    return [p for kind, sec in doc["blocks"] if kind == "section" for p in sec["papers"]]


class GoldenRender(unittest.TestCase):
    """gen-guide.py output matches the golden files."""

    def test_every_fixture_matches_golden(self):
        names = sorted(os.listdir(GUIDES))
        self.assertTrue(names)
        with tempfile.TemporaryDirectory() as tmp:
            for name in names:
                with self.subTest(name=name):
                    topic = os.path.join(tmp, name)
                    os.mkdir(topic)
                    shutil.copy(os.path.join(GUIDES, name, "README.md"), topic)
                    subprocess.run([sys.executable, os.path.join(BIN, "gen-guide.py"), topic],
                                   check=True, stdout=subprocess.DEVNULL)
                    for out in ("reading-guide.html", "fetch.sh"):
                        with open(os.path.join(topic, out), encoding="utf-8") as f:
                            got = f.read()
                        with open(os.path.join(GOLDEN, name, out), encoding="utf-8") as f:
                            want = f.read()
                        self.assertEqual(got, want, f"{name}/{out}")


class Parse(unittest.TestCase):
    def test_papers_carry_section_and_raw_fields(self):
        doc = guide_parse.parse(read_lines("compilers_verified-compilation"))
        ps = papers(doc)
        self.assertEqual(len(ps), 16)
        first = ps[0]
        self.assertEqual(first["section"], "Verified compilers")
        self.assertEqual(first["authors"], "Xavier Leroy")
        self.assertEqual(first["venue"], ["CACM 2009"])
        self.assertEqual(first["pages"], "8")
        self.assertEqual(first["anchors"][0], ("DOI", "https://doi.org/10.1145/1538788.1538814"))
        self.assertTrue(first["comps"][0].startswith("**The CompCert C compiler**"))
        self.assertEqual(ps[5]["section"], "Checking optimizations, not the whole compiler")

    def test_books_terms_and_raw_blocks(self):
        doc = guide_parse.parse(read_lines("compilers_verified-compilation"))
        self.assertEqual([b["tag"] for b in doc["books"]], ["FREE", "BUY"])
        self.assertEqual(doc["books"][0]["venue"], ["2013"])
        self.assertEqual(len(doc["terms"]), 5)
        kinds = [k for k, _ in doc["blocks"]]
        self.assertIn("raw", kinds)
        self.assertLess(kinds.index("raw"), kinds.index("books"))

    def test_watch_list_holds_raw_bullets(self):
        doc = guide_parse.parse(read_lines("machine-learning_transformers"))
        sec = next(s for k, s in doc["blocks"] if k == "section" and s["watch"])
        self.assertTrue(sec["watch"][0].startswith("**3Blue1Brown"))

    def test_landmark_why_keeps_pointer(self):
        doc = guide_parse.parse(read_lines("programming-languages_landmark-papers"))
        self.assertTrue(papers(doc)[0]["why"].endswith("→ semantics-and-language-design/"))

    def test_papers_before_any_section(self):
        doc = guide_parse.parse(["# T", "", "1. **P** — A · V & W · 2001 · [PDF](https://x.org/p.pdf). Why."])
        (p,) = papers(doc)
        self.assertEqual((p["title"], p["section"], p["why"]), ("P", "", "Why."))
        self.assertEqual(p["venue"], ["V & W", "2001"])

    def test_bullets_before_any_section_are_companions(self):
        doc = guide_parse.parse(["# T", "", "- **Read-first companion** — A, [Post](https://x.org/a). Why.",
                                 "", "### S", "1. **P** — A · V · 2001. Why."])
        (sec0, sec1) = [s for k, s in doc["blocks"] if k == "section"]
        self.assertEqual((sec0["head"], sec0["papers"]), ("", []))
        self.assertTrue(sec0["watch"][0].startswith("**Read-first companion**"))
        self.assertEqual([p["title"] for p in sec1["papers"]], ["P"])


class PostScriptFetch(unittest.TestCase):
    """A [PS] link is an open copy that fetch.sh converts to PDF."""

    def test_badge(self):
        self.assertEqual(guide_parse.badge_kind("PS", "https://x.org/p.ps"), ("pdf", "PS"))

    @unittest.skipUnless(shutil.which("ps2pdf"), "needs ps2pdf")
    def test_fetch_converts_to_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "p.ps")
            with open(src, "w") as f:
                f.write("%!PS-Adobe-3.0\n/Times-Roman findfont 12 scalefont setfont\n"
                        "72 720 moveto (hello) show showpage\n")
            topic = os.path.join(tmp, "t")
            os.mkdir(topic)
            with open(os.path.join(topic, "README.md"), "w") as f:
                f.write("# T\n\n### S\n1. **Paper P** — A · V 1990 · [PS](https://x.org/p.ps). Why.\n")
            subprocess.run([sys.executable, os.path.join(BIN, "gen-guide.py"), topic],
                           check=True, stdout=subprocess.DEVNULL)
            fetch = os.path.join(topic, "fetch.sh")
            with open(fetch) as f:
                script = f.read()
            self.assertIn('dlps "https://x.org/p.ps" "Paper-P"', script)
            with open(fetch, "w") as f:
                f.write(script.replace("https://x.org/p.ps", "file://" + src))
            subprocess.run(["bash", fetch], check=True, stdout=subprocess.DEVNULL)
            with open(os.path.join(topic, "pdfs", "Paper-P.pdf"), "rb") as f:
                self.assertEqual(f.read(4), b"%PDF")
            self.assertFalse(os.path.exists(os.path.join(topic, "pdfs", "Paper-P.ps")))


if __name__ == "__main__":
    unittest.main()
