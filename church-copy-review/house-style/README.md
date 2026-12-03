# Set up your church’s House Style

Download [house-style-starter.zip](./house-style-starter.zip) and extract the
`House Style` folder into the review folder your team selected in Cowork.
If `House Style` already exists, keep your current files; do not replace them
with the starter. This is the same generic starting profile as the one
installed by `/church-copy-review:setup`. Neither path configures Outlook or
changes the local engine’s MCP connection.

1. Fill in `profile.yaml` with the names and writing conventions you use.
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

Download this directory and run the helper from there with Python 3.10 or
higher. Initialization uses only the Python standard library and will not
overwrite an existing `House Style` folder:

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

## Keep the download in sync

The source for the download is `profiles/starter/` inside the MCPB. Update
that bundle first, then regenerate and check the ZIP:

```sh
python3 house_style.py build-starter ../copy-review-engine.mcpb house-style-starter.new.zip
mv house-style-starter.new.zip house-style-starter.zip
python3 house_style.py check-bundle ../copy-review-engine.mcpb
python3 -m unittest discover -s . -p 'test_*.py'
```
