# RESULTS-P3 — adversarial differential fuzz of `camel/cam-pair@0` (task cam-05)

Scope: `camel/tools/fuzz_diff.py`, `camel/results/fuzz-*.json`,
`camel/results/repros/`, this file. No Rust source, no fixture, no
`SPEC.md`, no prompt file and no P2 file was modified; `camel-cam-core`
0.1.1 was only **built** (`cargo build --release`) and read for adjudication.
No publish, no git operation.

Naming note: the cam-05 assignment directs this deliverable to
`RESULTS-P3.md`; §5 "P3" of `camel/AGENT-PROMPTS.md` is a different prompt
(the tiered fast-fail bench harness). This file reports the differential
fuzzer, as assigned.

## 1. Deliverables

| Path | What |
|---|---|
| `camel/tools/fuzz_diff.py` | the differential fuzzer (stdlib only, `gen_pairs.py` loaded as a module) |
| `camel/results/fuzz-chunk-0000.json` … `0049.json` | per-chunk checkpoint stats + disagreement records |
| `camel/results/fuzz-summary.json` | aggregate: counts, classes, throughput, every disagreement record |
| `camel/results/fuzz-fixture-replay.json` | read-only replay of the existing P2 / held-out corpora |
| `camel/results/repros/*.pair` | 5 minimal repro pairs (content-hash deduplicated) |

## 2. What was run [measured]

| Quantity | Value |
|---|---|
| Generated pairs compared | **50,000** |
| Seed sweep | seeds 1…100, 500 pairs per seed (`--per-seed 500`) |
| Chunking | 50 chunks × 1,000 pairs; each chunk writes `fuzz-chunk-NNNN.json` before the next starts |
| Wall clock | **113.65 s** (sum of the per-chunk measurements) |
| Throughput | **439.9 pairs/s** (oracle + verifier + file IO, single process) |
| Disagreements | **300** (0.60 % of pairs), **5 unique** minimal repros |
| Existing fixtures replayed | 720 (P2 480 + held-out 240) → **0 differences** |

The whole sweep fits in the ~25 min budget, so no chunked resume was
needed; the checkpoint/resume machinery is nevertheless implemented
(`--resume` skips completed chunks) and the per-chunk files are the
resume state.

## 3. Method

* **Left**: the independent Python oracle of `camel/tools/gen_pairs.py` —
  its own strict parser, its own exact predicates on `fractions.Fraction`,
  its own `hashlib.sha256` digest. It never calls Rust.
* **Right**: published `camel-cam-core` **0.1.1** through
  `camel/target/release/camel-verify` (built from `camel/crates/`).
* **Compared per pair**: verdict, primary violation code, the full ordered
  code list, and the digest for accepted pairs.
* **Yardstick**: every generated case carries a *pre-registered intent*
  (expected verdict + expected primary code) read off §4.1/§4.2 before the
  comparison, plus a topic naming the deciding section. The intent is what
  the disagreement is adjudicated against; the two implementations are never
  compared to each other alone.
* **Intent audit**: 50,000/50,000 cases had the oracle agreeing with the
  pre-registered intent (`oracle_vs_intent_mismatches = 0`) — the grammar
  reading and the oracle do not diverge anywhere in this corpus.
