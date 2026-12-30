# RESULTS-P2 — deterministic pair generator, independent Python oracle, Rust cross-check

Task cam-04 (P2). Scope: `camel/tools/gen_pairs.py`, the `camel/fixtures/p2/`
corpus, the Rust cross-check, and the held-out set. No Rust source, `SPEC.md`,
prompt file, D1 fixture, or `camel/{DESIGN,RESEARCH}.md` was modified. [proved]

## 1. Deliverables

| Path | What | Size |
|---|---|---|
| `camel/tools/gen_pairs.py` | P2 generator + independent oracle + Rust cross-check | 2331 lines, stdlib only |
| `camel/tools/README.md` | how to run, what the oracle checks, what is not covered | 48 lines (<= 60) |
| `camel/fixtures/p2/` | generated corpus + `manifest.tsv` | 480 `.pair` + 1 manifest |
| `camel/fixtures/heldout/` | held-out set, seed 20261229 (default 120/120) | 240 `.pair` + 1 manifest |
| `camel/results/p2-results.json` | machine-readable results | — |

## 2. Corpus statistics [measured]

Seed 42, `--valid 240 --invalid 240` → **480 fixtures** (>= 400 required).

- Valid: 240. Invalid: 240, spread over all **15 violation codes**, 16 each
  (>= 8 each required).
- Valid families (count): `valid_rect_rect` 60, `valid_rect_lshape` 60,
  `valid_rect_notch` 40, `valid_clipped_rect` 20, `valid_clipped_lshape` 20,
  `valid_clipped_notch` 20, `valid_100moves` 20.
- Valid richness (P2 targets in brackets): with >= 1 hole **216/240 = 0.900**
  [>= 0.80]; with >= 1 forbidden region **180/240 = 0.750** [>= 0.50]; with
  >= 1 trigger **180/240 = 0.750** [>= 0.50]; with exactly 100 moves **20**
  [>= 10]. Move counts 10-14 (and the 100-move family); holes 0-4; forbidden
  0-3; triggers 0-6 — all inside the P2 ranges.
- Valid fixture rationals use denominators only in {1, 2, 4, 5, 10}; every
  rational is reduced. [proved]
- `manifest.tsv` header is exactly
  `fixture_id\tpath\texpected_verdict\texpected_code\tfamily`, sorted by
  `fixture_id`, 480 rows, every `.pair` file listed exactly once, no extra
  files. [proved]

## 3. Determinism [measured]

Tree digest = sha256 over sorted `sha256(file)  relative/path` lines.

| Run | Tree digest |
|---|---|
| `--seed 42` (written corpus) | `6acd927778a1175ad44caa4ebd850a0ea4c6121f749820b085074d878aa6ea0d` |
| determinism run 1 | identical |
| determinism run 2 | identical |
| determinism run 3 | identical |
| `--seed 43` | `7887ce7968218b75c783f007ae7d9f0d4df4ad4ed0422f3dfb64ad871466cbcf` (differs) |

Three runs into three separate directories give byte-identical trees; a
different seed gives a different tree. No `hash()`-order dependence, no
`time`, no `uuid`, no set iteration in any output path. [proved]

## 4. Oracle vs by-construction labels

The generator asserts `oracle(text)` equals the by-construction label before
writing **any** file and aborts with the offending text on disagreement.
**480/480 agreement, 0 disagreements.** [proved]

The oracle is an independent implementation written from SPEC.md / §4 — its
own parser, its own exact predicates on `fractions.Fraction`, its own
`hashlib.sha256` digest. It never shells out to Rust.

## 5. Rust cross-check (the headline result)

Every one of the 480 fixtures was run through `camel/target/release/camel-verify`
and compared against the manifest.

| Metric | Count |
|---|---|
| checked | 480 |
| false accepts | **0** |
| false rejects | **0** |
| primary-code mismatches | **0** |
| digest mismatches | **0** |
| secondary-code differences (full multiset) | **0** |
| disagreements recorded | **0** |

The check compares the **full multiset** of violation codes, not only the
primary code, so a fixture whose secondary codes differ would also be caught.
Re-run independently of the generator (separate script, manifest-driven):
480 checked, 0 false accepts, 0 false rejects, 0 code mismatches, 0 digest
mismatches. [proved]

### Mismatch table (must end empty)

| fixture | oracle | Rust | adjudication |
|---|---|---|---|
| _(none)_ | | | — |

## 6. Adjudication log

