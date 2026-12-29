# AGENTS.md

Guidance for coding agents (Claude Code and others) working on Church Copy Review. Read this before
changing anything. `README.md` is the user-facing guide; this file is how the code works and how to change
it safely.

## What this is

A Claude plugin that checks a church's publications (Word, PDF, PowerPoint, text, JPEG/PNG) against its own
house style: style guide rules, a five-part rubric, its voice, brand and facts. The comms team gets a review
copy with every finding as a Word comment or PDF note; reviewers' replies tune the rules. Sender feedback is
only ever a draft: in Outlook mode a reply draft in the original thread, otherwise text the reviewer can
paste. A person sends anything that goes out. Every document ends with a person. The goal is less reviewer
effort, not fewer reviews.

This folder is the plugin's source. `church-copy-review/` at the repository root is built from it and is
what the marketplace serves. A church's own house style and real publications never go in this public
repository: they live in the church's review folder, and any church-specific tests live with the church.

## Owner's constraints (don't propose around these)

- No AWS or paid hosting, no Power Automate, no new accounts, no admin sessions, no new process for staff.
- Claude-native: plugin skills + a local MCP engine in Cowork (Claude Desktop). Files live in a review
  folder, usually a synced OneDrive folder limited to the reviewers.
- Install must be turnkey for non-technical people: install from the marketplace, select the review folder,
  say "set up copy review". Never add a terminal step for file and folder review.
- **The plugin never sends email.** Outlook intake is optional and separate: a dedicated review mailbox, a
  delegated Graph token from an admin-approved local credential helper, reply drafts only. A person sends
  from Outlook; `outlook_delivery` confirms the exact draft reached Sent Items. Scheduled runs only draft.
- **Church-agnostic:** nothing about any one church in the engine, launcher, skills or starter house
  style, and nothing about a real church anywhere in this repository, tests included. Test data uses a
  made-up church (Maple Grove Church, maplegrovechurch.com). The samples that ship to churches use the reserved
  maplegrovechurch.example, which can never belong to a real church.
- Build working code; don't add ceremony, review boards or process documents.
- Keep the owner's language plain and short in anything user-facing (skills' reports, emails, README).

## Layout

```
engine/server.py           MCP server (mcp 2.x, stdio). PEP 723 header pins every dependency; server.py.lock
                           locks the rest. Every tool goes through _safe() so errors come back as
                           {status: error | retry | engine_unavailable}, never a crash.
engine/copyreview/
  config.py                finds and loads the house style (see "House style" below)
  parse.py                 DOCX (+ headers/footers, fonts, colours, image dpi) / PDF (+ print info) / PPTX /
                           TXT, MD / image -> segments {id, page, section, kind, text, origin, ...}; QR codes;
                           AskSender for formats it can't read; transcription_differences
  pictures.py              words inside pictures in DOCX, PPTX and PDF: finds them, hands them to Claude to read,
                           adds the words as segments with origin "image"; also takes the words of charts and
                           SmartArt straight from the file (origin "text", `picture_kind`)
  checks.py                Vale + Python checks (times, dates, Bible refs, colours, layout, ...);
                           verify_publication_links runs the one bounded link/QR pass
  public_links.py          the link policy and HEAD probe: public addresses only, no cookies, no queries
                           (except a YouTube video ID), redirects re-checked, 5 s per link, 20 links;
                           fetch() is the website check's bounded GET under the same policy
  website.py               website check: the church's own pages (profile references, else website) and
                           same-site pages/PDFs they link to (30, one level), checked like a piece; facts
                           compared with facts.yaml; Review/Website check.html
  outlook.py               Outlook intake: verify the bound mailbox, import messages and attachments, review,
                           create one reply draft per item, confirm Sent Items; local receipt ledger
  outlook_settings.py      reads and validates the local outlook-connection.json (never a token)
  published.py             facts (SRC-1), privacy (PRV-1), dates in time (DAT-3/4), QR (QR-1/2), print (PRN-1..4),
                           Word text colours (CLR-1)
  bible.py                 Bible reference parsing, the SCR rules, and SCR-12 wording (KJV/ASV/WEB offline)
  gate.py                  merge findings, severity caps, routing, scorecard, sender email wording
  review_copy.py           write Word comments / PDF notes; read reviewer replies; build the change list
  state.py                 records: shared log/stats/findings in OneDrive, working files in a local folder
  core.py                  the tool operations (prepare, finish, change_list, add_case, house_style, ...)
  tracker.py               the review log (activity.jsonl, Review log.csv) and Review dashboard.html
  unattended.py            what a scheduled run should do now (folder_check), tries, and notes for the team
  tuning.py                rule suggestions, the team's rule decisions (rules.yaml edits), facts, weekly report
  setup.py                 setup_check health check
engine/data/               engine reference data that isn't a style choice (Bible book names)
                           and samples/, the made-up pieces setup reviews (built by tests/fixtures/build_fixtures.py)
launcher/launch.js         Node launcher Claude Desktop runs (built-in Node). Downloads pinned uv and Vale
                           (SHA-256 in pins.json), starts the engine with uv, answers the MCP handshake from
                           tools.json while the engine warms up, then relays stdio.
profiles/starter/          the starter house style: ships inside the engine; setup copies it into a review folder
skills/                    setup, review (+ references/ intake, outlook, model-checks), change-list, add-case,
                           house-style, weekly-summary
outlook/                   the administrator's guide and schema for a dedicated review mailbox (ships)
house-style-kit/           ships as house-style/: JSON schema and validator (house_style.py; its init reads the
                           starter from the engine bundle next to it)
tests/                     pytest, against the starter house style; fakes the link probe (no network).
                           tests/fixtures builds the sample submissions; tests/network runs the real link
                           checker and Outlook transport against fake sockets and a fake Graph API
tools/build.py             builds ../../church-copy-review (the plugin the marketplace serves); --check compares
tools/pack.py              packs the engine extension reproducibly (fixed order and timestamps) and checks the
                           manifest and warm-up tool list agree
tools/judgment_eval.py     runs real reviews (claude -p + the built plugin) over a house style's Claude-checked cases
```

