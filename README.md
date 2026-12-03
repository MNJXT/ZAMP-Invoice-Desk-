# Invoice Desk

An accounts-payable invoice checker. Upload a vendor invoice (PDF, digital or scanned) and
watch it go through eight stages on screen. It ends with **Approved**, **Needs review** or
**Rejected**, plus the reason, who owns the next step and what to do. Every run is kept, and
the dashboard lists the newest 200.

**The AI only reads. Plain rules decide.** Claude turns the PDF into fields (vendor, invoice
and PO numbers, dates, line items, totals). Everything after that is ordinary Python rules
checking those fields against the approved vendor list, the open purchase orders and the
payment ledger. Every sentence on the decision card is written in the rule that fired, never by
the AI. A sentence may quote text printed on the document (the vendor's name, a line
description), but that text can't change the outcome.

Built for the Zamp AI Solutions Analyst case study (problem statement 1: AP invoice processing).
The reasoning behind each choice is in [DECISIONS.md](DECISIONS.md).

## 60-second tour

- **Run** (`/`): drop a PDF or press **Run** on a sample. The eight stages appear one by one
  with their real durations; the read stage is marked **AI** (**Parser** when the text parser
  reads instead), the others **Rules**. Click a stage to see what it found (the fields read,
  the checks, the PO lines, the side-by-side duplicate table). The decision card shows the outcome, the amount, the owner and the next
  step. A held invoice can be approved or rejected with a note.
- **Dashboard** (`/dashboard`): totals, filters and the past runs, newest first (up to 200).
  The totals count only the runs since the last **Reset demo data**; older runs stay in the
  list, tagged "Before reset". The filter chips count every run kept, "Before reset"
  rows included (past 200 runs, that is more than the list shows). Click a row to replay that run's stages.
- **Data** (`/data`): the approved vendors, the purchase orders with billed and remaining
  amounts, and the ledger of posted invoices. **Reset demo data** puts the POs and the ledger
  back to the start (run history is kept).
- **How it works** (`/how`): the stages, the payment policy, what is left out and how it is built.

Run the seven demo samples in order: one clean invoice (run twice: the second is a duplicate)
and three look-alike pairs that end differently. They are explained in DECISIONS.md.

## Run it locally

Needs Python 3.12. From the `invoice-desk` folder:

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Linux or macOS (bash or zsh):

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000. Without an API key the app uses a built-in text parser instead
of Claude. It reads every digital sample, but not the scanned one (a scan has no text layer).

**The scanned sample needs Claude.** Without a key, the Merrow scan
(`scan_20261126_093214.pdf`) is held as `read_incomplete` ("The reader couldn't find the
vendor name, invoice number, total and line items. The file is a scanned image with no text
layer."), not as the second October bill it is.

To use Claude for reading, set your key before starting the server:

```powershell
$env:ANTHROPIC_API_KEY = "sk-ant-..."
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
.venv/bin/python -m uvicorn app.main:app --port 8000
```

The chip at the top right says which reader is active:

- "AI reader: Claude Opus 5.5": Claude reads (a key is set, or `READER=ai`; with `READER=ai`
  and no key, every read fails and is held with "No AI key is configured").
- "Text parser — no AI key": no key is set.
- "Text parser — AI reader turned off": a key is set, but `READER=text`.

Other commands:

```powershell
.venv\Scripts\python -m pytest -q             # all tests, no API key needed
.venv\Scripts\python tools\make_samples.py    # rebuild samples\*.pdf
```

```bash
.venv/bin/python -m pytest -q                 # all tests, no API key needed
.venv/bin/python tools/make_samples.py        # rebuild samples/*.pdf
```

`make_samples.py` writes the same bytes every time on one machine; the scan can come out
slightly different on another operating system.

The database is a SQLite file in `data/` (created on first start). Delete `data/` to start
completely fresh: an empty run list, and run numbers from #1 again.

Mock mode: add `?mock=1` to any page address to see the UI with fake data (for checking
layouts only). The pages make no API calls for their data, but the "View PDF" links still go
to the server.

## Settings (environment variables)

All optional.

| Variable | Default | What it does |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Your Claude API key. Without it, the text parser reads the PDFs. |
| `READER` | `auto` | `auto` (Claude if a key is set), `ai` or `text`. |
| `AI_MODEL` | `claude-opus-5-5` | The Claude model that reads the PDFs. |
| `AI_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max`. Anything else falls back to `medium`. |
| `DATABASE_URL` | `sqlite:///./data/invoice_desk.db` | A Postgres URL (`postgres://…` or `postgresql://…`) keeps history on a server. |
| `MAX_UPLOAD_MB` | `10` | Largest upload accepted. |
| `MAX_PAGES` | `10` | Longest PDF accepted. |
| `AI_READS_PER_HOUR` | `60` | Cap on Claude reads per hour, to protect the API key. Over it, a run is held as "AI reader hourly limit reached". |
| `DEMO_READONLY` | off | On (`1`, `true`, `yes` or `on`): uploads and review decisions are refused with a message (403), and the pages say so. The sample invoices still run, every page can be viewed, and **Reset demo data** stays available (it only restores the opening ledger and keeps the run history, so a public demo can always be put back). Use it on a public link; `render.yaml` turns it on. Off: `0`, `false`, `no`, `off` or unset. Any other value is treated as on, with a warning in the log. |
| `ADMIN_TOKEN` | none | Only with `DEMO_READONLY` on: a request with the header `X-Admin-Token` set to this value can still upload and review. The browser pages never send it, so use it from the command line (see below). ASCII only: a value with other characters is ignored, with a warning in the log. On its own it changes nothing. |
| `PORT` | `8000` | Port in the Docker image (Render sets it). |

## Deploy: Render (free) with a Neon Postgres database (free)

A free Render instance loses its disk whenever it restarts or goes to sleep, so the SQLite
file would vanish. Neon gives a free Postgres database that keeps the run history.

1. **Put the project in its own Git repository.** `render.yaml` must be at the repository
   root, so push the `invoice-desk` folder itself (not its parent). Commit `samples/*.pdf`:
   the Docker image copies them. `.gitignore` already leaves out `.venv/` and `data/`.
2. **Create the database.** Sign in at neon.tech, create a project (pick a US region), and
   copy the connection string from the dashboard. It looks like
   `postgresql://user:password@ep-....neon.tech/neondb?sslmode=require`. The app adds the
   driver name itself; paste the string as it is.
3. **Create the web service.** At dashboard.render.com choose **New → Blueprint**, connect the
   repository and confirm. Render reads `render.yaml` (one free Docker web service, health
   check `/api/config`, `DEMO_READONLY=1`) and asks for the secret values:
   - `ANTHROPIC_API_KEY`: your key.
   - `DATABASE_URL`: the Neon connection string.
   - `ADMIN_TOKEN` (optional): a long random string of your own; it lets you upload and review
     from the command line with an `X-Admin-Token` header while the link is read-only.
4. **Deploy and check.** The first build takes a few minutes. Open the service URL: the chip
   should say "AI reader: Claude Opus 5.5". Run the scanned Merrow sample once; its read stage
   details show the model and token counts. The tables are created and the opening ledger is
   seeded on the first start.
5. **Before a demo, press Reset demo data** on the Data page. The dashboard totals then start
   again from zero; older runs stay in the list, tagged "Before reset" (the filter chips still
   count them). Run numbers keep counting, so the duplicate's headline names a later run than
   #1. For an empty run list and run numbers from #1, use a fresh database instead (a new Neon
   database or branch, or delete `data/` locally).
