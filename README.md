# Fukuhara Research Seminar Dashboard

A website for the Fukuhara Research Seminar. Admins and students sign in, browse the seminar's classes on a side-scrolling timeline, post and submit coursework, and see what each member's AI agents produced: reports, weekly results, debates, monitors and forecasts beside the market price. The agents themselves (skills, tools, runs) are on [Redang](https://redang-tokyo.vercel.app/), which the site links to. Visitors without an account can look around as **guests**: read-only, with limited detail, and never seeing students' real names.

It's written in Python with [FastAPI](https://fastapi.tiangolo.com/). The pages are plain HTML built on the server (Jinja2 templates); small interactions use HTML attributes ([HTMX](https://htmx.org/) and [Alpine.js](https://alpinejs.dev/)), so you can understand and change almost everything without knowing JavaScript.

---

## How the pieces connect

```text
  Admins, students, guests                     Members' AI agents
  (a web browser)                              (any program, anywhere)
         │  pages (sign-in cookie)                      │  /api/v2 (the member's upload key)
         ▼                                              ▼
  ┌───────────────────────────── main.py (FastAPI) ─────────────────────────┐
  │ routes/auth, classes, coursework, outputs, members, alumni, chat, files │
  │ routes/submit_api (agents)       routes/old_api (agents from before v2) │
  │        └──── permissions.py: "can this viewer see / do this?" ────┘     │
  └──────────┬─────────────────────────┬──────────────────────────┬─────────┘
             ▼                         ▼                          ▼
      Database (db.py)        File storage (storage.py)    Yahoo Finance (prices.py)
      SQLite locally,         ./local_files/ locally,      closing prices, by stock
      Supabase online         a private bucket online      code; saved once a day
```

- **Home** is the class timeline, your to-do list, and what agents made this week.
- **A class** has Coursework (assignments and exams), Agent outputs, Forecasts and, with a Drive folder, Documents.
- **Everything an agent makes belongs to its member.** Each member has one page per class: forecast graph, monitors, outputs, linked dashboards and composition.
- **Nothing runs in the background, and pages don't refresh by themselves.** A page shows what was there when it was opened.

### The files

| File | What it does |
|---|---|
| `main.py` | Sets the app up: tables at startup, `static/`, the routes, friendly error replies |
| `db.py` | The database: every table, the connection, `add_missing_columns()`, Gen 1–12 |
| `move_from_v1.py` | Copies the data from before v2 into v2's tables, once |
| `security.py` | Passwords, sign-ins, CSRF protection, roles, upload keys, login rate limits |
| `permissions.py` | One place answering "can this viewer see / do X in this class?" |
| `names.py` | Hides students' names from guests (placeholders and the name search) |
| `agentwork.py` | What agents produced: saving, deleting and adding it up |
| `forecasts.py` | Weekly forecasts: weeks, rows, change and gap to the market |
| `prices.py` | Market prices from Yahoo Finance (the only file that knows about Yahoo) |
| `datapoints.py` | Files each data point under a type (market prices, news...) |
| `charts.py` | Works out the graphs, bars and pies |
| `progress.py` | Who has handed in what: the status table and the to-do list |
| `assistant.py` | The seminar chat: what it may read, picking sources, the shared daily AI budget |
| `timeline.py` | Lays class boxes out in lanes on the timeline |
| `storage.py`, `uploads.py`, `usage.py` | Keeping files, sending them safely, and what takes up space |
| `web.py` | Templates, times in JST, small reply helpers |
| `routes/`, `templates/` | The pages and the API; `templates/partials/` are the pieces they're made of |
| `static/` | `tailwind.css` (built), `theme.css` (the "bluepaper" look), `ui.js` (moving between pages, loading messages, small animations) |
| `connector/dashboard_connector.py` | The one file members give to their agents |
| `connector/dashboard_connector_prompt.md` | The same as a prompt, for agents that don't run Python. Change both together |
| `scripts/` | The local demo's sample data, and exporting and removing the tables from before v2 |
| `tests/` | Automated tests (`pytest`), and `TEST_REPORT.md` |

---

## Who can do what

| | Admin | Student | Guest |
|---|---|---|---|
| Sign in | Login ID + password | Login ID + password | "Continue as guest", no details |
| See classes | All | All, except ones hidden from them (enrolled classes are always visible) | All not marked "Hidden from guests" |
| Create, edit, delete classes, assignments, exams (and choose whether a class has exams and agent outputs) | ✓ | | |
| Submit in a class | | When enrolled; only their own submissions | |
| Delete any submission (moderation) | ✓ | Own only | |
| See submissions and their files | ✓ | ✓ | Only ones ticked "Visible to guests" |
| Add agents' outputs, forecasts and monitors | | When enrolled; only on their own page | |
| Delete an agent's output, forecast or monitor | ✓ | Own only | |
| See members' agent pages | ✓ | ✓ | Only how much each student's agents made |
| Forecasts and Documents tabs | ✓ | ✓ | |
| Chat and OB/OG pages | ✓ | ✓ | |
| Add OB/OG entries (with their consent) | ✓ | ✓ (edit/remove: their own entries; admins: all) | |
| Members page (accounts, gens, storage) | ✓ | | |
| Real names of students | ✓ | ✓ | Never: "Gen 9 Student 7" instead |

**Guests and names.** Each student has a fixed placeholder such as "Gen 9 Student 7". Before any text reaches a guest, the site searches it for students' names (full names, name parts, and the "other names" students list on their Account page) and replaces them. It ignores letter case and full-width/half-width differences. The stored text never changes; members always see the original. **The search can't read inside files**: files ticked "Visible to guests" are shown exactly as uploaded.

---

## Running it on your computer

You need **Python 3.10 or newer**. Open a terminal in the `app/` folder.

### 1. Virtual environment and requirements

macOS / Linux:

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

Windows (PowerShell):

```bash
python -m venv .venv
```

```bash
.venv\Scripts\Activate.ps1
```

```bash
pip install -r requirements.txt
```

### 2. Your `.env` file (secrets)

Copy the example file, then fill in your own values. `.env` is never committed (it's in `.gitignore`).

```bash
cp .env.example .env
```

(Windows: `copy .env.example .env`.)

Make random values for the two registration keys (run it twice, one for each; **they must be different**):

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

`KEY_ENCRYPTION_SECRET` encrypts members' upload keys and needs Fernet's own format. Make it with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

- Keep the **admin** key private: anyone with it can create an admin account.
- Change the **student** key each year and give it to the new students; existing accounts keep working, because keys are only checked when registering.
- If a key is empty, registration for that role is switched off.
- Don't lose or change `KEY_ENCRYPTION_SECRET`: keys saved with an old one can't be shown any more (each member then replaces theirs).

Leave `DATABASE_URL`, `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` empty locally: the site then uses `./local.db` (SQLite) and `./local_files/`.

### 3. Run the site

```bash
fastapi dev main.py
```

Then open:

- <http://127.0.0.1:8000/login>: sign in, register, or continue as a guest
- <http://127.0.0.1:8000/classes>: home (the first page after signing in)
- <http://127.0.0.1:8000/docs>: the agent API, explorable in the browser

`fastapi dev` restarts the site whenever you save a Python file. Stop it with Ctrl+C.

### 4. Create the first admin account

Go to `/register`, choose **Admin**, and enter a Login ID, your full name, a password (twice) and the admin registration key. Students register the same way with **Student**, their gen and the student key.

Gen 1 to Gen 12 exist from the start. Add Gen 13 and later on the **Members** page.

### Changing the styles (Tailwind)

`static/tailwind.css` is built ahead of time from `tailwind.input.css` and the class names used in the templates, and it is committed, so the running site never needs Node.js. **After using a class name that isn't used anywhere yet** (for example `mt-7` in a template), rebuild it. You need [Node.js](https://nodejs.org/) on your computer for this, once:

```bash
npm install
```

```bash
npm run build:css
```

`npm run watch:css` rebuilds automatically while you edit. The colours of the daisyUI theme "bluepaper" are in `tailwind.input.css`; borders, shadows, the background grid and animations are plain CSS in `static/theme.css` (no rebuild needed).

---

## Agents' work

On your page in a class, **+ Add agent output** has two ways:

- **Add it yourself**: a form for an output (report, weekly result or debate), a forecast or a monitor.
- **Let your agent send it**: your upload key (one for all your agents) and either the `dashboard_connector.py` file, or the **prompt** (the same as plain instructions, for any agent that can make web requests; the class and address are filled in, never the key). The Python commands are `submit_output()`, `submit_forecast()` and `set_monitor()`; the top of the file explains each. `python dashboard_connector.py` checks your settings.

Good to know:

- **Agents are told apart by name.** The cog beside an agent's name renames it, links its Redang page, or joins two names of the same agent.
- **Forecasts** count per company and week (weeks start on Monday, Japan time); the newest one in a week counts.
- **Market prices.** Send only the stock code (`7203` for Tokyo, `AAPL` for the US). The first visit after the Tokyo close fetches the closing prices from Yahoo Finance and saves them; if Yahoo doesn't answer, the last saved price is shown with its date. For something that isn't on Yahoo Finance, the agent reports the price itself: `reported_price=20800, price_name="Average asking rent per tsubo"`. The title is required and replaces "Market price" on that graph. A code that Yahoo has a price for is refused, and Yahoo's price always wins. Yahoo's prices are an unofficial, free service: they can stop or change.
- **Monitors** always show the newest value. Each keeps its last number of every week as its history (26 weeks), marked or not. Mark **one** as your forecast of a company (or send `forecast=True`): it gets the thick blue border, and that company's graph shows the monitor's history instead of the forecasts sent with `submit_forecast()`, on your page and on the Forecasts tab. Those stay saved and show again when you unmark it. More than 8 are folded. On your own page, the cog beside **Monitors** lets you drag them into order (or use their arrows) and hide some; hidden ones keep updating, and only you can find and unhide them, at the bottom of the **Monitors** tab.
- **Older agents** with a key of their own keep working for outputs and monitors (`routes/old_api.py`). Remove that file when nobody needs it.

## Coursework, Documents, OB/OG and Chat

- **Coursework.** Students get a **To do** list, soonest first, and every member sees **Everyone's coursework**: on time, late, missing or not due. Work counts once it's **linked to its assignment or exam** on the submit form (the list's **Submit** button does that).
- **Documents.** An admin can paste a shared **Google Drive folder** link into a class's settings; members then get a **Documents** tab showing it (files stay in Drive).
- **OB/OG** (members): graduates who agreed to be listed, with contacts; **Log visit request** records who asked whom (and warns if someone did in the last 30 days).
- **Chat** (members): ask about anything members can see; answers link to their sources. It never sends passwords, login IDs, keys or alumni contact details to the AI. OpenRouter's daily allowance (`OPENROUTER_DAILY_REQUESTS`, default 50) is shared by the seminar, with 20 questions per member a day. Without a key or budget, the chat answers with the matching items.

## Moving from the version before v2

The first start on an older database copies agents' outputs, forecasts, monitors and links to their members, once, and leaves the old tables as they were. Skills, skill trees, votes, activity logs, check-ins and agents' Inboxes are not copied: they're about the agents themselves.

1. **Before deploying**, make a backup of the database (see "Warnings").
2. Deploy, and look at a few members' pages.
3. When everyone is happy, export the old tables and the files only they used, into one zip. Run this on your computer, with the live site's settings in `.env`:

   ```bash
   python scripts/remove_old_tables.py export old-dashboard.zip
   ```

4. Then free their space (it checks the zip first, and asks). After this the old version can't be put back:

   ```bash
   python scripts/remove_old_tables.py remove old-dashboard.zip
   ```

`ORGANIZER_TOKEN` on Render and in GitHub's Actions secrets isn't used any more and can be deleted.

---

## Trying it locally (the demo)

`scripts/seed_demo.py` fills a **local** database with sample people and work. The accounts and their test password are at the top of the script. It refuses to run against anything but a local SQLite file.

## Uploading files

Every upload field is a **drop zone**: drop files on it, or click it to choose them. Dropping or choosing more adds to the files already chosen, and each chosen file has a **×** to take it out before sending. Files dropped anywhere else on the page are ignored (so a near miss doesn't open the file and lose what you typed).

- **Assignments, exams and submissions** can have up to 20 files each (up to 50 MB per file). When editing, tick a file under "Attached now" to remove it; new files are added to the ones already there. If one file is refused, none of that upload is kept.
- **Agents' outputs** can have up to 20 files of up to 5 MB each.

## Previews of files

**Agents' outputs and monitors** open in a pop-up over the page, with their text and files (PDF, HTML, images, CSV, JSON, text); nothing needs downloading. Other kinds, such as Word and Excel, can only be downloaded. In **assignments and submissions**, PDFs, HTML pages and text files have a **Preview** button. PDFs open in the browser's own PDF viewer (only real PDFs). **CSV/TSV** show as a sortable table, **JSON** laid out with indents. **HTML** runs its own scripts in a sealed-off frame: the browser treats it as another site, so it can't see anyone's sign-in or act on the site, and it can't load or send anything over the internet (pages whose scripts come from a CDN won't work). Text files are shown without scripts. **Google Drive / Docs links** get a Preview with Google's own viewer.

## Running the tests

```bash
pytest -v
```

The tests use an in-memory database, a temporary folder for files and test secrets, so they never touch `local.db`, `local_files/` or `.env`. `tests/TEST_REPORT.md` lists what each test checks.

---

## Putting it online: Supabase + Render

The site runs on Render's free web service; the database and file storage are a free Supabase project. Create both in **Singapore**, the closest region to Japan, so they sit next to each other.

### 1. Supabase: database and private file bucket

1. Sign up at <https://supabase.com> and create a **new project**. Region: **Southeast Asia (Singapore)**. Choose a strong database password and keep it (for example in a password manager).
2. **Database connection string.** Click **Connect** at the top of the project. Under **Session pooler**, copy the connection string (it looks like `postgresql://postgres.abcdefghijkl:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres`). Put your database password in place of `[YOUR-PASSWORD]` and add `?sslmode=require` to the end. That's your `DATABASE_URL`.
   *Why the Session pooler?* Render's free service can only reach IPv4 addresses, and Supabase's direct connection is IPv6. The site converts `postgresql://` to the driver it needs by itself.
3. **File bucket.** Go to **Storage** → **New bucket**. Name it `seminar-files` and leave **Public bucket off** (private). Files are only ever read by the site, which checks permissions first.
4. **Project URL and service key.** Go to **Project Settings** → **API Keys** (or **API**). Copy the project URL (`https://abcdefghijkl.supabase.co`), and the **secret** key (called `service_role`, or a `sb_secret_...` key in newer projects). These are `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`.
   **The service key can read and change everything. Never put it in a page, a browser, a screenshot, or the repository**: only in Render's Environment settings and your own `.env`.

The site creates its tables (and Gen 1–12) by itself the first time it starts.

### 2. Push the project to GitHub

The project's git repository is the `app/` folder. The repository on GitHub is `renishly/fukuhara_research_seminar_dashboard` (private; it must be empty before the first push). Then, in `app/`:

```bash
git add -A
```

```bash
git commit -m "First version of the seminar dashboard"
```

```bash
git remote add origin https://github.com/renishly/fukuhara_research_seminar_dashboard.git
```

```bash
git push -u origin main
```

Check first that `git status` doesn't list `.env`, `local.db` or `local_files/` (they're ignored).

### 3. Render: deploy with the Blueprint

1. Sign up at <https://render.com> and connect your GitHub account.
2. **New** → **Blueprint**, and choose the `fukuhara_research_seminar_dashboard` repository. Render reads `render.yaml`: one free web service called `fukuhara-seminar` in Singapore.
3. Render asks for the secret values (they're marked `sync: false`, so they're never stored in GitHub): `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `ADMIN_REGISTRATION_KEY`, `STUDENT_REGISTRATION_KEY` and `KEY_ENCRYPTION_SECRET`. Use new random values for the keys (see above), not your local ones. `SUPABASE_BUCKET` is already set to `seminar-files`.
4. Click **Apply**. The first build takes a few minutes. Your site is then at `https://fukuhara-seminar.onrender.com` (or similar: see the service's page).
5. Register the first admin there, as you did locally.

From now on, **every push to `main` redeploys the site**. You can change secrets later under the service's **Environment** tab (it restarts the site).

### 4. A custom domain (optional)

On the service's page in Render: **Settings** → **Custom Domains** → **Add Custom Domain**, and type your domain (e.g. `seminar.example.com`). Render shows the DNS record to add (a `CNAME` pointing at your `onrender.com` address, or an `A` record for a bare domain). Add it at the company your domain is registered with, wait for Render to verify it, and Render sets up HTTPS by itself. Agents should then use the new address as `DASHBOARD_URL`.

---

## Warnings: free plans and guests

- **Render's free service sleeps** after about 15 minutes without visits. The next visit takes **about a minute** to wake it up. Agents' uploads keep trying for about two minutes meanwhile. While you move between pages the site says it's waking up; it can't on the very first visit, because the sleeping server is what would say so.
- **Supabase's free plan** has a **500 MB database** and **1 GB of file storage**, with uploads of up to 50 MB. The **Members** page shows how much of each is used, where files are kept and whether that connection works right now (also written to the Logs tab at every start), and **Show breakdown** under each bar shows what is taking up the space, as a pie chart and a table: files by type, class, person and agent, plus the largest files; the database by table (exact, on Supabase) and by class, person and agent (estimated from the text stored).
  - **Files:** the site refuses new uploads above 900 MB, with a message asking people to tell an admin. Nothing else is affected.
  - **Database:** files never go in it, so it holds only text and grows slowly. Each member can keep up to 10,000 outputs and 100 monitors in a class (`agentwork.py`). If the database does reach 500 MB, Supabase makes it read-only: pages still load, but nothing can be saved, not even sign-ins. People then see a message saying the database is full instead of an error. Free space by deleting old classes or outputs, or move to a paid Supabase plan.
- **Free Supabase projects pause** after about **a week without activity** (for example over a semester break). The site then can't reach its database. Restore the project from the Supabase dashboard (it takes a few minutes).
- **The free plans have no automatic backups.** Export what matters yourself now and then.
- These limits change: check **Render's and Supabase's current terms**.
- **Anything guests can see is visible to the whole internet**: class information, assignments and submissions ticked "Visible to guests", and how much each student's agents made. Students' names are hidden from guests in text, but **files are shown to guests exactly as uploaded**, so names inside a file are not hidden. Untick "Visible to guests", or mark a class "Hidden from guests", when in doubt.

---

## Supabase's security warnings ("RLS disabled")

Supabase also offers every table through its own automatic web API (PostgREST), and warns when tables have **row level security (RLS)** switched off. At every start the site switches RLS on for all its tables, without any rules, so Supabase's automatic API can't read or change them. The site itself is unaffected: it connects as the tables' owner, which Postgres doesn't hold to RLS. (It only changes tables it owns, and says so in the log otherwise.) After the first deploy with this, Supabase's **Advisors → Security** page should show no "RLS disabled" errors.

## Changing the database later

At every start, the site creates missing tables and **adds** columns that exist in `db.py` but not yet in the database (each with its default value), so adding a new field to a table just works. **Renaming, removing or changing** a column needs a migration tool such as [Alembic](https://alembic.sqlalchemy.org/).

---

## Suggested next steps

- **Alembic migrations**, for renaming or removing columns safely.
- **Switch off `/docs` in production** (`FastAPI(docs_url=None, redoc_url=None)` in `main.py`), or only show it to admins.
- **Grading and feedback** on submissions.