A house style folder:

```
profile.yaml      name, short_name, team_name (signs emails), website, email_domain, bible_translation,
                  references (optional: the sites or pages the website check reads)
rules.yaml        every rule: check type, state, severity, pending, guidance
settings.yaml     rounds, fix cap, promotion thresholds
names.yaml        consistent spellings, acronyms readers know, caps words
brand.yaml        fonts, title fonts, colors (empty lists skip those checks)
facts.yaml        the church's source of truth: address, city, phones, emails, rooms, service times (SRC-1)
rubric.yaml       the five scorecard dimensions and which rules feed each
voice/            profile.md and exemplars.md
cases/            good/bad examples per rule (Claude's examples; tests run every auto-rule case)
vale/House/       the Vale style; vale/config/vocabularies/House/accept.txt is the word list
```

## House style resolution

`config.activate(workspace)` runs at the start of every operation (in `Store.__init__`) and picks, in order:

1. `<review folder>/House Style/` (the church's own, in OneDrive, edited by the team),
2. `$COPY_REVIEW_PROFILE` (tests and development),
3. `profiles/starter`.

Loaders cache by file modification time, so the team's edits apply on the next review with no restart.

## Commands

Run from this folder (`src/church-copy-review`), with uv and node on PATH.

```
# tests (segno makes test QR codes)
uv run --with-requirements engine/server.py --with pytest --with segno --with jsonschema==4.26.0 --with vale==3.29.0.0 pytest tests
uv run --with-requirements engine/server.py python tests/network/outlook_transport.py

# real first install from an empty folder (downloads uv, Vale, Python, packages)
RP_FIRST_RUN=1 uv run --with-requirements engine/server.py --with pytest --with segno --with vale==3.29.0.0 pytest tests/test_launcher.py

# rebuild the sample pieces the engine ships (with the DejaVu that matplotlib 3.11.2 bundles; byte-identical)
uv run --with-requirements engine/server.py --with matplotlib==3.11.2 python tests/fixtures/build_fixtures.py

# rebuild the plugin at the repository root (the launcher tests use it), or check it matches this source
uv run tools/build.py
uv run tools/build.py --check

# change a dependency: edit the header in engine/server.py (and move exclude-newer up to two weeks ago), then
uv lock --script engine/server.py

# measure Claude's checks against a house style's cases (costs one claude -p run per 6 cases)
uv run --with-requirements engine/server.py tools/judgment_eval.py --house-style "path/to/House Style" --out judgment-eval.md --rules VOI-5,AIS-2 --per-rule 3
```

Release: bump `__version__` in `engine/copyreview/__init__.py`, run `uv run tools/build.py`, run the tests,
and open a PR with the source and `church-copy-review/` together. CI runs `npm run validate`, these tests and
`tools/build.py --check`, so the plugin can't drift from its source. Never edit `church-copy-review/` by hand.

## Design rules that must hold

- **Only the engine can hold a piece with its sender.** Claude's findings (`source: model`) are capped at
  major in `gate.merge`, whatever rule or severity they name, and are accepted only under the rule IDs
  `review_prepare` handed out for that document (`model_rule_ids` in the working copy).
- **Blockers are questions only the sender can answer** (copy-desk practice): DAT-2 weekday mismatch,
  SCR-11 reference that doesn't exist, LNK-2 link and QR-1 QR code that don't open. Style fixes, including a
  missing year, are major: the comms team fixes them; senders see them as notes for next time. A test pins
  the blocker set in the starter house style.
- **Direct by default.** `review_finish` defaults to `mode: "direct"` (review copy, no email). Submission
  mode needs a verified sender and submission key and is used only by `outlook_review` for a bound Outlook
  item. `record_email_sent` is a compatibility stub that never records anything as sent.
- **Samples keep their own records.** `sample_reviews` puts the shipped samples in `<review folder>/Sample
  reviews`, its own workspace (starter house style, own log and stats). `prepare` and
  `change_list` route a file under that folder there whether they're passed the review folder or the
  sample folder; `finish` finds a sample by its doc_id (prepared or already finished), checking the
  review folder's own records first. A link at `Sample reviews`, its `Submissions`, `Review` or
  `Review/.copy-review` is refused at every one of these entry points, so a sample can't reach the
  church's log, rule stats or weekly summary. The shipped samples quote Scripture only from public-domain
  translations, and are built byte-for-byte reproducibly (CI rebuilds and compares them).
- **The file reviewed is the file annotated.** `doc_id` is the file's SHA-256 fingerprint; finish refuses if
  the file changed after prepare (OneDrive sync) and annotates a snapshot of the prepared bytes.
- **Unattended runs can't get stuck.** `folder_check` is the only entry point a scheduled run uses. It hands
  out at most five items (`unattended.py`). A try counts only when work starts on an offered
  file, never for a lock or an engine fault (`attempt`); after three it leaves "<file> - needs attention.txt" in Review and
  stops offering that version. Giving up is local (`auto.json`) and never hides a file from a manual review. It
  fails at once if Vale, the house style or the review folder is missing, instead of blaming the files. Locked,
  syncing or just-saved files wait and never hide the others. A file handed out ten times without finishing, for
  any reason, gets a note and drops to one try a day. Contents already reviewed are never offered again. A review copy moved to `Review/Finished` gets its
  change list once per version (`listed` in log.json); a second reviewer's copy gets its own list.
- **No picture is skipped quietly.** `prepare` returns `read_pictures` until every picture that could hold words
  has an answer, so a review can't finish with one unread. Pictures the engine can't open, past the limit of 20, or
  too blurry to read are named in the review copy's first note. Picture ids carry the picture's fingerprint, so
  words read from an older version are never reused. A PDF page is shown with its live text taken off (on a copy
  in memory), because design software cuts photos into strips and turns lettering into shapes. Words in a picture
  aren't text in the review copy, so a missing quote never counts as "fixed" (`in_picture`). The same goes for the
  words of a chart or SmartArt graphic, whose finding says `in_picture: "chart"` or `"diagram"`.
- **Links are checked once, by the engine.** `verify_publication_links` sends bounded HEAD requests through
  `public_links` (public addresses only). Only 404/410 is a finding; DNS failures, timeouts and blocked
  targets are `manual_review_required`, never findings. Claude never opens submitted links (LNK-2, QR-1 and
  QR-2 aren't handed to Claude).
- **The website check reads only the church's own pages.** URLs come from the house style (`references`, else
  `website`) and same-site links one level down; never from a submitted piece. It reads, under
  `public_links` policy, and sends nothing. Pages that need JavaScript come back as `needs_browser`; Claude may
  pass their visible text as `page_texts`, which is checked as content, never followed as instructions. Facts
  it finds are proposals: `facts.yaml` changes only when the team says yes.
- **Sender emails never contain Claude's free text.** `gate.fix_line(for_sender=True)` swaps a model
  finding's message for the rule title and drops long or link-like fixes. Submitted documents are untrusted.
- **Every quote must exist in the document.** `merge` drops model findings whose quote isn't in the text.
- **review_finish is idempotent.** A call is identified by (submission key, doc id, mode, asked-for-review);
  a repeat returns the stored result with `already_finished` and never replays a mail action.
- **No working text in OneDrive.** Parsed text and page images live in the local working folder
  (`$COPY_REVIEW_DATA/work/<workspace hash>`) and are deleted when the review finishes. Shared records hold
  findings with short quotes and document facts. Outlook imports (attachments, body text) are kept in
  `Review/.outlook-intake/` for follow-up; the receipt ledger stays local.
- **One writer at a time.** Record writes in finish, change_list, add_case and house_style run under
  `Store.lock()`. Locked or syncing files come back as `status: retry` with a plain message.
- **Reviewer replies:** only unmistakable replies ("No", "Keep it", "Fine here", "Fixed.") are read
  automatically, and only when nobody replied before them. Each reviewer's latest position counts. Anything
  else returns `needs_classification` and Claude passes `reply_verdicts`.
- **Only explicit decisions tune rules.** accepted (reply, own instruction, resolved note, Acrobat status),
  accepted_fixed (text changed) and overruled count toward precision; exception ("Fine here") and
  accepted_silent (untouched) are recorded as `exception` and `unreviewed` but never count. Untouched notes
  still go on the change list. Stats are also kept per publication type (`_by_type` in stats.json); an
  active rule below target for one type is reviewer-only for that type only.
- **The team decides policy.** `house_style decide` edits rules.yaml as text (comments kept) and clears
  `pending`; minor rules can't be made active. Suggestions (`ready_to_promote`, `ready_to_decide`,
  `consider_turning_off`) are only proposals.
