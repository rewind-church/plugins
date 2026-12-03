---
name: house-style
description: >
  This skill should be used when someone wants to see or change the church's house style for copy review:
  "go through the house style decisions", "what style choices are waiting", "turn on the en dash rule",
  "stop flagging all caps", "make this rule go to senders", "update our address", "our service times are
  9 and 11", "what rules do we check", or "change the house style".
metadata:
  version: "0.1.0"
---

# House style

The house style is the `House Style` folder in the review folder: the church's rules, voice, brand, names,
facts and examples. The comms team owns it. This skill shows it and changes it through the
`copy-review-engine` tools, so the files stay valid and every change is logged.

Use plain words. Say "reaches senders", "reviewers only" and "off", not the state names.

## Show it

Call `house_style` with the workspace and `list_rules: true`. Answer what was asked. For "what do we check",
group the rules by the scorecard (accuracy, mechanics, house style, voice, design) in a few lines each, and
say how many reach senders.

## Decide pending style choices

`pending_policies` lists rules waiting on a team decision (for example "En dash in verse ranges",
"Ministry names capitalized as titles"). Walk through them one at a time:

1. Say what the rule checks in one plain sentence, with a before and after example from its cases or
   guidance.
2. If `rule_stats` has a record for it, add one line: how often reviewers accepted it.
3. Ask: reach senders, reviewers only, or off. Offer "skip for now".
4. Save each answer right away with `house_style` and `decide: {rule_id: active | reviewer_only | off}`.

Minor rules (fonts, colors, layout) can only go to reviewers or be off. Don't offer "reaches senders" for
them. When done, list what changed in one line each.

## Change a rule

For "turn on", "turn off", "stop flagging" or "send this to senders": find the rule with `list_rules`,
confirm which one in a few words if it's ambiguous, then `decide`. Say what will happen from the next review
on. A rule set to reach senders only does so for style notes; only the engine's own fact checks (weekday,
Bible reference, link, QR code) ever send a piece back.

## Facts

The church's facts are the source of truth the checker compares every piece against: street address, city,
other campuses, phone numbers, public email addresses (and whether that list is complete), room names,
regular service times and the events page. Save changes with `house_style` and `facts`, for example
`{"service_times": ["9:00am", "11:00am"], "phones": ["555.123.4567"]}`. A list replaces the old one, so
include everything that should stay. Never add a personal phone number or address.

## Names, profile, voice, brand

- Church name, short name, email signature, website, email domain, Bible translation: `details`.
- Voice, brand colors and fonts, names and the word list are files in the `House Style` folder
  (`voice/profile.md`, `brand.yaml`, `names.yaml`, `vale/config/vocabularies/House/accept.txt`). Edit them
  only when asked, keep the file's format, and say which file changed.
- To teach the checker an example, use the add-case skill.

Changes apply on the next review, on every computer that shares the folder.
