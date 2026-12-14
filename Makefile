# Every step of the pipeline. `make help` lists them.
PY    ?= python3
AS_OF ?= 2026-12-10

.PHONY: help all offline fetch catalog normalize import references lean check analyze report export crosscheck reviews fixtures site portal full full-pipeline full-export full-offline test clean

help:
	@echo "make all          fetch from DRE, then run the whole pipeline (network: DRE, about 1 request/second)"
	@echo "make offline      the same from datasets/snapshots/$(AS_OF), without network"
	@echo "make test         unit and end-to-end tests on the fixture (no network; builds Lean if lake is installed)"
	@echo "make check        lake build + source guard + axiom audit of the generated Lean"
	@echo "make reviews      cross-check defect candidates against the acts as published (network), record verdicts, re-classify"
	@echo "make full         the same pipeline on every diploma in the raw cache (after 'ptlaw fetch --all'), in a copy under build/full"
	@echo "make full-offline the same from an exported full snapshot (FULL_SNAPSHOT or SNAPSHOT_URL), without fetching from DRE"
	@echo "make full-export  export the full database in build/full to FULL_SNAPSHOT for reuse with 'make full-offline'"
	@echo "make site         the web pages, from the committed reports: build/site"
	@echo "make portal       a page per article with its citations linked, after 'make import references': build/site/lei"
	@echo "single steps:     fetch catalog normalize import references lean check analyze report export crosscheck fixtures"
	@echo "AS_OF=YYYY-MM-DD selects the snapshot date (default $(AS_OF))"

all: fetch normalize pipeline
offline: import pipeline
.PHONY: pipeline
pipeline: references lean check analyze report

fetch:
	$(PY) -m ptlaw fetch --as-of $(AS_OF)
catalog:
	$(PY) -m ptlaw catalog
normalize:
	$(PY) -m ptlaw normalize --as-of $(AS_OF)
import:
	$(PY) -m ptlaw import --as-of $(AS_OF)
export:
	$(PY) -m ptlaw export --as-of $(AS_OF)
references:
	$(PY) -m ptlaw references
lean:
	$(PY) -m ptlaw lean
check:
	$(PY) scripts/check_lean.py
analyze:
	$(PY) -m ptlaw analyze
report:
	$(PY) -m ptlaw report
crosscheck:
	$(PY) -m ptlaw crosscheck
# The verdicts in scripts/make_reviews.py belong to snapshot 2026-12-10.
reviews: crosscheck
	$(PY) scripts/make_reviews.py
	$(PY) -m ptlaw analyze
	$(PY) -m ptlaw report
fixtures:
	$(PY) scripts/make_fixtures.py
# The web pages, from the committed reports and readings: build/site.
site:
	$(PY) scripts/make_site.py --as-of $(AS_OF)
# The portal reads the database, so it needs `make import references` first (a few seconds).
# PORTAL_ARGS takes --service-url URL [--ask] once portal/worker is deployed, and --index to
# let search engines index the pages (off by default).
PORTAL_OUT ?= build/site/lei
portal:
	$(PY) portal/build.py --as-of $(AS_OF) --out $(PORTAL_OUT) $(PORTAL_ARGS)
# Every consolidated diploma in the raw cache (after `python3 -m ptlaw fetch --all`), not only
# the nine codes. It runs in a copy of the repository, so that the committed data of the nine
# codes stays as it is; only the report comes back, as reports/<as-of>-all/report.json.gz.
FULL ?= build/full
FULL_SNAPSHOT ?= data/snapshots/$(AS_OF)-all
SNAPSHOT_URL ?=
full-pipeline:
	cd $(FULL) && $(PY) -m ptlaw references && $(PY) -m ptlaw lean && $(PY) scripts/check_lean.py \
		&& $(PY) -m ptlaw analyze && $(PY) -m ptlaw report
	mkdir -p reports/$(AS_OF)-all
	gzip -9nc $(FULL)/reports/$(AS_OF)/report.json > reports/$(AS_OF)-all/report.json.gz
full:
	mkdir -p $(FULL)
	rsync -a --delete --exclude /.git --exclude /data --exclude /build --exclude .lake --exclude __pycache__ ./ $(FULL)/
	cd $(FULL) && export PTLAW_DATA_DIR=$(abspath data) && $(PY) -m ptlaw normalize --all --as-of $(AS_OF)
	$(MAKE) full-pipeline FULL=$(FULL) AS_OF=$(AS_OF) PY=$(PY)
full-export:
	PTLAW_BUILD_DIR=$(abspath $(FULL)/build) $(PY) -m ptlaw export --as-of $(AS_OF) --dir $(abspath $(FULL_SNAPSHOT))
full-offline:
	mkdir -p $(FULL)
	rsync -a --delete --exclude /.git --exclude /data --exclude /build --exclude .lake --exclude __pycache__ ./ $(FULL)/
	cd $(FULL) && $(PY) -m ptlaw import --as-of $(AS_OF) --dir $(abspath $(FULL_SNAPSHOT)) $(if $(SNAPSHOT_URL),--url $(SNAPSHOT_URL))
	$(MAKE) full-pipeline FULL=$(FULL) AS_OF=$(AS_OF) PY=$(PY)
test:
	$(PY) -m unittest discover -s tests -t .
clean:
	rm -rf build .lake
