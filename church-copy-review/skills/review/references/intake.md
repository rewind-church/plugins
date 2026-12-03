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

## What must exist before enabling mailbox intake

This is a future acceptance checklist, not an instruction to run email tools. Do not enable inbox intake
in the pilot. A comms reviewer can select a specific email themselves and save its intended attachment
or copy into the selected folder. The plugin reviews only that saved item in direct mode. On an explicit
request, it can show a copy/paste feedback preview in Cowork; the reviewer can paste it into their known
thread. No recipient lookup, Outlook draft, or send status is involved.

- Use a specifically selected and verified review mailbox. Key intake by its stable mailbox ID plus
  immutable mailbox message ID and attachment ID (or an explicit body-copy variant), not a filename,
  display name, timestamp, or thread ID alone. Preserve a verified thread/submitter binding and durable
  per-item state for discovery, copy, completed review, draft and reconciliation. Use a durable discovery
  checkpoint with pagination and outage recovery rather than a fixed three-day window.
- A separate query for attachment-free control replies must be scoped to already bound, open review
  threads. Treat “send it on” as a request to route a document to comms, never an instruction to send an
  email or disclose material. Require the reply's verified sender to match the bound submitter.
- A later draft-only pilot must persist a stable operation ID before attempting to create a mail draft.
  On re-entry, look up the recorded draft or match the operation ID before creating anything. If identity
  or the previous outcome is uncertain, stop for human reconciliation. Drafted, manually sent and unknown
  are distinct states. `record_email_sent` is a legacy tool, never a draft receipt. Do not silently resend
  or promise exactly-once delivery. Autonomous sending is outside this pilot.
