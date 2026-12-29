# Church Copy Review

Checks church publications against the church's own style guide, voice and brand. It gives the comms
team a review copy with findings so a person can decide what to change. Start with an attached file, a selected folder,
or the explicitly configured Outlook review inbox.

The plugin knows nothing about any one church. Each church's rules, voice, brand fonts and colors, names,
word list and examples live in its **House Style** folder, inside its own review folder in OneDrive, where
the comms team can edit them. Changes apply on the next review; there's nothing to update.

## Install

Use **Cowork in Claude Desktop** on the reviewing computer. The local engine needs internet for its
first setup. File and folder review need no Outlook account. Outlook mode requires a separately
[configured dedicated mailbox](./outlook/README.md).

You need a paid Claude plan, about 1 GB of free disk space, and a Mac or a Windows computer with an Intel or
AMD processor. Windows laptops with ARM chips (such as Snapdragon) aren't supported yet. Reviewers without
Claude need Word, and Adobe Acrobat Reader for review copies of PDFs and pictures.

1. In Claude Desktop, open **Plugins** (or **Customize → Plugins**), choose **Add → Add marketplace**, and
   enter `rewind-church/plugins`. Then find **Church Copy Review** and choose **Add** (or **Install**).
2. Make a dedicated review folder, for example `Comms Review`. If the team shares files, use a locally
   synced OneDrive folder with access limited to the reviewers. Add an existing `House Style` folder
   there if the church already has one. Otherwise setup copies in the starter. The
   [House Style kit](./house-style/README.md) has the schema and an offline validator.
3. In Cowork, select that folder and say **set up copy review**. Setup checks the engine, sets up the house
   style, then reviews four made-up sample pieces in a `Sample reviews` folder inside your review folder, so
   you can open a finished review copy before using real documents. Samples are checked against the starter
   house style and stay out of your church's review log. Delete that folder any time.
4. The engine runs on your computer. If it does not load, quit and reopen Claude Desktop. If it is still
   missing, try the **Code** tab in Claude Desktop with a Local session in the same folder, where local
   engines load. If neither works, stop and report the error rather than reviewing without the engine.
5. For a shared folder, let one computer run the reviews, change lists and house style changes. Two at the
   same moment can overwrite each other's records. Everyone else can work in the review copies in Word.

To update, open the marketplace on the **Plugins** page and choose **Check for updates**. The church's
house style and records stay in the review folder. Native Mac and Windows marketplace installation,
OneDrive sync, and annotation round trips must be verified on the target computer before rollout.

## How a submission moves

1. Attach one file in Cowork and say **review this**, or put files in `Submissions/` and say
   **check Submissions, folder only** from the selected review folder.
2. Open the resulting review copy in `Review/`. It begins with a scorecard and adds comments to findings
   it can anchor. PowerPoint and text pieces get a Word copy of their text for comments.
3. Fix the text or resolve a note to accept it, reply “No” if it's wrong or “Fine here” if it's right
   in general but not for this piece, and comment to add anything missed. The engine checks eligible public links and QR destinations automatically.
   Check any blocked or uncertain targets manually. PDFs beyond 12 pages need an additional manual
   QR check on the remaining pages.
4. Say **make the change list** for the reviewed copy. The plugin writes a numbered change list in
   `Review/` and flags conflicting instructions for the comms team.
5. Open `Review/Review log.csv` or `Review/Review dashboard.html` for status. Say **weekly summary**
   to see what reviewers corrected and what rules they might change.

### Let the folder run itself

Say **turn on automatic reviews** in a Local session in Claude Desktop's **Code** tab, opened on the review
folder. Claude sets up a scheduled task that checks the folder every hour on weekdays:

- A file saved in `Submissions/` gets its review copy in `Review/`.
- A review copy moved to `Review/Finished/` gets its change list in `Review/`.
- A file that can't be read, or that fails three times, gets a “needs attention” note in `Review/`.

The computer must be on, awake and online, with Claude and OneDrive open. Each check uses some of the Claude
plan, even when there's nothing new.

### The church's own website

Say **check our website** to run the same checks on the church's live pages: the website in the house
style (or the sites listed as `references` in `profile.yaml`, such as an app site), and the pages and PDFs
they link to on the same sites, up to 30. It writes `Review/Website check.html` for the comms team: the
mistakes on each page, and the phones, emails, address and service times that differ from the house
style's facts. Say **update our facts** to go through those differences; nothing changes without a yes.
A site that only works with JavaScript is read through Claude's browser when one is available.

### When a file arrives by email

