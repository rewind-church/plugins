# Church Copy Review

Checks church publications against the church's own style guide, voice and brand. It gives the comms
team a review copy with findings so a person can decide what to change. This pilot starts from an
attached file or a selected folder, not an inbox.

The plugin knows nothing about any one church. Each church's rules, voice, brand fonts and colors, names,
word list and examples live in its **House Style** folder, inside its own review folder in OneDrive, where
the comms team can edit them. Changes apply on the next review; there's nothing to update.

## Install

Use **Cowork in Claude Desktop** on the reviewing computer. The local engine needs internet for its
first setup. This pilot does not need an Outlook connector or permission to send email.

1. In Claude Desktop, open **Customize → Plugins**, add or sync the `rewind-church/plugins` marketplace,
   and install **Church Copy Review**.
2. Make a dedicated review folder, for example `Comms Review`. If the team shares files, use a locally
   synced OneDrive folder with access limited to the reviewers. Add an existing `House Style` folder
   there if the church already has one.
3. In Cowork, select that folder and say **set up copy review**. Start with the bundled synthetic sample
   so you can verify that the engine loads and produces a review copy before using real documents.
4. If the engine does not load, quit and reopen Claude Desktop. If it is still missing, stop and report
   the error rather than reviewing without the engine.

To update, sync the same marketplace and update the plugin in **Customize → Plugins**. The church's
house style and records stay in the review folder. Native Mac and Windows marketplace installation,
OneDrive sync, and annotation round trips must be verified on the target computer before rollout.

## How a submission moves

1. Attach one file in Cowork and say **review this**, or put files in `Submissions/` and say
   **check Submissions, folder only** from the selected review folder.
2. Open the resulting review copy in `Review/`. It begins with a scorecard and adds comments to findings
   it can anchor. PowerPoint and text pieces get a Word copy of their text for comments.
3. Fix the text or resolve a note to accept it, reply “No” if it's wrong or “Fine here” if it's right
   in general but not for this piece, and comment to add anything missed. Verify links and QR
   destinations manually through your normal process; this plugin does not visit them.
4. Say **make the change list** for the reviewed copy. The plugin writes a numbered change list in
   `Review/` and flags conflicting instructions for the comms team.
5. Open `Review/Review log.csv` or `Review/Review dashboard.html` for status. Say **weekly summary**
   to see what reviewers corrected and what rules they might change.

### When a file arrives by email

Pick the message yourself and save the intended attachment or copy into the review folder. In Cowork,
name the saved file and say **review this**. If you need wording to reply, ask **give me a copy/paste
feedback preview for this review**. The preview appears in Cowork as **not sent**. Edit it and paste it
into the original email thread if you choose. The plugin does not open Outlook, look up an address,
create a mailbox draft, or send anything.

## What it does

| Skill | What it's for |
| --- | --- |
| `/church-copy-review:setup` | Set up a computer, or check why it isn't working |
| `/church-copy-review:review` | Review one file, or check the selected `Submissions` folder |
| `/church-copy-review:change-list` | Turn a finished review copy into a numbered change list for the designer |
| `/church-copy-review:add-case` | Teach it: save an example it should or shouldn't flag, straight into the house style |
| `/church-copy-review:house-style` | See the house style, decide the style choices waiting on the team, update the church's facts |
| `/church-copy-review:weekly-summary` | The week's reviews, what reviewers corrected, and proposed rule changes |

The engine runs on the reviewing computer. It reads Word (including headers, footers, text boxes and
tables), PDF, PowerPoint, plain text and Markdown, JPEG and PNG. It tells the reviewer when an
unsupported file needs a PDF. It runs the mechanical checks (Vale plus Python), writes the review
copies, and keeps a few small records next to the files. Claude does the judgment checks, and reads photos
of pages twice: where the two readings disagree, it looks again before checking.

## What it checks

The starter house style has 80 rules, each scored under one of five rubric questions. Every review copy
opens with a scorecard: Ready, Light touch or Needs work for each. A church turns rules on or off, and
changes their wording, in its house style.

| Rubric | What's covered | Checked by |
| --- | --- | --- |
| Accuracy | Dates and years, weekday matches the date, dates that have passed, deadlines after the event, times, phone, email, web addresses and references to verify, the church's own address, phones, emails and service times (its facts file), Bible book names and verses that exist, quoted verses that don't match the translation (KJV, ASV, WEB), location format, event details, facts that conflict with other recent pieces | Engine, plus Claude for events, locations and cross-piece facts |
| Mechanics | Spelling, doubled words, real-word typos ("nor" for "not"), grammar, comma splices, full sentences, punctuation, apostrophes, ellipses | Engine and Claude |
| House style | The church's guide: numbers, ages, grades, money, ministry names, titles, Scripture style, hyperlinks, Instagram, acronyms; personal emails, phone numbers and home addresses, and private details about people (a child's age, health or prayer details) | Engine and Claude |
| Voice | Sounds like the church (its voice profile and approved examples), active voice, one point of view, a clear sender, clear to a first-time guest, sentence length, stock AI and hype phrases, copy that reads as AI-written or generic | Engine for phrases and length, Claude for the rest |
| Design | Fonts and title fonts, brand colors, all-caps body text, line-end hyphens, references split across lines, alt text, logos, spacing, legibility against backgrounds, image quality; for print, image resolution, bleed and embedded fonts | Engine, plus Claude looking at page images |

Page-image checks need a fixed layout, so they run on PDFs and images. Word files get the font, color and
image-resolution checks when someone chose fonts or colors (a file typed in Word's default font is copy for
the designer, so its fonts aren't checked). Font and color checks run only when the house style lists brand
fonts and colors. Print checks are dropped for pieces going out by email, social or web.

Notes the reviewers leave untouched don't tune the rules; only their decisions do. A rule may be
marked differently for one kind of piece, such as letters.

## Data

Source files and review copies stay in the selected review folder, which may sync to OneDrive.
`Review/.copy-review/` contains review records including findings and document facts. The engine keeps
working text and page images in local scratch storage, not in the shared folder. Normal completion
removes the engine's working copies; a failed or interrupted review can leave scratch files for cleanup.
Claude receives submitted content for its checks; content in Cowork is subject to your account's
retention and data settings.

The first start downloads free, open-source tools once, from their official sources: uv and the Vale style
checker (each checked against a fixed checksum), Python, and the engine's packages (exact versions, locked).
During a review the local engine does not open links or visit QR destinations. Use only material
approved for Claude and the chosen review folder. Test with synthetic documents first.

---

## For maintainers

See the [marketplace repository README](../README.md#maintainer-validation) for repository validation. Static validation does not establish a native Cowork install.