6. **The public link is read-only.** `render.yaml` sets `DEMO_READONLY=1`. Set it to `0` in the
   service's environment on Render for the recording, and back to `1` after: with it on, nobody
   can upload, approve or reject, but anyone (you included) can press **Reset demo data**, no
   token needed. `ADMIN_TOKEN` is for uploads and reviews from the command line, for example:
   `curl -X POST -H "X-Admin-Token: <token>" -F file=@invoice.pdf https://<your-app>.onrender.com/api/runs`.

### Keeping the free instance awake

Free Render instances go to sleep after about 15 minutes without traffic, and the next visit
waits roughly a minute while it wakes up. (Check Render's current free-tier page; the details
change.) Two options:

- **Wake it by hand:** open the URL a few minutes before anyone looks at it. Enough for a
  recorded demo or an interview.
- **Keep it awake while it is being reviewed:** point a free uptime monitor (for example
  UptimeRobot or cron-job.org) at `https://<your-app>.onrender.com/api/config` every 10
  minutes. Free instance hours are limited per month, so turn the monitor off after the
  review window.

Neon's free database also pauses when idle and wakes on the first query (well under a
second). The app tests each pooled connection before using it (`pool_pre_ping`) and replaces a
dead one; there is no retry if the very first connection fails.

## Cost and safety

- **Set a spend limit on the API key.** In the Claude Console, put the key in its own
  workspace and set a monthly spend limit for that workspace. The app also caps reads at
  `AI_READS_PER_HOUR` (60), but that cap lives in memory and resets when the server restarts.
- **What a read costs:** usually one Claude call per run. (If the account can't use the
  server-side fallback, the request is sent once more without it, and the SDK retries a busy or
  failed call once.) A one-page invoice is a few thousand input tokens and a couple of thousand
  output tokens, so expect (ESTIMATED, not yet measured) a few cents to about ten cents per
  read at Claude Opus 5.5 prices. The read stage shows the real token counts for every run;
  check the first few and adjust the spend limit.
- **Don't upload real invoices to the public demo.** There is no login. Without
  `DEMO_READONLY`, anyone with the link can upload and approve held invoices. With it on (the
  deployed blueprint turns it on), uploads and review decisions are refused, but **Reset demo
  data** still works for anyone (it restores only the opening ledger and keeps the history), and
  running any sample still calls Claude, one read per run (the hourly cap still applies). Either way, `/api/runs` lists the runs' numbers and
  file names, so any uploaded PDF can be opened by anyone with the link. Uploaded files are sent
  to Anthropic's API to be read. FastAPI's `/docs`, `/redoc` and `/openapi.json` pages are
  turned off.
- Requests are size-limited while they arrive (10 MB uploads, 64 KB for everything else),
  at most two invoices are processed at once, and a PDF whose page content would unpack to an
  enormous size is refused before the text extractor sees it (images and embedded forms inside
  a page are not covered by that check).

## Project layout

```
app/config.py      settings from environment variables
app/pdfinfo.py     opens the PDF: pages, text layer or scan, fingerprint
app/reader.py      Claude reader (structured JSON) and the text-parser fallback
app/checks.py      every rule; returns stage results and the decision
app/db.py          tables, first-start seeding, reset, runs and the ledger
app/pipeline.py    runs the eight stages in a background worker, saves progress
app/main.py        HTTP API and page routes
app/seed.py        vendors, purchase orders, opening ledger, tolerance (fixed demo data)
app/sample_data.py what each sample PDF says, and the expected outcome (fixed demo data)
static/            the web pages (plain HTML, CSS and JavaScript, no build step)
tools/make_samples.py   renders samples/*.pdf
tests/             rule, parser, server and page tests, and end-to-end API tests
```
