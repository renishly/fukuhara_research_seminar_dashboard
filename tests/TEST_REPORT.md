# Test report

Fukuhara Research Seminar Dashboard, v2. Produced on 2026-12-27.

**204 passed, 0 failed.**

The tests use an in-memory SQLite database, a temporary folder for files, and test values for every secret (`tests/conftest.py`). They never touch `local.db`, `local_files/` or `.env`, and never ask Yahoo Finance or OpenRouter anything.

## `test_agent_work.py` (33 passed)

What AI agents produced: members' pages, the add form, the upload API and connector, monitors, agent settings, links, and the older connector's keys.

- One key per member shown again and replaced
- The key is never stored as it is
- Without a valid key nothing is accepted
- An output lands on its members page
- The class can be left out only when its clear
- Bad uploads are refused with a reason and leave nothing
- A monitor is always the newest
- Marking a monitor shows its whole history in place of the forecasts
- Every monitor keeps its history marked or not
- Only one monitor is the forecast
- What the agent said that week stays beside the monitor
- A stock code added later keeps one graph
- An agents own price needs a title and no yahoo price
- A monitor can report its own price too
- The prompt version is filled in and matches the api
- What cannot be the forecast
- A monitors old file goes when its replaced
- The connector file works against the api
- Older agents keep sending
- Old and new keys are not mixed up
- A long list shows the newest first and all on request
- A member orders and hides their own monitors
- Outputs and monitors open in a popup
- Adding each kind by hand
- A refused form keeps what was typed
- Only the member adds to their page
- Who can delete
- Your own page says you
- Pages of people outside the class are not found
- A hidden class hides its agents work
- What agents send is shown as text
- Naming linking and joining agents
- Linked dashboards

## `test_alumni.py` (5 passed)

The OB/OG directory (Kenichi): members only, consent required, a visit log.

- Members add and see guests never
- Consent and a way to reach them are required
- Only the adder or an admin changes an entry
- Visit requests are logged and flagged to the next member
- Search and industry filter

## `test_auth.py` (38 passed)

Accounts: gens, registration, login, sessions, CSRF, rate limits, account page.

- Gens 1 to 12 exist before anyone registers
- Register page lists gens newest first
- Database url scheme is converted
- Add missing columns adds new fields with their defaults
- Passwords are stored as salted scrypt hashes
- Student and admin register with their own keys
- Wrong or missing key is refused
- Unset key switches registration off
- Identical keys are refused
- Student must choose a gen
- Login id rules and duplicates in any case
- Password rules
- Login needs no key and uses the login id
- Home is the timeline with my to do and this weeks agent outputs
- The sign in form gets its answer without leaving the page
- Login failure never says which part was wrong
- Signed out browser goes to login and comes back
- Root goes to classes when signed in
- Pages are never stored by browsers
- Cookie is httponly and lax
- Logout ends only this device
- Sign out all devices
- Expired sign in no longer works
- Guest visit lasts one day
- Password change signs other devices out
- Rate limit after ten failures
- Wrong registration keys count towards the rate limit
- Post without csrf token gets 403
- Csrf token in a plain form field works
- Account page is for members only
- Other names are limited to ten
- Full database gives a friendly page and toast
- Unexpected errors get a plain message
- Agent api errors are 503 so the connector retries
- Row level security is switched on for owned tables only
- Row level security does nothing on sqlite
- Pages and stylesheets are compressed and cached
- Downloads are not compressed again

## `test_chat.py` (6 passed)

The seminar chat (assistant.py): answers from the dashboard with links, a shared daily AI budget, and nothing private sent to the AI.

- Members only and the buttons sit in the middle
- Answers cite and link their sources
- Nothing private is sent
- A used up budget falls back to search
- Without a key it still answers with links
- Clearing hides the conversation but keeps the count

## `test_classes.py` (27 passed)

Classes: who can see them, who can manage them, the timeline and the class page.

- Class visibility for every kind of viewer
- Gen enrolment includes students who register later
- Hidden class looks like a missing one
- Only admins create edit and delete classes
- Class form checks its fields
- Automatic label when there is no title
- Class page shows info tabs and enrolment summary
- Overlapping classes never share a lane
- Three or more overlapping classes add lanes
- Non overlapping classes reuse lanes
- Timeline boxes never overlap at any zoom
- Timeline reaches back to the oldest class and three years forward
- A tick on every friday on its exact date
- Timeline page and zoom
- Enrolled and ended badges on the timeline
- Times are shown in jst
- Relative times
- Html in class text is escaped
- Classes have the tabs ticked at creation
- Switched off tabs and their pages are not found
- Switching a tab off hides its data and on brings it back
- The class form has the tabs ticked by default
- Existing classes get all the tabs
- Hidden exam submissions dont mark the class as new
- Old tab addresses still open
- My page button is for students in the class
- Documents tab shows the class drive folder to members

