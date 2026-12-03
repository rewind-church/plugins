---
name: add-case
description: >
  This skill should be used when someone on the comms team wants to teach the reviewer, such as
  "add a case", "this should have been flagged", "it flagged this but it's fine", "remember this example",
  "teach it", or runs /add-case with a piece of text.
metadata:
  version: "0.3.0"
---

# Add a case

Save a good or bad example so the checker learns.

1. Work out three things from what the person said, asking only for what's missing:
   - **The text**: the exact words, as short as still makes sense.
   - **Good or bad**: bad means the checker should flag it; good means it shouldn't.
   - **The rule**: call `house_style` with `list_rules: true` and match it to one of those rules. If nothing
     fits, use `unassigned` and say so.
2. For a bad example, include the corrected text as `fix` when it's clear.
3. Call `add_case` with `rule_id`, `polarity`, `text`, `fix`, a one-line `note` in the person's words, and
   the workspace (the review folder).
4. Confirm in one line:
   - `in_use: true` → "Saved to your house style. It's used from the next review."
   - otherwise → "Saved as a draft [good/bad] example for [rule title]; whoever maintains the house style
     can add it."
