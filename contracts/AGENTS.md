# contracts/ — FROZEN

Schemas here are the contract between the Tauri shell, the sidecar, and the frontend.

## Additive changes only
- New optional fields, new models, new endpoints. Never change or remove an existing field, enum value, or operationId.
- Apply every change to `entities.py`, `entities.ts`, and `api-v1.yaml` in the SAME commit.
- Run `pytest sidecar/tests/test_contracts.py -q` if it exists; otherwise verify YAML parses and schema names match `entities.py`.
- Commit with scope `contracts`: `feat(contracts): add ExportFileResponse model`.

## Never
- Never edit `schema.sql` after the baseline commit. Use a migration if a table must change.
- Never add a chapter-level error code outside the frozen 4.
- Never rename an existing endpoint.