## `test_coursework.py` (49 passed)

Assignments, exams, submissions, the history pages, and file storage.

- Only admins post edit and delete tasks
- Assignments and exams are kept apart
- Task needs title due time and content
- Task with a file keeps exactly one kind of content
- Due indicator
- Guests and empty classes get a plain list
- Nothing on the pages asks again by itself
- Enrolled student submits and it appears everywhere
- Only enrolled students can submit
- Only the owner edits or deletes a submission
- Admins can delete any submission
- Link only to a task of the same class and kind
- Submission without a task is fine
- Submission content is text or file
- Late badge
- Dropdown lists five recent tasks then older
- File download headers
- Images may show inline
- Files are kept in file storage not the database
- Deleting a submission deletes its file
- File size limit
- Uploads stop when storage is nearly full
- File permissions
- A submission can have several files
- Editing removes ticked files and adds new ones
- Tasks can have several files too
- One refused file stores none of them
- At most 20 files
- Old single files move to attachments
- Guests cannot download attached files unless ticked
- Text content is shown as plain text
- Deleting a class deletes its files
- Deleting a task keeps its submissions
- Due time is entered and shown in jst
- New submission marks the class until its page is opened
- New members only see marks for submissions after they registered
- Guests get no notification marks
- Supabase keys are sent the way each kind needs
- Files go to supabase storage and back
- Supabase refusals are explained
- Storage check warns about render without supabase
- A missing file gives a clear message
- Pdfs html and text can be previewed
- A fake pdf is not previewed
- Previews follow download permissions
- Csv shows as a table and json laid out
- Overview marks on time late missing and not due
- Todo lists my tasks by deadline with submit here
- Exams and assignments share a page and can be told apart

## `test_forecasts.py` (17 passed)

Forecasts week by week, market prices by stock code, and data points.

- Weeks change on monday in japan
- Reading values
- Reading a monitors amount
- A row compares with last week and todays market
- A row without this weeks forecast has no change or gap
- Old forecasts drop out of the table
- What isnt on yahoo uses the agents own price and title
- Yahoos price always wins
- Other currencies are not compared
- Pages with forecasts
- Stock codes
- Prices are fetched once per close
- When the market closes
- If yahoo is down the last price stays
- Reading yahoos answer
- Bars and pies
- Data points are filed by type

## `test_guests.py` (12 passed)

Guests: limited, read-only viewing, and never a student's real name (Addendum 1).

- Placeholders are fixed and never reused
- Name search catches parts case widths and other names
- Members always see the original text
- Guests never see a real name or login id anywhere
- Unticked items do not exist for guests
- Ticked submissions are shown in full
- Ticked submission linked to a hidden task shows no link
- Class hidden from guests hides everything in it
- Guests see amounts but never open what agents made
- Visible to guests checkbox warns about files
- Guests are refused on every upload edit and control route
- Guests never see the members page or login ids

## `test_members.py` (11 passed)

The Members page (admins).

- Members page groups accounts and shows storage
- Admin changes name and gen
- Reset password shows it once and signs the member out
- Delete account needs the admin password and removes their data
- Admins cannot delete themselves
- Add the next gen
- Members page shows the database size
- File storage breakdown by type class person agent and largest
- Pie gives six colours then other
- Database breakdown estimates by class person and agent
- Breakdowns are for admins only

## `test_move_from_v1.py` (5 passed)

Moving to v2 on a copy of an older database, and retiring the old tables later.

- Everything agents made moves to its member
- It moves once and leaves the old tables alone
- If moving fails nothing is half done
- Exporting and removing the old tables
- A new database has nothing to move

## `test_speed.py` (1 passed)

Pages stay cheap: few database lookups however much there is, and nothing written when someone only looks (but the time they saw a class).

- Pages need few lookups and write nothing

## Not covered

- Moving the data on a real Postgres (Supabase) database: only tried on SQLite copies.
- Yahoo Finance from Render's servers: only tried from a computer in Japan.
- How the pages look and move: checked by hand in a browser.
