# Church Copy Review engine source changes

The engine's source of truth is the private Church Copy Review repository, which now includes these
changes. The bundle here (0.4.1) is built from it with `scripts/pack-church-copy-review.py`, so the same
source gives the same archive. `engine-source.patch` is kept as the reviewable record of the 0.4.1 engine
changes (Outlook intake and the bounded link checker), measured from the bundle at marketplace commit
`98706e14c1115fcfbdac5121d97115f0ae448db1`. After it, the rebuilt bundle also corrects the setup check's
link message and generates the warm-up tool list from the live server, so the two can't disagree.

Don't edit the bundle in this repository by hand: change the engine source, rebuild, and copy
`dist/church-copy-review/` here.

To rebuild the bundle as it was at commit 98706e1 plus the patch:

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