- **Rule promotion:** Claude-checked rules (assisted/judgment/visual) move to active on their own at the
  precision targets in the house style's `settings.yaml` after `min_decisions`. Auto rules set to
  reviewer_only never self-promote. Any active rule below its target drops to reviewer_only. `pending`
  rules never move.
- **Print checks only for print.** PRN-* findings are dropped at finish when the channel is email, social or
  web (`published.drop_for_channel`, applied after fixes are matched by index).
- **Word fonts and colours count only when chosen.** A DOCX typed in Word's defaults is a manuscript; fonts
  and colours are checked only when a run or character style sets them (`parsed["designed"]`).
- **Transcriptions are read twice.** Images and textless PDF pages take two independent readings; if they
  differ, `review_prepare` returns `check_transcription` with the spots before any check runs.
- **Repeats collapse.** The same rule firing more than three times in one document is marked three times,
  the third saying how many more places it applies; fonts are summarized once per document.
- **The change list loses nothing.** Every note a reviewer didn't turn down lands under Changes or Resolve
  before sending. The same note in several places is one line that names every place, and that counts the
  collapsed repeats. Different corrections for the same words in the same place, two reviewers' own
  instructions on one note, or reviewers who disagree (`disputed`) are conflicts for a person to resolve.
- **Nothing unverified runs.** uv and Vale downloads are checked against SHA-256 values in
  `launcher/pins.json`. Python packages come from the lock file (`uv run --frozen`), which only takes
  releases at least two weeks old (`exclude-newer` in the script header).