* **Detection path proven**: a negative control (deliberately corrupting the
  oracle's answer) makes the harness report the disagreement, classify it and
  save the repro, so a zero-disagreement run is not a silent no-op.

## 4. Generator families [measured]

| Family | Pairs | What it stresses |
|---|---|---|
| `family_random_valid` | 10,000 | `gen_pairs` valid families (`valid_params`/`build_valid_pair`): 7 valid families, 10–100 moves, 0–4 holes, 0–3 forbidden regions, 0–6 triggers |
| `family_random_invalid` | 10,000 | the 15 invalid families of `gen_pairs` (all 15 codes, by construction) |
| `boundary_*` (14 groups) | 10,000 | 86 boundary builders, one per §4.1/§4.2 threshold (table in §6) |
| `mixed_semantic` | 10,000 | 10 resealed semantic mutations of a valid pair (re-sealing exposes the semantic primary code instead of `DigestMismatch`) |
| `corruption` | 10,000 | 19 schema corruptions (byte flips, line drops, key/section reordering, whitespace, newline, encoding damage) on three bases: the P2 mutation base, a family-valid pair, and the normative golden pair of §4.3 |

Boundary groups: `boundary_limits` 1600, `boundary_rat` 1300,
`boundary_trigger` 1200, `boundary_stock` 800, `boundary_canon` 700,
`boundary_tangency` 700, `boundary_area` 600, `boundary_int` 600,
`boundary_order` 600, `boundary_hole` 500, `boundary_collinear` 400,
`boundary_simple` 400, `boundary_digest` 300, `boundary_move` 300.

## 5. Primary-code coverage [measured]

All 15 codes were produced; 20,000 pairs were accepted (the valid families
plus the accepting boundary cases).

| Code | Pairs | Code | Pairs | Code | Pairs |
|---|---|---|---|---|---|
| Schema | 11,208 | CutOutsideStock | 2,200 | ArithmeticOverflow | 1,300 |
| FeedInvalid | 4,000 | HoleOutside | 2,200 | EmptyGeometry | 1,200 |
| DepthInvalid | 2,800 | CutInForbidden | 1,900 | TriggerLead | 1,100 |
| DigestMismatch | 2,692 | MoveOutOfBounds | 1,900 | TriggerIndex | 800 |
| Discontinuity | 1,800 | NonSimpleOutline | 1,400 | TriggerDuplicate | 700 |

## 6. Boundary topics [measured] (pairs per topic)

`limits_equal_accept` 200 · `limits_equal_outside` 200 · `limits_sanity` 400 ·
`feed_limit_equal` 200 · `feed_limit_over` 200 · `lead_window_edge` 400 ·
`rat_bound` 1200 · `canonical_vs_bound` 100 · `canonical_form` 600 ·
`denominator_grid` 100 · `zero_area_hole` 300 · `zero_area_stock` 200 ·
`empty_geometry` 100 · `collinear_continuation` 100 · `collinear_foldback` 600 ·
`cut_on_boundary` 300 · `cut_crosses_stock` 300 · `cut_touch_forbidden` 400 ·
`trigger_index` 200 · `trigger_lead` 400 · `trigger_duplicate` 100 ·
`trigger_sorting` 200 · `trigger_action` 300 · `section_order` 400 ·
`counts` 200 · `digest_order` 300 · `hole_outside` 500 ·
`repeated_vertex` 100 · `int_range` 600 · `cut_zero_length` 100 ·
`layer_window` 200 · `nonsimple_stock` 300 · `nonsimple_stock_ambiguous` 200

## 7. Disagreements [measured]

**300** disagreements over 50,000 pairs, from **5** unique minimal repros
(content-hash deduplicated). No disagreement occurred outside the
non-simple-stock family; the oracle and the Rust verifier agreed on every
family-random pair, every corruption, every boundary case of the other 84
builders, and on all 720 existing fixtures.

| Class | Occurrences | Unique repros | Repro |
|---|---|---|---|
| **VERIFIER_BUG** (camel-cam-core 0.1.1) | 100 | 3 | [`repro-924e2118b500-rust_camel_cam_core.pair`](repros/repro-924e2118b500-rust_camel_cam_core.pair), [`repro-11853676665e-rust_camel_cam_core.pair`](repros/repro-11853676665e-rust_camel_cam_core.pair), [`repro-fb5adf399ba7-rust_camel_cam_core.pair`](repros/repro-fb5adf399ba7-rust_camel_cam_core.pair) |
| **AMBIGUOUS** | 200 | 2 | [`repro-e68fe3499efc-grammar_does_not_decide.pair`](repros/repro-e68fe3499efc-grammar_does_not_decide.pair), [`repro-e1f5718b4cb1-grammar_does_not_decide.pair`](repros/repro-e1f5718b4cb1-grammar_does_not_decide.pair) |
| GENERATOR_BUG | 0 | 0 | — (see §9: two generator-side faults were found by the intent audit and fixed before the sweep) |

### 7.1 VERIFIER_BUG — camel-cam-core 0.1.1 accepts cuts that leave the stock

Repro: `camel/results/repros/repro-924e2118b500-rust_camel_cam_core.pair`
(stock = self-intersecting pentagram; cut `(-7,2) → (-4,-6)`).

* §4.2 item 11: *“a cut segment is not fully contained in the closed stock
  polygon (endpoints outside, or the segment crosses the stock boundary to
  the outside)”* → the primary code must be `CutOutsideStock`.
* The cut's two endpoints are inside the stock, but the segment passes
  through a point whose winding number is 0 — outside under **every** fill
  convention (nonzero *and* even-odd). The cut therefore provably leaves
  the stock, so the rejection is not a matter of convention.
* The Python oracle (literal §4.2 item 11: no proper crossing of any stock
  edge) rejects with `CutOutsideStock`; **camel-verify 0.1.1 accepts the
  pair** and prints a digest.
* Root cause (read, not patched):
  `camel/crates/camel-cam-core/src/verify.rs` computes `ring_is_convex`
  for the stock and, if the turn signs are consistent, `segment_in_closed_polygon`
  returns “contained” **without any crossing test**. For a *simple* polygon
  “consistent turn signs ⇒ convex” holds, so the shortcut is sound; for a
  self-intersecting polygon it does not. §4.2 item 5 requires simplicity only
  of the outline, the holes and the forbidden regions — **never of the stock**
  — so such a stock is a legal input and the shortcut is unsound on it.
* **Classification: VERIFIER_BUG** (grammar decides; the Rust side is wrong).
* **Not patched** — the crate is published; root decides 0.1.2. Options for
  0.1.2, in the project's fail-closed posture: (a) require the stock polygon
  to be simple (report `NonSimpleOutline`/`EmptyGeometry` for a
  non-simple stock), (b) drop the convexity shortcut, (c) apply the shortcut
  only when the stock is simple.

### 7.2 AMBIGUOUS — the interior of a self-intersecting stock polygon

* `repro-e68fe3499efc-grammar_does_not_decide.pair`: the cut runs from the
  centre of the star to a tip, crossing exactly at the point where two star
  edges intersect. Contained under the nonzero fill, outside under the
  even-odd fill.
* `repro-e1f5718b4cb1-grammar_does_not_decide.pair`: the cut lies entirely
  along one star edge. §4.2 item 11 says *“lying on the stock boundary is
  allowed”* (favouring the Rust's accept), while the oracle's crossing test
  rejects it.
* §4.2 defines neither the interior of a non-simple stock polygon nor a fill
  convention, and never forbids one → the grammar does not decide.
  **Classification: AMBIGUOUS.** (The same input class as §7.1, but there
  the two conventions genuinely differ; in §7.1 they do not.)

## 8. Notable boundary findings where both implementations agree [measured]

These are the §4.1/§4.2 readings the sweep pinned down; each was probed at
its edge and both implementations returned the same answer.

* **Digest precedence**: a stale digest masks a `FeedInvalid` — the primary
  code is `DigestMismatch` (§4.2 order, item 3 before item 9).
* **Schema before ArithmeticOverflow**: `4294967296/2` is both
  non-canonical and above `RAT_LIMIT` → `Schema`.
* **Trigger sort key** `(at_move, action, lead_ticks)`: a duplicate
  `(at_move, action)` whose `lead_ticks` descend is a **Schema** error
  (rows not sorted), not `TriggerDuplicate`; with ascending leads it is
  `TriggerDuplicate`.
* **Zero-area stock/outline** → `EmptyGeometry` in both (the documented
  additive strictness of `SPEC.md` §5, which §4.2 item 4 does not state).
* **Degenerate cuts**: a zero-length cut inside the stock is accepted; a cut
  lying on the stock boundary is accepted; a cut touching a forbidden corner
  is `CutInForbidden` (closed sets).
* **Integer domains**: `max_lead_ticks > i32::MAX`, `lead_ticks < i32::MIN`,
  `at_move > u32::MAX` → `Schema` in both (`SPEC.md` §6).
* **Concave (simple) stock**: boundary-lying, notch-interior and
  reflex-vertex cuts all agree — the divergence of §7.1 needs a
  *self-intersecting* stock, not merely a concave one.
* `layer_z == depth`, `layer_z == 0`, zero-length rapid moves, and
  `max_feed` equality (feed == `max_feed` accepted, +1 rejected) all agree.

## 8a. Independent-seed reproduction [measured]

The same classes reproduce on a disjoint seed range (seeds 500–503,
2,000 pairs): 4 `VERIFIER_BUG` occurrences and 8 `AMBIGUOUS` occurrences,
same root cause, same repro bytes. The finding is a property of the input
class, not of a particular seed.

## 9. Generator-side faults found and fixed (GENERATOR_BUG path) [proved]

The intent audit is part of the harness, and it caught two faults in **this
fuzzer's own** cases during development (both fixed before the reported
sweep):

1. a “zero-area stock” ring that was not actually degenerate (the shoelace
   area was non-zero) → the expectation, not the implementations, was wrong;
2. a duplicate-`(at_move, action)` trigger case whose rows were unsorted
   → §4.1's sort key makes that a `Schema` case, so the expected code was
   corrected (ascending leads ⇒ `TriggerDuplicate`).

Both were re-derived from §4.1 and the affected seeds re-run; the final
sweep reports `oracle_vs_intent_mismatches = 0`.

## 10. Limits

* Agreement on 50,000 generated pairs is **evidence, not proof** of
  equivalence; it bounds nothing outside the generated corpus.
* The corpus is generated from a reading of §4.1/§4.2. Inputs the reading
  does not contemplate (e.g. the interior of a non-simple stock) can only
  be adjudicated as AMBIGUOUS, not resolved.
* The oracle is an implementation too: it can share a misreading with the
  Rust code. The fuzzer detects *divergence*; §7.1 is a case where the
  grammar text was read independently and did decide.
* `verify_text` takes a `&str`: non-UTF-8 input is outside the API
  domain (the CLI reports an I/O error instead of a verdict). No corpus
  entry relies on it.
* §4.2 does not specify the **multiplicity** of secondary codes. The fuzzer
  compares the full multiset; no multiplicity difference was observed in
  this sweep, but the grammar leaves that open.
* Throughput is measured on one machine, single process, with the oracle in
  Python — it is a property of this harness, not of the verifier.
* The published crate was **not** patched; only the existing binary was
  built. Fixing §7.1 is a 0.1.2 decision for the root.

## 11. Commands [measured]

```
cargo build --release --manifest-path camel/Cargo.toml
python3 camel/tools/fuzz_diff.py --total 50000 --chunk-size 1000 \
    --out camel/results --work /home/proart/fuzz-work
python3 camel/tools/fuzz_diff.py --total 50000 --resume   # resumes from the chunk files
```

Generator pairs are written to `/home/proart/fuzz-work/` and deleted after
each chunk; nothing outside `camel/results/` and `camel/tools/` is written.