**A1 — `EmptyGeometry_02` (`hole_zero_area_collinear`) carries a secondary
`NonSimpleOutline`. [proved]**
The P2 spec asks for a zero-area (collinear) hole polygon in the
`EmptyGeometry` family. A zero-area polygon is necessarily collinear, and the
closing edge of a collinear ring overlaps its first edge, so the Rust
simplicity predicate (`camel-exact/src/geom.rs`, `polygon_is_simple`, the
"no collinear fold-back or overlap" rule of §4.1) also reports
`NonSimpleOutline`. **This is not a generator-vs-verifier disagreement**: the
Python oracle independently derives the same two codes, so oracle and Rust
agree exactly. The *primary* code is still `EmptyGeometry` (pinned order,
rank 3 before rank 4) and the manifest records that. Verdict: the Rust side
is not wrong here — the two rules genuinely both fire on a degenerate
collinear ring, and §4.2's pinned order makes `EmptyGeometry` primary. The
fixture is kept because P2 explicitly requires the zero-area-hole variant.
The remaining 15 `EmptyGeometry` variants violate that rule alone.

**A2 — `MoveOutOfBounds` fixtures also tripping `CutInForbidden`. [proved]**
The first generator revision moved a move endpoint to an out-of-bounds point
while leaving the base pair's hole and forbidden regions in place; the
resulting cut segment crossed the hole, so Rust reported
`MoveOutOfBounds,CutInForbidden`. Per P2 ("construct each file so ONLY that
rule is violated"), the **generator** was wrong, not the verifier. Fix: the
`MoveOutOfBounds` base pair now carries no hole and no forbidden region, and
the limits rectangle (10,10)-(90,90) sits strictly inside the stock rectangle
(0,0)-(100,100), so an endpoint can be outside the limits and inside the stock
at the same time. After the fix all 16 `MoveOutOfBounds` fixtures carry that
code alone.

**A3 — denominators outside {1, 2, 4, 5, 10}. [proved]**
Two `DepthInvalid`/`FeedInvalid` variants used the rational `-1/3` /
`31/3`. The P2 denominator constraint is stated for the *valid* families, and
the valid set never violated it, but the two invalid variants were changed to
`-1/2` / `31/2` for corpus-wide consistency. The deliberate
`ArithmeticOverflow` rationals (`5000000000/1`, `1/10000000000`,
`2147483649/1`) and the deliberate non-canonical `4/2` schema case are
unchanged and are required by P2.

No Rust source was patched, and no expectation was weakened to match Rust:
every disagreement above was resolved by fixing the generator, or by showing
that oracle and Rust already agree.

## 7. Deviations from the P2 prompt (recorded)

1. **Default `--out` is `camel/fixtures/p2`, not `camel/fixtures`.** The
   D1 fixture set already occupies `camel/fixtures/{valid,invalid,manifest.tsv}`;
   writing P2 into `camel/fixtures` would overwrite it. The corpus root is
   `camel/fixtures/p2/`, with the manifest paths relative to that root. The
   D1 tree was verified unchanged afterwards.
2. **Default `--valid`/`--invalid` are 120/120 as specified; the shipped
   corpus was generated with `--valid 240 --invalid 240`** to reach the
   >= 400-file corpus size required by the task. The held-out set uses the
   documented defaults plus `--out camel/fixtures/heldout`.
3. `camel/results/p2-heldout-results.json` is an extra file beyond the
   prompt's list: it records the held-out run so the held-out corpus is
   reproducible and checkable.

## 8. Kills / limits

- No kill condition was triggered. No Rust↔oracle disagreement survived the
  fix rounds; A2 was a generator bug and was fixed in the generator.
- The generator never ran against a Rust side that was wrong: **no Rust
  change was needed or made**, so there is no P1 bug to report upward. [proved]
- The Python oracle is a *second* implementation of the §4 semantics, not a
  proof of them: agreement with Rust on 480 fixtures is evidence about this
  fixture set, not a general correctness claim. [proved]
- Geometry coverage is planar-polygon only: no 3D, arcs, tool radius, IK,
  material removal, or dynamics (see `camel/tools/README.md`).
- The 240 valid pairs are generated from a deterministic family function of
  the index; the seed varies scale, sizes, feeds and leads. Richness
  fractions are met by construction, not by rejection sampling, so they are
  stable across seeds by design. [design]

## 9. Commands

```bash
cd /home/proart/projects/tripartite-lfm/.research-cache
cargo build --release --manifest-path camel/Cargo.toml
python3 camel/tools/gen_pairs.py --seed 42 --out camel/fixtures/p2 \
    --valid 240 --invalid 240 --report camel/results/p2-results.json
python3 camel/tools/gen_pairs.py --seed 20261229 --out camel/fixtures/heldout \
    --report camel/results/p2-heldout-results.json
camel/target/release/camel-verify camel/fixtures/p2/valid/v0000.pair \
    camel/fixtures/p2/invalid/i0000.pair
```

Runtime (generation + full cross-check + determinism + held-out):
**14.582 s** [measured], Python 3.14.4, limit 120 s.