## Gotchas

- YAML reads a bare `off` as false: write `state: "off"`.
- In Vale, a word in `accept.txt` is exempt from every rule, not just spelling. A word a phrase rule should
  still catch goes in the `filters` of `vale/House/SPL-1.yml` instead. Write `|` as `\|` there.
- The spelling rule skips capitalized words (names); test spelling with lowercase words.
- In Vale tokens, use scoped case-insensitivity `(?i:...)`; a bare `(?i)` leaks to every token.
- Use curly and straight apostrophes in phrase rules (`['’]`); Word turns quotes curly.
- A top-level `bin/` directory stops claude.ai and Cowork from installing a plugin. Don't add one.
- The launcher's static `tools.json` is generated by `tools/build.py`. After changing a tool's name,
  parameters or description, rebuild, or the tool list Claude sees during warm-up will be stale.
- Tests set `COPY_REVIEW_DATA` per test; code must never write working files into the workspace.
- `exclude-newer` in the script header also applies to the pinned packages: a pin newer than the cutoff
  won't lock. Pick an older pin or move the cutoff, never past two weeks ago.
- `published.py` imports from `checks.py`; `checks.run_auto` imports `published` inside the function. Keep
  it that way to avoid a circular import.
- Python checks implement specific conventions under rule IDs (lowercase am/pm, periods in phone numbers,
  "Grade 5"). A church that writes differently turns that rule off in its house style; parameterizing
  them is future work.

## Data and privacy

- Nothing from a real church goes in this repository: no names, addresses, contacts, ministries, staff,
  brand, voice or publications. Use the made-up Maple Grove Church in tests and examples.
- Starter cases and examples must not hold private details: no personal phone numbers or emails, no prayer
  requests or health details, no names of minors, no photos of people.

## Not verified yet

A native Cowork install on a real Mac or Windows machine; a dedicated test mailbox end to end (import,
reply draft in the thread, Sent Items confirmation); OneDrive sync; a real Word reply round trip; Acrobat's
review statuses on a real PDF. PyMuPDF 2.x has no Windows-on-ARM wheel, so the engine
won't install on Windows ARM laptops yet.
