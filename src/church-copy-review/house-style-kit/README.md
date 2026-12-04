# Set up your church’s House Style

In Cowork, choose your review folder and say **set up copy review**. Setup
copies the starter `House Style` folder into the review folder. If `House Style`
already exists, setup keeps your files and never replaces them. Setup doesn't
configure Outlook.

1. Fill in `profile.yaml` with the names and writing conventions you use. To have **check our website**
   read more than your website (an app site, a second domain), list them under `references`.
2. Add approved public information in `facts.yaml`, fonts and colors in
   `brand.yaml`, and spellings in `names.yaml`. Leave unknown facts blank.
3. Add approved writing examples to `voice/exemplars.md`. Start with material
   your team can share with its AI provider; the starter contains no credentials.
4. Keep the starter rules and rubric together. Quote the state `"off"` and
   words such as `"YES"` in YAML. The loader otherwise reads them as booleans.

See the README inside `House Style` for every file and who edits it.

## Validate or initialize outside Cowork

[house-style.v1.schema.json](./house-style.v1.schema.json) is a JSON Schema
(Draft 2020-12) for the folder's structured YAML. Its top-level keys are the
YAML file names; definitions such as `#/$defs/profile`, `#/$defs/settings`
and `#/$defs/caseFile` describe individual parsed files. Custom Vale rule
files and the voice documents are not part of this schema.

Run the helper from the plugin folder with Python 3.10 or higher. It reads
the starter from `copy-review-engine.mcpb` next to this folder, uses only the
Python standard library, and will not overwrite an existing `House Style`
folder:

```sh
python3 house_style.py init "/path/to/Comms Review"
```

For validation, install PyYAML and jsonschema in your Python environment:

```sh
python3 -m pip install 'PyYAML>=6,<7' 'jsonschema>=4.18,<5'
python3 house_style.py validate "/path/to/Comms Review/House Style"
```

On Windows use `py -3` in place of `python3`. The validator is read-only
and works offline after dependencies are installed. It reports wrong types,
unknown fields, duplicate YAML keys, and missing or duplicate rule
references. YAML aliases are not supported by this validator.
It does not check brand content, run a document review, or configure any
mailbox or link-checking policy.
