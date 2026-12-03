# Intake for the folder-only pilot

Only use this reference when the request explicitly selects folder-only intake and names or selects one
review workspace. No Outlook connector calls, mailbox fallback, Outlook drafts, email sends, or recipient
inference are allowed. A direct review takes only the named or attached file.

1. Call `pending_submissions` for the selected workspace. Review only the files it lists in
   `Submissions/`, one at a time, through “Review one file” in the parent skill.
2. Call the engine in `mode: "direct"`. Do not pass sender details or a mail thread key. Being a file's
   creator or last modifier does not establish who submitted it or who may receive any findings.
3. Report failed or unreadable files by filename with the next action. If the run's state is uncertain,
   ask the reviewer to reconcile against the review log and existing review copy; do not assume the
   presence of an input file means it was processed. Do not automatically poll or reopen other folders.
