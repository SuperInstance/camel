# `camel/tools/` — P2 generator and oracle

`gen_pairs.py` builds the P2 fixture corpus and checks it against the Rust
verifier. Pure Python 3 standard library (`argparse`, `hashlib`, `json`,
`os`, `random`, `subprocess`, `sys`, `time`, `fractions.Fraction`).

## Run

```bash
cd .research-cache
cargo build --release --manifest-path camel/Cargo.toml
python3 camel/tools/gen_pairs.py --seed 42 --out camel/fixtures/p2 \
    --valid 240 --invalid 240
python3 camel/tools/gen_pairs.py --seed 20261229 --out camel/fixtures/heldout
```

Flags: `--seed` (42), `--out` (`camel/fixtures/p2`), `--valid` (120),
`--invalid` (120), `--check`/`--no-check` (check on),
`--verifier` (`camel/target/release/camel-verify`), `--report`
(`camel/results/p2-results.json`). Exit code 0 iff every check passes.

The default `--out` is `camel/fixtures/p2`, not `camel/fixtures`: the D1
fixture set already occupies `camel/fixtures/{valid,invalid,manifest.tsv}`
and P2 must not disturb it.

## What the oracle checks independently

The oracle is written from `camel/SPEC.md` / `AGENT-PROMPTS.md` §4, not
transliterated from the Rust source, and never shells out to Rust:

- own strict parser for the `camel/cam-pair@0` grammar (canonical rationals,
  section order, counts, trigger ordering, limits sanity);
- own exact predicates on `fractions.Fraction`: `orient`,
  `point_in_polygon`, `segments_intersect`, `polygon_is_simple`,
  `polygon_area_sign`, segment-in-polygon and segment-hits-region;
- own `hashlib.sha256` digest over the canonical prefix (lines 1-10);
- the 15 violation codes of §4.2 in the pinned check order.

Every fixture is asserted against its by-construction label before it is
written; the run aborts with the offending text on disagreement. The Rust
cross-check then compares verdict, primary code and digest for every file.

## What the generator does NOT cover

3D geometry, arcs and curves, tool radius / tool compensation, inverse
kinematics, material removal, machine dynamics, collision, g-code output,
and any non-axis-aligned stock orientation. Valid fixtures are planar
polygon pairs only.
