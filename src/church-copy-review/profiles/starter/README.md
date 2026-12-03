# House Style

This folder is your church's house style: the rules, voice, brand and examples Church Copy Review checks
against. It lives in your review folder so the comms team can edit it. Changes apply on the next review;
there's nothing to install.

| File | What it's for | Who edits it |
| --- | --- | --- |
| `profile.yaml` | Your church's name, the team name that signs emails, website, staff email domain, default Bible translation | Setup fills it in |
| `voice/profile.md` | How you sound, in a page | Comms lead |
| `voice/exemplars.md` | Short approved passages Claude uses as the model | Comms team, as pieces are approved |
| `rules.yaml` | Every rule: on or off (`state`), whether it reaches senders, its wording | Comms lead |
| `brand.yaml` | Approved fonts and colors (empty lists skip those checks) | Comms lead |
| `facts.yaml` | Your address, phone numbers, public emails, room names and service times: the source of truth every piece is checked against | Comms lead ("update our facts") |
| `names.yaml` | Names that must be spelled one way, acronyms readers know | Anyone on the team |
| `vale/config/vocabularies/House/accept.txt` | Words the spell checker should accept, one per line | Anyone on the team |
| `cases/` | Good and bad examples per rule; "teach it" adds to these | Claude, when you say "teach it" |
| `settings.yaml` | Rounds with a sender, how many fixes per email, accuracy targets | Comms lead |
| `rubric.yaml` | The five scorecard questions and which rules feed each | Rarely |

## Making it yours

1. Fill in `voice/profile.md` and paste three or four approved pieces into `voice/exemplars.md`.
2. Add your fonts and colors to `brand.yaml`.
3. Fill in `facts.yaml` (or say "update our facts"). Then read through `rules.yaml` and turn off
   (`state: "off"`) anything your guide doesn't follow, or say "go through the house style decisions". A few rules
   start off because they depend on your choices: phone format (PHN-1), your name's spelling (NAM-1),
   staff email domain (EML-1) and church-management links (URL-2).
4. Add ministry and event names to `names.yaml` and your own words to `accept.txt`.

Write `state: "off"` with the quotes; a bare `off` is read as false.
