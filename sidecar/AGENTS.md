# sidecar/ — Python 3.12+ FastAPI

## Commands
- Full suite: `.venv/Scripts/python.exe -m pytest sidecar/tests -q`
- Single module: `.venv/Scripts/python.exe -m pytest sidecar/tests/test_runner.py -q`

## Rules
- All HTTP handlers are thin. Business logic lives in `scraper/`, `summarizer/`, `exporter/`, or `jobs/`.
- SQL goes through `db/repository.py`. Never open a raw `sqlite3` connection in a router.
- Async by default. Blocking calls use `asyncio.to_thread`.
- Pydantic v2 models for every request/response. Import from `contracts.entities`.
- Tests never hit the network and never launch a real browser. Mock `scraper.http.fetch_html` and the Playwright context.
- stdout is reserved for the handshake line. Use `logging` to stderr.
