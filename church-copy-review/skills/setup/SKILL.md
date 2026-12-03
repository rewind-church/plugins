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

Use the task list with six items: Engine, Review folder, House style, Email, Hourly check, Test.

## 1. Engine

Call `setup_check` with no workspace. It warms the engine up, which the first time includes a one-time
download of its free tools (about two minutes, needs the internet), then reviews a sample document.

- **No copy-review-engine tools at all:** say "The review engine didn't load." Ask them to quit Claude
  completely, reopen it, and say "set up copy review" again. If it's still missing after that, ask them to
  double-click `copy-review-engine.mcpb` (it comes with the plugin release), click Install, and reopen
  Claude. Stop here.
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
    the name is written in copy, the team name that should sign emails to senders, the church's website,
    the staff email domain, and the default Bible translation. Save them with `details`. Then ask for the
    church's street address, main phone number, public email addresses and regular service times, and
    save them with `facts` (skip any they don't have handy; they can add them later). Tell them the
    starter covers the common rules, and that `House Style/README.md` explains how to add their voice,
    brand and names. Offer to help fill in the voice profile from a few approved pieces they paste in.
- Either way, if `pending_policies` isn't empty, say there are a few style choices waiting on the team
  (like "en dash in verse ranges") and that "go through the house style decisions" walks through them.
  Don't do it now unless they ask.

## 4. Email

Submissions come in by email to the review inbox, and quick fixes go back from it.

- Look for Microsoft 365 tools that can search Outlook mail and send mail.
- If there are none, ask them to connect Microsoft 365 in Claude's settings under Connectors, signed in
  with the account that receives submissions, and to allow it to send email. Then continue when they say so.
- If they're there, search the inbox for one recent message to prove it works. Mention only its sender and
  subject. Don't send a test email.
- Ask for the review inbox address if you don't already know it: the address people send files to.
- If they only want to use the folder, skip this step and note "Email: not used (folder only)".

## 5. Hourly check

A scheduled task checks for new submissions every hour.

- Prompt: `/church-copy-review:review Check for new submissions. Review inbox: <address>`
  (leave off the inbox part for folder only). Add "Test mode." at the end while they're trying it out:
  replies are saved as drafts instead of sent.
- Settings: runs on this computer, in the review folder, hourly on weekdays during office hours, with
  keep the computer awake turned on.
- If you have a tool that creates scheduled tasks, check the existing ones first and don't make a second
  one. Then create it with those settings. Ask them to allow the engine's tools and the Microsoft 365 send
  action for this task, so runs don't wait for a click.
- If you don't have such a tool, give them those settings and the prompt to paste when they create a
  scheduled task in the Claude app.
- Say once: scheduled checks only run while this computer is on with Claude open; missed checks catch up
  when it wakes.
- Offer a second, weekly task (Monday morning) with the prompt
  `/church-copy-review:weekly-summary Weekly summary for the comms team.` It sends nothing; it writes the
  week's summary and proposals for the team to look at.

## 6. Report

A short checklist, one line each, ✅ or ❌. Each ❌ gets one line on what to do next.

- Engine (version)
- Review folder (its name; shared or this computer only)
- House style (the church's name; its own or the starter)
- Email (the inbox address)
- Hourly check
- Test (from `setup_check`: caught the sample's mistakes and wrote a review copy)

Then how it works from here, in three lines:

- Send files to the review inbox, or drop them in `Submissions`.
- Review copies appear in `Review`. Open one in Word: fix the text or resolve a note to accept it, reply
  "No" if it's wrong or "Fine here" if it's an exception, add your own comments for anything missed.
- When you're done with a review copy, say "make the change list". Everything is logged in
  `Review/Review log.csv` and `Review/Review dashboard.html`.

End with: "Say 'check the review setup' any time something seems off."
