# Church Copy Review engine source changes

The marketplace distributes the engine as an MCP bundle. `engine-source.patch`
is the reviewable source delta from the bundle at marketplace commit
`98706e14c1115fcfbdac5121d97115f0ae448db1`. Its original SHA-256 is
`12f402ad9a85b9a430a92204a3cf4fa05a42316d6e2f5548cba0131433320839`.

Apply these source changes to the authoritative engine build before producing
a future release. Do not regenerate from an older build tree and lose the fixes.
To rebuild this particular marketplace bundle from its recorded baseline:

```sh
repo="$(pwd)"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
git show 98706e14c1115fcfbdac5121d97115f0ae448db1:church-copy-review/copy-review-engine.mcpb > "$scratch/base.mcpb"
unzip -q "$scratch/base.mcpb" -d "$scratch/engine"
(cd "$scratch/engine" && git apply --check "$repo/maintainers/church-copy-review/engine-source.patch" && git apply "$repo/maintainers/church-copy-review/engine-source.patch")
python3 scripts/pack-church-copy-review.py "$scratch/engine" "$scratch/rebuilt.mcpb"
python3 church-copy-review/house-style/house_style.py check-bundle "$scratch/rebuilt.mcpb"
```

Archive member order and timestamps are deterministic. ZIP compression can
differ across zlib versions; compare extracted member names and contents in
that case. The automated tests run against the engine extracted from the
actual committed archive, not an unrelated checkout. The marketplace still
requires a native Cowork install and a dedicated test mailbox to qualify a
live rollout.
