# Putting the demonstration online

One web service shows the screens, answers the API, carries news between the modules and runs
what is due (`backend/app/demo/host.py`, built by `deploy/demo/Dockerfile`, described for Render
in `render.yaml`). The company in it, its people, vendors, orders and prices paid are invented;
the Government of India price index is real. There is no reset button.

**Not for a real company.** The demonstration shows its passwords on the sign-in page. Anyone
with the address can sign in, change data and use the AI. Production settings refuse it.

## Free: Render and Vercel

1. **Render** (`render.yaml`): a free web service from `deploy/demo/Dockerfile`. While the image
   is built, a small PostgreSQL inside it is filled with the company (`fill.sh`), so every start
   shows the same data. New entries work, and are gone when the server restarts or sleeps
   (15 minutes without a visit). An open page keeps it awake. Waking takes about a minute; the
   page says so and waits.
2. **Vercel** (`frontend/vercel.json`): root directory `frontend`, preset *Other*. It serves the
   screens and passes `/api/` to Render, so the browser sees one address and the sign-in cookie
   works. If Render gives another address, change it in that file.

Set `GOXL_PUBLIC_BASE_URL` to the Vercel address so that links in messages open there.

## When entries must stay: a real database

Set the database, encryption and secret settings below on the same server, and it uses that
database instead. The uploaded
files need a disk too: `GOXL_STORAGE_LOCAL_DIR` on a mounted disk (a paid Render plan).

PostgreSQL where a role may be made with `BYPASSRLS` (Supabase allows it). A new, empty
database only. Run once as its administrator, with two long random passwords of your own:

```sql
CREATE ROLE goxl_owner LOGIN PASSWORD '…' BYPASSRLS;
CREATE ROLE goxl_app LOGIN PASSWORD '…' NOBYPASSRLS;
GRANT CREATE, CONNECT ON DATABASE postgres TO goxl_owner;
GRANT USAGE, CREATE ON SCHEMA public TO goxl_owner;
GRANT USAGE ON SCHEMA public TO goxl_app;
```

On Supabase also turn the Data API off (nothing here uses it), and use the *session pooler*
address, because the direct one needs IPv6.

### Settings

| Setting | What it is |
|---|---|
| `GOXL_DATABASE_URL` | `postgresql+psycopg://goxl_app…` |
| `GOXL_DATABASE_OWNER_URL` | `postgresql+psycopg://goxl_owner…` |
| `GOXL_DATA_ENCRYPTION_KEYS` | `d1:` and 32 random bytes in base64. Never change or lose it |
| `GOXL_SECRET_KEY` | a long random text |
| `GOXL_PUBLIC_BASE_URL` | the address of the site |
| `GOXL_AI_PROVIDER` | `none`, or `anthropic` once there is a key |
| `GOXL_ANTHROPIC_API_KEY`, `GOXL_AI_MODEL` | the key and the model's id |
| `GOXL_AI_MONTHLY_LIMIT_RUPEES` | the AI stops for the month at this amount (1000) |

The first start fills the database, which takes a minute or more; later starts change nothing.
If the first filling is stopped half-way it says so and refuses to go on: give it a new database.

## What AI does once there is a key

Answers typed questions from the records the person may see; explains the price forecast, the
purchase forecast, the CEO summary and a quotation comparison; suggests tender clauses, each
checked by a person. It never works out a figure and never decides. Reading quotation and
invoice files, and matching vendors, are not connected to it yet.

## Try it on one computer

```bash
cd backend && make db && GOXL_DEMO=true uv run python -m app.demo.host
```

Then open http://127.0.0.1:8000 (the local database has to be empty).
