---
name: setup
description: >
  This skill should be used when someone says "set up copy review", "set up the review tool", "install the
  review tool", "get started with copy review", "turn on automatic reviews", "check the review setup", "is the review engine working", or
  runs /setup, asks to check the Outlook review connection, and whenever the copy-review-engine tools are missing or return engine_unavailable.
metadata:
  version: "0.7.0"
---

# Set up copy review

Get a computer ready to review the church's publications, or find out why one isn't working. Running it
again is safe: it checks what's there and only fixes what's missing.

If the user asks only to check Outlook, call `outlook_connection` for their selected review
workspace. Report the connected mailbox, or link to [the setup guide](../../outlook/README.md)
without opening or reading the inbox. Never request or print credentials in chat.

The person may not be technical. Use plain words and one step at a time. Don't show file paths, tool names
or error codes unless they ask, and never ask them to open a terminal or install anything by hand.

Use the task list: Engine, Review folder, House style, Sample reviews, Automatic reviews, and Test.

If they only ask to turn on automatic reviews, do step 5 after checking the engine and the review folder.

## 1. Engine

Call `setup_check` with no workspace. It warms the engine up, which the first time includes a one-time
download of its free tools (about two minutes, needs the internet), then reviews a built-in test document.

- **No copy-review-engine tools at all:** say "The review engine didn't load here." The engine runs on their
  computer, and Claude sometimes runs a task in the cloud instead. Ask them to try these in order, one at a
  time, and stop at the first that works:
  1. Quit Claude Desktop completely, reopen it, start a new task (in the review folder, if they have one)
     and say "set up copy review" again.
  2. In Claude Desktop, open the **Code** tab, start a new session that runs on their own computer (Local),
     choose the review folder (any folder is fine if they don't have one yet) and say the same thing. If the
     engine loads there, they can do all their reviews there. They don't need to write any code.

  If the engine is missing in both places, say the plugin is installed but its engine isn't starting, and that
  the person who set this up for them needs to know. Stop here; never review without the engine.
- **`engine_unavailable`:** if the message is about first-time setup or the internet, say it's still
  downloading, wait about a minute, and call `setup_check` again, up to three times. If it still fails, say
  what the message says in plain words (usually: check the internet connection) and stop.
- **`status: problems`:** name each required check that failed with its detail, and stop.
- **`status: retry`:** wait a few seconds and call `setup_check` again.

## 2. Review folder

The review folder holds `Submissions` (incoming files), `Review` (review copies and the engine's records)
and `House Style` (the church's rules and voice). It belongs in OneDrive so the team sees everything on
their own computers.

- If this task is working in a folder, use it. Otherwise ask them to choose one, suggesting a new folder
  called "Comms Review" in their OneDrive.
- Call `setup_check` with `workspace` set to that folder.
- If "Shared with the team" isn't ok, say once that it will work but only this computer will see the
  review copies, and suggest a OneDrive folder. Don't block on it.

## 3. House style

The house style is what the checker checks against: the church's style rules, voice, brand fonts and
colors, names, word list and examples. It's the `House Style` folder in the review folder, and the comms
team can edit it any time.

- Call `house_style` with the workspace.
- **`own_folder: true`:** the church already has one (often copied in by whoever maintains it). Say which
  church it's for and how many rules and examples it has. Move on.
- **`own_folder: false`:** ask whether they have a house style folder from whoever set this up for them.
  - If they do, ask them to put the folder, named exactly `House Style`, inside the review folder, then
    call `house_style` again.
  - If not, call `house_style` with `install_starter: true`. Then ask, one at a time: the church's name, how
    the name is written in copy, the church's website, and the default Bible translation. Save them with `details`. Then ask for the
    church's street address, main phone number, public email addresses and regular service times, and
    save them with `facts` (skip any they don't have handy; they can add them later). Tell them the
    starter covers the common rules, and that `House Style/README.md` explains how to add their voice,
    brand and names. Offer to help fill in the voice profile from a few approved pieces they paste in.
- Either way, if `pending_policies` isn't empty, say there are a few style choices waiting on the team
  (like "en dash in verse ranges") and that "go through the house style decisions" walks through them.
  Don't do it now unless they ask.

## 4. Sample reviews

Before anything real, show them the reviewer at work on practice pieces. Do this on a first setup unless
they say to skip it. When they only asked to check the setup ("check the review setup", "is the review
engine working"), skip it unless they ask for the samples: it would bring back a `Sample reviews` folder
they deleted and review it all again.

- Call `sample_reviews` with the review folder. It puts four made-up pieces (from "Maple Grove Church",
  with real-world mistakes left in on purpose) in a `Sample reviews` folder and returns that folder as
  `workspace`. If it returns an error, say what it says in plain words, mark this step ❌ and go on
  to Automatic reviews.
- Review each file in `to_review` with the review skill's "Review one file" steps, in `mode: "direct"`,
  passing the returned `workspace`. Do the judgment work exactly as for a real piece. Pieces listed in
  `review_copies` were reviewed before; don't review them again.
- If a piece doesn't end with a review copy (an error, or a step that needs a person), name it and say why
  in plain words, and go on to the next.
- Report one line per piece: its name and its worst scorecard rating (use the rubric ratings you gave in
  `review_finish`). Then say which copy to open first: the one with the most "Needs work" ratings, then the
  most notes (`counts.submitter` from `review_finish`). Say once that the copies are in the Review folder
  inside `Sample reviews`, that samples are checked against the starter house style, not theirs, that they
  can try "make the change list" on one, and that they can delete the `Sample reviews` folder any time.

## 5. Automatic reviews

This makes the folder work by itself: someone saves a piece in `Submissions`, and its review copy appears in
`Review`. When a reviewer is done, they move the review copy to `Review/Finished`, and the designer's change
list appears in `Review`. Claude has no "when a file arrives" trigger, so a scheduled task looks once an hour.

It needs the **Code** tab in Claude Desktop, in a **Local** session opened on the review folder, because the
engine and the folder are on this computer. If the scheduled task tools aren't here, or this isn't a Local
session, say so and ask them to open one and say "turn on automatic reviews".

- Look at the scheduled tasks first. If one for this folder already exists, don't make a second one.
- Say what you're about to turn on: Claude will check the folder every hour, 8 to 5 on weekdays, on this
  computer, and each check uses a little of their Claude plan, even when there's nothing new. Ask if those
  hours suit them.
- Create a recurring local task titled "Copy Review", scheduled `0 8-17 * * 1-5` or the hours they chose, with
  this prompt, putting in the full path of the review folder:

  > Use the church-copy-review:review skill to do an automatic folder run. Workspace: FULL PATH. Nobody is
  > watching, so don't ask questions.

- Then ask them to do this, one step at a time:
  1. Open **Scheduled** in the Code tab, choose **Copy Review**, then **Edit**. Check that the folder is the
     review folder, and set the permission mode to **Auto**. If Auto isn't offered, choose **Accept edits**.
  2. Put a real piece in `Submissions`, wait two minutes, then choose **Run now**. If Claude asks to use a
     Copy Review tool or this folder, choose **Always allow**. If it asks for anything else, choose **Deny** and tell
     the person who set this up. The review copy should appear in `Review`.
  3. In Claude's settings, turn on **Keep computer awake**.
- Tell them the limits once: the computer must be on, awake (a closed laptop lid stops it) and online, with
  Claude and OneDrive open. If it was off, Claude checks when it's back. A new piece takes up to about an hour
  and a quarter to be picked up; "check Submissions, folder only" does it now.
- If they'd rather not, skip it. They can start reviews by hand.

## Other ways in

Start on the reviewing computer, in the part of Claude Desktop where the engine loaded, with an explicitly
selected review folder. After the sample
reviews, use “review this file” for a single file, or “check Submissions, folder only” in that selected
folder. If sharing via OneDrive, use the locally synced folder and keep it limited to the comms review team.

For explicit Outlook intake, follow [Outlook setup and review](../review/references/outlook.md).
Call `outlook_connection` for the selected workspace; it verifies the bound review mailbox without
reading messages. When it succeeds, offer the separate Outlook mode. Never choose it for a folder-only
run. If it isn't configured, leave Outlook unchanged and direct the administrator to the setup guide.
Don't ask for tokens, connect accounts, or change an existing schedule for Outlook in chat.

## 6. Report

A short checklist, one line each, ✅ or ❌. Each ❌ gets one line on what to do next.

- Engine (version)
- Review folder (its name, and "shared" or "this computer only"; this computer only is still ✅, with the
  one-line OneDrive tip)
- House style (the church's name; its own or the starter)
- Sample reviews (✅ when every piece has a review copy: how many, and which to open first; ❌ with
  "N of 4 reviewed" and why when one didn't finish; "skipped" when you skipped it)
- Automatic reviews (✅ once a **Run now** made a review copy; ❌ with what's left to do; "off" if they skipped it)
- Test (from `setup_check`: caught the test document's mistakes and wrote a review copy)

Then how it works from here, in three lines:

- Put files in `Submissions/`. With automatic reviews on, that's all; otherwise say "check Submissions, folder only".
- Review copies appear in `Review`. Open one in Word, or in Acrobat Reader if it's a PDF: fix the text or resolve a note to accept it, reply
  "No" if it's wrong or "Fine here" if it's an exception, add your own comments for anything missed.
- When you're done with a review copy, move it to `Review/Finished` (or say "make the change list"). Everything is logged in
  `Review/Review log.csv` and `Review/Review dashboard.html`.

End with: "Say 'check the review setup' any time something seems off."
