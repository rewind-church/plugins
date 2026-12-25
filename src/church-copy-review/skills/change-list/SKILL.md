---
name: change-list
description: >
  This skill should be used when a comms reviewer has finished a review copy and says
  "make the change list", "I'm done reviewing", or runs /change-list on a
  file named like "... - review r1.docx" or "... - review r2.pdf".
metadata:
  version: "0.1.0"
---

# Change list

Turn a finished review copy into a clean, numbered change list for the designer, and record the reviewer's
decisions so the checker learns from them.

1. Find the review copy: the attached file, the one the reviewer names, or the newest file in `Review/`
   whose name contains "- review r" (or ends in "- review" before the file type, on older copies). Ask only if there are several and the reviewer didn't say which.
2. Call `change_list` with `review_copy_path` and the workspace (the review folder).
   - `engine_unavailable` → say the review engine isn't running on this computer, then follow the setup
     skill to find and fix the problem.
   - An error saying it isn't a review copy → say so in one line; the file has to be one this plugin made.
3. If the result has `status: "needs_classification"`, read each reply in `replies` against its comment,
   quote and `earlier_replies` ("Disagree" after "Leave it" means the note was right), and decide what the reviewer meant: `overrule` (the comment was wrong), `exception` (the rule is
   right in general but this piece is a deliberate exception: "it's the event's name", "the brand uses caps
   here"), `accept` (agrees), `change` (wants a change but gives their own instruction, or asks for
   something else to be changed or checked), or `note` (needs nothing done, such as "thanks").
   Call `change_list` again with `reply_verdicts` `{reply_id: verdict}`. Ask the reviewer only if a reply
   could honestly mean either. `status: "retry"` → the file is open in Word: ask them to close it, then
   run again.
4. If `conflicts` is not empty, show them first, plainly: the quoted text, where it is, and the instructions. Ask the
   reviewer which one to keep, then tell them to fix that item in the change list file before sharing it.
5. Report briefly:
   - The scorecard from the review (`scorecard`), one short line: "Accuracy: Needs work | Voice: Light touch ...".
   - Where the change list is (`change_list_file`) and how many items it has.
   - What the reviewer decided: accepted, already fixed, overruled, "fine here" exceptions, untouched, and
     how many they added. Untouched notes stay on the change list but don't tune the rules.
   - Any `other_replies`: quote them, because they aren't on the change list.
   - Only if they overruled a note or added one: "Your overrules and additions were saved as draft cases for
     tuning."
6. Show the change list text (`change_list`) so the reviewer can check it before sending it on.

Never edit the change list's wording yourself unless the reviewer asks. Do not contact the designer or
create a mail draft; the reviewer shares the finished list.
