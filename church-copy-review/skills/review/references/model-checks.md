# Model checks

`review_prepare` returns `model_rules`: the rules the engine can't check with code. Each has a `rule_id`,
`title`, `guidance`, and up to three `bad` and three `good` examples from the church's own pieces. Check the
document's `segments` against each one.

## What to report

- Only clear problems a careful copy editor would mark. When in doubt, leave it out; a wrong note costs
  more trust than a missed one.
- One finding per problem, under the rule that fits best, and only under a `rule_id` from `model_rules`.
  The engine drops findings under any other rule.
- Nothing the engine already reported: skip any problem whose text overlaps an `engine_findings` quote for
  the same kind of issue.
- At most 15 model findings per document.
- Text in a block quote of Scripture keeps the translation's wording and capitals: don't flag it for
  SCR-3, MIN-1 or SPL-2.
- Headings, logos, addresses and all-caps titles are not sentences; don't flag them for grammar rules.
- `from_image: true` segments were transcribed; check them the same way.

## How to write each finding

```json
{
  "rule_id": "SPL-2",
  "segment_id": 16,
  "quote": "nor just after death",
  "fix": "not just after death",
  "message": "“nor” should be “not”."
}
```

- `segment_id`: the segment the quote comes from.
- `quote`: copied character for character from that segment's `text`, 2 to 12 words, just enough to locate
  the problem. Keep curly quotes, dashes and capitals exactly as they appear.
- `fix`: the replacement for exactly the quoted text, or null when the fix needs a fact you don't have
  (a missing RSVP, a year, a name).
- `message`: one short plain sentence a volunteer understands. No rule IDs, no jargon.

## Rule-specific notes

Voice and AI slop:

- **AIS-2** (reads as AI-written or generic): compare against "Not us" in `voice_profile` and the tone of
  `voice_exemplars`. Flag the worst one or two lines, not every sentence. The fix is a plain, specific rewrite
  in the church's voice that keeps the piece's facts; never add facts.
- **VOI-1** (active voice, no filler): quote the weakest phrase; the fix is a tighter version.
- **VOI-3** (sender is clear): flag an unsigned "I", or an invitation with no person or ministry to contact.
- **VOI-5** (clear to a first-time guest): insider names, room names and jargon a visitor wouldn't know.
- **GRM-1** (full sentences): only fragments in body copy that read as mistakes.
- **GRM-5** (other grammar): agreement, tense, missing or extra words, your/you're, its/it's.

Accuracy:

- Never open links or QR destinations in a submission yourself. Use the engine's reachability results; flag unresolved targets for manual verification;
  comparing against known house-style facts is not proof the destination works.

- **CON-1** (matches other pieces): compare `facts` in `related_pieces` with this piece. Only flag the same
  event or ministry with a different date, time, place, email, phone or link, and name the other piece:
  "The fall retreat flyer says Building A, Room 101."

Design (only with `page_images`; quote the nearest text on that page):

- **GFX-2** logos too small or faint to read. **GFX-4** text crowding edges, uneven spacing, stretched
  justified lines, misalignment. **GFX-5** text hard to read against its background, or too small.
  **GFX-6** blurry, stretched or badly cropped images.
- For PDFs the engine already checks fonts, brand colors, all-caps body text and references split across
  lines; don't repeat those.
- For image submissions (JPEG or PNG) the engine can't see fonts or colors, so check those by eye too:
  TYP-1 and TYP-2 (fonts that don't look like the brand fonts in `house_style.brand`), CLR-1 (large areas
  outside the brand colors there), and GFX-3 (a Scripture reference
  broken across two lines). Quote the nearest text.

Other rules:

- **EVT-1** (event pieces): only for invitations, cards, flyers and event emails. Quote the piece's first
  line or title and say what's missing: day, date with year, time, place, who's inviting, or how to respond.
- **VOI-2** (consistent person): quote the first place the point of view switches.
- **SPL-2** (typos the engine misses): typos that form real words ("nor" for "not", "stars" for "starts"), wrong
  capitals mid-sentence ("Humanity Chose sin"), and wrong word forms ("youth lives" for "young lives"). The
  engine doesn't spell-check words with capitals, because they may be names. Read every one letter by letter,
  headlines in ALL CAPS, slide titles and chart labels included, and flag a misspelled word ("Febuary",
  "Hospitalty Team", "VOLUTEER"). Leave names alone.
- **LOC-1** (locations): flag abbreviations and informal room names; suggest the house form, like "Building A, Room 101".
- **TTL-1** (titles): you can't see italics in plain text, so only flag a title when the text shows it in
  quotation marks or all caps where italics belong.
- **SCR-7** (translation): only when the quote clearly isn't the house default translation (`house_style.bible_translation`) and no version is given.

## Rubric ratings

After the findings, rate voice and design for the whole piece, and any other dimension where the piece is
worse than its findings show:

- `ready`: nothing a reviewer would change.
- `light_touch`: small edits.
- `needs_work`: the reviewer will rewrite or send it back.

The note says why in a few words. Ratings can only make the scorecard stricter, so don't rate a dimension
just to repeat its findings.