Use **check the Outlook review inbox** in the configured review folder, or supply its Microsoft Graph immutable message ID if you already have it.
The engine verifies the mailbox before it opens the inbox, binds each import to its original message
and attachment, and writes a review copy or creates a reply draft in the original thread when feedback
is needed. A repeated run does not create another draft. Folder-only runs never open Outlook.

Inspect the draft and send it in Outlook. Then ask Cowork to check that review item's delivery status;
it reports **sent** only after Outlook confirms the exact draft in Sent Items. On an uncertain write,
look in Outlook rather than rerunning it. Scheduled Outlook intake can prepare drafts, never send them.

## What it does

| Skill | What it's for |
| --- | --- |
| `/church-copy-review:setup` | Set up a computer, or check why it isn't working |
| `/church-copy-review:review` | Review one file, a selected folder, or the configured Outlook inbox |
| `/church-copy-review:change-list` | Turn a finished review copy into a numbered change list for the designer |
| `/church-copy-review:add-case` | Teach it: save an example it should or shouldn't flag, straight into the house style |
| `/church-copy-review:house-style` | See the house style, decide the style choices waiting on the team, update the church's facts, check the church's website |
| `/church-copy-review:weekly-summary` | The week's reviews, what reviewers corrected, and proposed rule changes |

The engine runs on the reviewing computer. It reads Word (including headers, footers, text boxes and
tables), PDF, PowerPoint, plain text and Markdown, JPEG and PNG. It tells the reviewer when an
unsupported file needs a PDF. It runs the mechanical checks (Vale plus Python), writes the review
copies, and keeps a few small records next to the files. Claude does the judgment checks.

### Pictures and graphics

Words in a picture are checked like any other words, whether the picture is the whole piece (a JPEG or PNG) or
sits inside a Word, PowerPoint or PDF file. Claude reads each picture twice; where the two readings disagree, it
looks again before checking. A note about a picture quotes the words it means, since they can't be highlighted.

The words in Word and PowerPoint charts and SmartArt are checked too.

What it can't do:

- Open Photoshop, Illustrator, InDesign, Canva or HEIC files. Save those as a PDF, JPEG or PNG first.
- Read words too small or blurry to make out, pictures linked from outside the file, or some older picture types
  (EMF, WMF). The first note in the review copy names each picture it couldn't read, so a person can.
- Read more than 20 different pictures in one piece. It reads the largest ones, and the first note names the rest.
  PDF pages that are all picture don't count toward the 20.
- Read picture stamps and drawings someone added to a PDF as comments.
- Check a chart's numbers in Word or PowerPoint, or how a chart looks. It checks a chart's words: titles, labels and names (the first 500).
- Judge the look of a picture inside a Word or PowerPoint file, only its words. Design checks need a PDF, JPEG or
  PNG.
- Review a photo with no words as a piece of its own.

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
working text and page images in local scratch storage, not in the shared folder.
Outlook imports are separate: original attachments and submitted body text are saved under
`Review/.outlook-intake/` in the selected workspace and are retained for follow-up and review receipts.
They may sync with that workspace. Limit its access to approved reviewers and follow your organization's
retention requirements. Normal completion
removes the engine's working copies; a failed or interrupted review can leave scratch files for cleanup.
Claude receives submitted content for its checks; content in Cowork is subject to your account's
retention and data settings.

The first start downloads free, open-source tools once, from their official sources: uv and the Vale style
checker (each checked against a fixed checksum), Python, and the engine's packages (exact versions, locked).
For eligible public publication links and QR destinations, the engine sends a bounded HEAD request;
the destination may log your IP and the URL path, plus a supported public YouTube video ID. It does not
send cookies or authentication, follow private addresses, send arbitrary query strings, or read page
content. Reachability does not establish that a link is correct or safe. Use only material and links
approved to share, particularly for items in an Outlook intake run. Test with synthetic documents first.

The website check runs only when someone asks for it. It reads the church's own pages (the house style's
website or listed references, and same-site pages they link to) with ordinary page requests, under the
same rules: public addresses only, no cookies or sign-ins, no addresses with query strings. It never
opens a link from a submitted piece. The report stays in the review folder.

---

## For maintainers

The source is in [`src/church-copy-review`](../src/church-copy-review/AGENTS.md) in this repository. This
folder is built from it (`uv run src/church-copy-review/tools/build.py`); don't edit it by hand. CI rebuilds
it and fails if the two differ. See the [marketplace repository README](../README.md#maintainer-validation)
for repository validation. Static validation does not establish a native Cowork install.
