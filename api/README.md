# InternshipWatch API (Phase 3 skeleton)

This folder is the **backend skeleton for the hosted InternshipWatch service**
described in [`PHASE3_PLAN.md`](../PHASE3_PLAN.md). The finished service will let
users sign up, manage their companies and keywords through a web dashboard, and
receive alerts without running anything themselves.

Right now it is only a skeleton:

| Route | Status |
|---|---|
| `GET /health` | ✅ Returns `{"status": "ok", "version": "0.1.0"}` |
| `POST /companies` | 🚧 Stub: returns `501 Not Implemented` |
| `GET /companies` | 🚧 Stub: returns `501` |
| `DELETE /companies/{id}` | 🚧 Stub: returns `501` |
| `POST /keywords` | 🚧 Stub: returns `501` |
| `GET /keywords` | 🚧 Stub: returns `501` |

Request bodies are already validated. For example, `POST /keywords` with an
empty body returns `422`.

**Supabase is not wired up yet**, so no credentials or environment variables
are needed. When it is, the Supabase URL and keys will come from environment
variables, never from the code.

## Run it

From the **project root** (not from inside `api/`):

```bash
python3 -m venv .venv            # if you don't have one yet
source .venv/bin/activate
pip install -r api/requirements.txt
uvicorn api.main:app --reload
```

Then open:

- http://127.0.0.1:8000/health for the health check
- http://127.0.0.1:8000/docs for interactive API docs (Swagger UI)

## Tests

```bash
python -m pytest tests/unit/test_api.py -v
```

These tests are skipped automatically if the API dependencies aren't installed.

## Next steps

See milestone 1 in [`PHASE3_PLAN.md`](../PHASE3_PLAN.md#phase-3-milestones):

- Supabase auth (verify the user's JWT on each request)
- `/companies` and `/keywords` CRUD against Supabase Postgres, with row-level security
- Use `monitor/detector.py` to fill in each company's `platform` when it's added
