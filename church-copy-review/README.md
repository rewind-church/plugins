# Church Copy Review

Checks a church's publications against its own house style: its style guide, voice and brand. Senders get
quick fixes by email, and the comms team gets a review copy with every finding as a comment in the file.
Every document still ends with a person.

The plugin knows nothing about any one church. Each church's rules, voice, brand fonts and colors, names,
word list and examples live in its **House Style** folder, inside its own review folder in OneDrive, where
the comms team can edit them. Changes apply on the next review; there's nothing to update.

## Install

About 10 minutes. No technical steps, nothing to install by hand.

**You need:** the Claude desktop app (Mac or Windows) on the computer that will do the reviewing, signed in
to the church's Claude account, and the internet for the first start.

1. **Add the plugin.** In the Claude app, open **Customize → Plugins**, then either:
   - **Add marketplace** and enter this repository's address, then install **Church Copy Review**.
     Updates are then one click, or
   - **Upload plugin** and choose `church-copy-review.plugin`.
2. **Connect Microsoft 365** in Claude's settings under Connectors. Sign in with the account that receives
   submissions, and allow it to send email.
3. **Make a review folder** in OneDrive, for example `Comms Review`. If your church has a house style from
   whoever set this up (a `<Church> House Style.zip`), unzip it there so the folder holds `House Style`.
4. **Start a task** in that folder and type:

   > set up copy review

Claude checks everything, makes the folders, sets up the house style (or starts you with the starter
style), sets up the hourly check, runs a test on a sample document, and tells you plainly if anything
needs fixing. The first start downloads the free tools the engine needs (about two minutes).

**If Claude says the engine didn't load:** quit Claude completely and reopen it. If it's still missing,
double-click `copy-review-engine.mcpb` (it comes with the same release), click Install, and reopen Claude.

**Something seems off later?** Say "check the review setup".

**Trying it out first?** Add "test mode" to a request or to the scheduled task's prompt. Everything runs the
same, but replies to senders are saved as drafts instead of sent. The test kit has sample files and a
checklist.

Only the reviewing computer needs this. People who send files just email them; reviewers just open the
review copies in Word from OneDrive.

## Updating

- From the marketplace: **Customize → Plugins → Update**.
- From a file: upload the new `church-copy-review.plugin`.

Updates bring engine fixes and new checks. The church's house style and review records stay in its review
folder and aren't touched.

## How a submission moves

1. Someone emails a file to the review inbox or drops it in `Submissions`.
2. The hourly check reviews it. Like a copy desk, it goes back to the sender only with questions only they
   can answer: a weekday that doesn't match the date, or a Bible reference, link or QR code that doesn't
   exist.
   Style fixes go to the comms team to fix, and the sender sees them as notes for next time in a short
   friendly email.
3. If it went back, the sender replies with a fixed file, or replies "send it on". After two rounds it goes
   on regardless.
4. The comms team gets `Review/<name> - review r<n>.docx` or `.pdf`, opening with a scorecard and with every
   finding as a comment. Fix the text or resolve a note to accept it, reply "No" if it's wrong or "Fine here"
   if it's right in general but not for this piece, and comment to add anything missed. PowerPoint, text and
   email-body pieces get a Word copy of their text to comment on.
5. Say "make the change list" for that file. It writes `Review/<name> - change list.docx`, the numbered
   list of edits for whoever makes the final file, and flags any two instructions that disagree.
6. Every step is logged in `Review/Review log.csv` (opens in Excel) and summed up in
   `Review/Review dashboard.html`. Say "weekly summary" for what reviewers corrected and the rule changes
   their decisions support.

Printer proofs and anything the comms team checks itself: attach the file and say "review this".

## What it does

| Skill | What it's for |
| --- | --- |
| `/church-copy-review:setup` | Set up a computer, or check why it isn't working |
| `/church-copy-review:review` | Review one file, or check the review inbox and `Submissions` for new ones |
| `/church-copy-review:change-list` | Turn a finished review copy into a numbered change list for the designer |
| `/church-copy-review:add-case` | Teach it: save an example it should or shouldn't flag, straight into the house style |
| `/church-copy-review:house-style` | See the house style, decide the style choices waiting on the team, update the church's facts |
| `/church-copy-review:weekly-summary` | The week's reviews, what reviewers corrected, and proposed rule changes |

The engine runs on the reviewing computer. It reads Word (including headers, footers, text boxes and
tables), PDF, PowerPoint, plain text and Markdown, JPEG and PNG; it asks the sender for a PDF when it gets
Publisher or other formats it can't read. It runs the mechanical checks (Vale plus Python), writes the review
copies, and keeps a few small records next to the files. Claude does the judgment checks, and reads photos
of pages twice: where the two readings disagree, it looks again before checking.

## What it checks

The starter house style has 80 rules, each scored under one of five rubric questions. Every review copy
opens with a scorecard: Ready, Light touch or Needs work for each. A church turns rules on or off, and
changes their wording, in its house style.

| Rubric | What's covered | Checked by |
| --- | --- | --- |
| Accuracy | Dates and years, weekday matches the date, dates that have passed, deadlines after the event, times, phone, email, web addresses, links and QR codes that don't open or go somewhere else, the church's own address, phones, emails and service times (its facts file), Bible book names and verses that exist, quoted verses that don't match the translation (KJV, ASV, WEB), location format, event details, facts that conflict with other recent pieces | Engine, plus Claude for events, locations and cross-piece facts |
| Mechanics | Spelling, doubled words, real-word typos ("nor" for "not"), grammar, comma splices, full sentences, punctuation, apostrophes, ellipses | Engine and Claude |
| House style | The church's guide: numbers, ages, grades, money, ministry names, titles, Scripture style, hyperlinks, Instagram, acronyms; personal emails, phone numbers and home addresses, and private details about people (a child's age, health or prayer details) | Engine and Claude |
| Voice | Sounds like the church (its voice profile and approved examples), active voice, one point of view, a clear sender, clear to a first-time guest, sentence length, stock AI and hype phrases, copy that reads as AI-written or generic | Engine for phrases and length, Claude for the rest |
| Design | Fonts and title fonts, brand colors, all-caps body text, line-end hyphens, references split across lines, alt text, logos, spacing, legibility against backgrounds, image quality; for print, image resolution, bleed and embedded fonts | Engine, plus Claude looking at page images |

Page-image checks need a fixed layout, so they run on PDFs and images. Word files get the font, color and
image-resolution checks when someone chose fonts or colors (a file typed in Word's default font is copy for
the designer, so its fonts aren't checked). Font and color checks run only when the house style lists brand
fonts and colors. Print checks are dropped for pieces going out by email, social or web.

Notes the reviewers leave untouched don't tune the rules; only their decisions do. A rule that's often wrong
for one kind of piece (letters, say) stops reaching senders for that kind only.

## Data

Files stay in the church's OneDrive and in Claude. The shared records in `Review/.copy-review/` hold only
findings with short quotes. While a document is being reviewed, its full text and page images sit in a
working folder on the reviewing computer (never OneDrive), and they're deleted as soon as its review
finishes.

The first start downloads free, open-source tools once, from their official sources: uv and the Vale style
checker (each checked against a fixed checksum), Python, and the engine's packages (exact versions, locked).
After that the engine runs offline. The only outside traffic during a review is the link check, which
visits the links and QR codes in the document.

---

## For maintainers

See `AGENTS.md` for the layout, commands, design rules and release steps.
