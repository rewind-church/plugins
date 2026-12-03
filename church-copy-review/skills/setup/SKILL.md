---
name: setup
description: >
  This skill should be used when someone says "set up copy review", "set up the review tool", "install the
  review tool", "get started with copy review", "check the review setup", "is the review engine working", or
  runs /setup, and whenever the copy-review-engine tools are missing or return engine_unavailable.
metadata:
  version: "0.3.0"
---

# Set up copy review

Get a computer ready to review the church's publications, or find out why one isn't working. Running it
again is safe: it checks what's there and only fixes what's missing.

The person may not be technical. Use plain words and one step at a time. Don't show file paths, tool names
or error codes unless they ask, and never ask them to open a terminal or install anything by hand.

Use the task list: Engine, Review folder, House style, Intake, and Test.

## 1. Engine

Call `setup_check` with no workspace. It warms the engine up, which the first time includes a one-time
download of its free tools (about two minutes, needs the internet), then reviews a sample document.

- **No copy-review-engine tools at all:** say "The review engine didn't load." Ask them to quit Claude
  completely, reopen Cowork in Claude Desktop, and try again. If it is still missing, report that
  the installed marketplace plugin did not expose its engine. Stop here.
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

## 4. Intake

Start in Cowork on the reviewing computer with an explicitly selected review folder. Use synthetic
documents first. Use “review this file” for a single file, or “check Submissions, folder only” in that
selected folder. If sharing via OneDrive, use the locally synced folder and keep it limited to the comms
review team.

Mailbox intake is disabled in this pilot; do not connect or query Outlook, request email permissions,
create or send an Outlook draft, or run a legacy inbox prompt. A comms reviewer can select an email
themselves, save just the intended attachment or copy into the chosen folder, and ask for a direct
review. If they explicitly ask for wording to relay, provide a labeled copy/paste preview in Cowork;
never open the thread, look up the recipient, or send it. Do not create, reschedule, or edit a task or its permissions.
If a legacy task is already configured with a review inbox, explain the mismatch and stop that run.

## 5. Report

A short checklist, one line each, ✅ or ❌. Each ❌ gets one line on what to do next.

- Engine (version)
- Review folder (its name; shared or this computer only)
- House style (the church's name; its own or the starter)
- Intake (manual file or explicit folder-only; Outlook disabled)
- Test (from `setup_check`: caught the sample's mistakes and wrote a review copy)

Then how it works from here, in three lines:

- Drop files in `Submissions/` or attach one to a Cowork review task.
- Review copies appear in `Review`. Open one in Word: fix the text or resolve a note to accept it, reply
  "No" if it's wrong or "Fine here" if it's an exception, add your own comments for anything missed.
- When you're done with a review copy, say "make the change list". Everything is logged in
  `Review/Review log.csv` and `Review/Review dashboard.html`.

End with: "Say 'check the review setup' any time something seems off."
