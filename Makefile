Q ?= Analyze our sales data, identify the main reasons for the decline in revenue in the second half of 2025, and recommend actions.

.PHONY: install seed demo ask test serve benchmark graph docker cassette clean

install:   ; pip install -e ".[dev]"
seed:      ; ads seed
demo:      ; ADS_LLM_PROVIDER=replay ads ask "$(Q)"
ask:       ; ads ask "$(Q)"
test:      ; pytest -q
serve:     ; ads serve
benchmark: ; ads benchmark
graph:     ; ads graph
docker:    ; docker compose up --build
cassette:  ; python scripts/make_demo_cassette.py
clean:     ; rm -rf runs benchmarks/results .pytest_cache
