# Build every reading guide (HTML -> PDF). The PDFs are artifacts, not committed.
#
#   make            # render all guides to PDF
#   make fetch      # run every topic's fetch.sh (downloads papers/books)
#   make clean      # remove rendered PDFs
#   make list       # show discovered guides
#   make index      # rebuild index/papers.jsonl and fetch missing abstracts
#   make test       # run the unit tests
#
# A single guide:  make machine-learning/transformers/reading-guide.pdf

RENDER := bin/render.sh
# tests/ holds golden copies of generated files, not guides.
GUIDES := $(shell find . -path ./tests -prune -o -name reading-guide.html -print)
PDFS   := $(GUIDES:.html=.pdf)
FETCHERS := $(shell find . -path ./tests -prune -o -name fetch.sh -print)

.PHONY: all guides fetch clean list index test
all: guides
guides: $(PDFS)

%.pdf: %.html $(RENDER) lib/guide.css
	$(RENDER) $< $@

fetch:
	@for f in $(FETCHERS); do echo ">> $$f"; ( cd $$(dirname $$f) && ./fetch.sh ); done

clean:
	rm -f $(PDFS)

list:
	@echo "guides:"; for g in $(GUIDES); do echo "  $$g"; done

index:
	bin/paper-index.py build

test:
	python3 -m unittest discover -s tests
