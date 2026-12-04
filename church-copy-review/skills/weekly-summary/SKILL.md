---
name: weekly-summary
description: >
  This skill should be used when someone asks "how are reviews going", "weekly summary", "tuning report",
  "what should we change in the checker", "what did reviewers overrule", "what is the checker missing", or
  runs /weekly-summary, and when a scheduled task asks for the weekly summary.
metadata:
  version: "0.2.0"
---

# Weekly summary

A short look at the week's reviews and what the reviewers' decisions say about the rules. It changes
nothing on its own: the team decides.

1. Call `tuning_report` with the workspace (`days: 7`, or what the person asks for). It also refreshes
   `Review/Review log.csv` and `Review/Review dashboard.html`.
2. Write the summary, same layout every time, bottom line first:

   **This week:** N reviews, N change lists. Never describe legacy routes as mail sent. One sentence on
   anything unusual.

   **Waiting on the comms team:** each title in `waiting_on_comms_team`, oldest first. Skip if none.

   **Most common notes:** the top three from `most_common`, as "Times (TIM-1): 6".

   **What reviewers corrected:**
   - Overruled: group `overruled` by rule, one line each with a short quote. Two or more for one rule is
     worth a look.
   - Missed (`reviewer_added`): one line each. Say which rule each belongs to if one fits, or "new rule?".
   - "Fine here" exceptions: count only, unless one rule has several.

   **Proposals** (only those the record supports), numbered:
   - each `ready_to_promote`: "Mark X as suitable for human-relayed feedback: right N% of the time over N decisions."
   - each `ready_to_decide`: "Decide X: reviewers accepted it N%. Suggest: feedback for manual relay | off."
   - each `consider_turning_off`: "Turn off X, or rewrite it: right only N% of the time."
   - each missed item that keeps coming up: "Teach the checker: ..." (the add-case skill does this).

   **Website:** if `Review/Website check.html` exists, one line: when it ran and how many things to fix.
   If it's more than a month old or missing, offer "check our website". Skip otherwise.

   **Untouched notes:** `notes_left_unreviewed`. If it's more than half, say that untouched notes don't
   tune the rules, and that replying "No" or "Fine here" takes a second.

3. In a conversation, ask which proposals to apply. Apply each yes with `house_style` and the proposal's
   `do` (for example `decide: {"ACR-1": "active"}`), then confirm in one line.
4. In an existing scheduled run, leave the summary in the run report. Do not query or use a mailbox,
   create a draft, send an email, or change task settings.

Keep it under a screen. Link the dashboard file by name: `Review/Review dashboard.html`.
