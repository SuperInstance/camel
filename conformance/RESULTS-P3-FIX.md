# RESULTS-P3-FIX — fix for the VERIFIER_BUG of `RESULTS-P3.md` §7.1 (task cam-06)

Scope: `camel/crates/camel-cam-core/` (0.1.1 → 0.1.2),
`camel-umbrella/camel/` (0.1.1 → 0.1.2), `camel/tools/fuzz_diff.py`,
`camel/results/fix-*.json`, this file. No fixture, no `heldout`, no
`SPEC.md`, no prompt file and no P2 file was modified. No publish, no git
operation.

Evidence labels follow `camel/SPEC.md` §"Evidence labels":
`[proved]` = finite checks actually run here; `[measured]` = numbers
measured on this machine; `[design]` = a choice, not an observation.

## 1. Discovery credit

The defect was found by **differential fuzzing against an independent
oracle** — task cam-05's `camel/tools/fuzz_diff.py`, which compares the
Python oracle of `camel/tools/gen_pairs.py` against the published
`camel-cam-core` 0.1.1. It surfaced as 300 disagreements over 50,000
pairs (100 `VERIFIER_BUG` + 200 `AMBIGUOUS`) collapsing to 5 unique
minimal repros, all in one input class: a **non-simple stock polygon**
(`RESULTS-P3.md` §7.1 / §7.2). No hand-written or hand-tuned case
produced it; the corpus is generated. `[measured]`

## 2. The defect

`camel/crates/camel-cam-core/src/verify.rs` decided cut containment with
a convex fast path gated on `ring_is_convex` alone:

```rust
let stock_convex = ring_is_convex(&pair.stock).unwrap_or(false);
```

"Consistent turn signs ⇒ convex ⇒ contained in the intersection of the
edge half-planes" holds only for a **simple** polygon. For a
self-intersecting ring — a pentagram-ordered stock has all-consistent turn
signs but its interior is *not* the intersection of half-planes — the
fast path returned "contained" **without any crossing test**, so the
verifier accepted cuts that leave the stock.

§4.2 item 5 requires simplicity of the **outline**, the **holes** and the
**forbidden** regions — **never of the stock** — so a non-simple stock is a
legal input and the shortcut is unsound on it. `[proved]` (read of the
grammar; see `RESULTS-P3.md` §7.1)

## 3. The fix

Option (c) of the three `RESULTS-P3.md` §7.1 candidates was taken: keep
the shortcut, but require the stock to be simple. In **both** crates
(`camel-cam-core` and the umbrella's vendored copy), the gate is now:

```diff
-        let stock_convex = ring_is_convex(&pair.stock).unwrap_or(false);
+        // The convex containment fast-path is only sound for a SIMPLE stock:
+        // consistent turn signs do not imply half-plane containment when the
+        // outline self-intersects (a pentagram-ordered ring has all-consistent
+        // signs but its interior is not an intersection of half-planes). Any
+        // error fails closed to the slow path.
+        let stock_convex = polygon_is_simple(&pair.stock).unwrap_or(false)
+            && ring_is_convex(&pair.stock).unwrap_or(false);
```

* `camel/crates/camel-cam-core/src/verify.rs:501`
* `camel-umbrella/camel/src/verify.rs:499`

The two edited regions are byte-identical. `[proved]` (`diff`)

Properties of the fix:

* **Fail-closed.** `polygon_is_simple` returns `Result`; any `Err`
  (arithmetic overflow, degenerate input) is mapped to `false`, so the
  fast path is skipped and the exact slow path decides. `[proved]`
* **Order preserved.** `polygon_is_simple` is evaluated first and
  `&&` short-circuits, so no new code path or check ordering is
  introduced; the pinned §4.2 check order and all violation codes are
  unchanged. `[proved]`
* **No import change.** `polygon_is_simple` was already imported in both
  files (`camel-cam-core/src/verify.rs:7`, umbrella `verify.rs:6`).
* **No new dependency.** `camel-cam-core` still depends only on
  `camel-exact` (path dep); the umbrella still vendors byte-identical
  copies of `geom.rs` / `rat.rs` (`diff` → identical). The umbrella's
  zero-dependency story is intact. `[proved]`
* **Option (a) was rejected on purpose.** Reporting
  `NonSimpleOutline` for a non-simple stock would change the grammar
  reading (§4.2 item 5 never requires stock simplicity) and would shift
  the violation code of a legal input. The stock stays legal; the only
  violation on the repros is `CutOutsideStock`.

## 4. Regression tests

New file `tests/nonsimple_stock.rs` in **both** crates, byte-identical
except the `use` line (`camel_cam_core` vs `camel`):

* `camel/crates/camel-cam-core/tests/nonsimple_stock.rs` (322 lines)
* `camel-umbrella/camel/tests/nonsimple_stock.rs` (322 lines)

The five minimal repro pairs are embedded **inline** as `concat!` consts
(`REPRO_NOTCH_A/B/C`, `REPRO_AMBIGUOUS_TO_TIP`,
`REPRO_AMBIGUOUS_ALONG_EDGE`) rather than read from
`camel/results/repros/` at test time, so both crates stay self-contained
and publishable and the umbrella mirror stays byte-comparable. `[design]`

| Test | Line | Asserts |
|---|---|---|
| `nonsimple_stock_notch_cuts_are_rejected` | 208 | the 3 `VERIFIER_BUG` repros → `Reject`, primary `CutOutsideStock`, **exactly one** violation each |
| `ambiguous_fill_convention_pinned` | 230 | the 2 `AMBIGUOUS` repros → `Reject`/`CutOutsideStock` (the observed slow-path outcome, pinned) |
| `simple_convex_stock_still_accepts` | 238 | the golden rectangle stock still accepts — the fast path is undisturbed for simple convex stocks |

The AMBIGUOUS pair is **not** a grammar decision: §4.2 defines neither the
interior of a self-intersecting stock nor a fill convention, so the
crate's **own** documented rule decides — `segment_in_closed_polygon`
(SPEC.md §3 item 11: endpoints not `Outside` **and** no proper
transversal crossing). Both AMBIGUOUS repros satisfy that rule as
*rejections*, i.e. `Reject`/`CutOutsideStock`. The test therefore
**pins the observed slow-path outcome** and is named
`ambiguous_fill_convention_pinned`; the rule was **not** redesigned.
`[design]`

The 3 `VERIFIER_BUG` repros are convention-independent: their cut
segments leave the star through a region whose winding number is 0, so
they are outside under **every** fill convention (nonzero *and* even-odd).
Verified with an independent exact-`Fraction` computation, not with the
crate under test. `[proved]`

## 5. Test results [measured]

| Suite | Command | Result |
|---|---|---|
| `camel/` workspace, debug | `cargo test` | all targets pass, incl. the 3 new tests |
| `camel/` workspace, release | `cargo test --release` | all targets pass, incl. the 3 new tests |
| `camel-umbrella/camel/`, debug | `cargo test` | all targets pass, incl. the 3 new tests |
| `camel-umbrella/camel/`, release | `cargo test --release` | all targets pass, incl. the 3 new tests |

`cargo fmt --all` was applied to both crates; the tree is fmt-clean.

## 6. Differential re-verification [measured]

The fuzzer was extended (stdlib only, still parses under `ast.parse`) with
`--tag NAME` (so cam-05's `fuzz-*.json` artifacts are untouched) and
`--replay-repros DIR` (replays every `.pair` in a directory against the
oracle + verifier). `camel/tools/fuzz_diff.py:2256`, `:2496`, `:2501`.

### 6.1 The five repros

| Binary | Result | Artifact |
|---|---|---|
| **NEW 0.1.2** | 5 repros, **0 differences** (all `Reject`/`CutOutsideStock`) | `camel/results/fix-replay-repros.json` |
| OLD 0.1.1 (baseline) | 5 repros, **5 differences** (all 5 wrongly **accepted**) | `/home/proart/fuzz-work/fixold/fixold-replay-repros.json` |

### 6.2 Re-sweep and controls

| Corpus | OLD 0.1.1 | NEW 0.1.2 |
|---|---|---|
| 5,000 pairs, seeds 1–10, 500/seed, chunk 1000 | **30 disagreements** (`VERIFIER_BUG` 10 + `AMBIGUOUS` 20), 11.457 s, 436.41 pairs/s | **0 disagreements**, 11.362 s, 440.06 pairs/s |
| 2,000 pairs, seeds 500–503, 500/seed | (not run on old) | **0 disagreements**, 4.483 s, 446.13 pairs/s |
| 2,000 pairs, seeds 101–108, 250/seed | **0 disagreements**, 4.524 s, 442.09 pairs/s | **0 disagreements**, 4.554 s, 439.17 pairs/s |
| 720 fixture replay (P2 480 + held-out 240), every run | 0 differences | 0 differences |

The OLD baseline was produced by building the **published 0.1.1** crate
offline from the registry cache into `/home/proart/fuzz-work/old011/`, so
the A/B comparison is 0.1.1-as-published vs 0.1.2-as-patched.

The 30 old disagreements are exactly the expected residue of the 5,000-pair
window: the 50,000-pair sweep found 100 `VERIFIER_BUG` + 200
`AMBIGUOUS`, and the disagreements sit at local index 407 (`VERIFIER_BUG`)
and 412/422 (`AMBIGUOUS`) of each 500-pair seed — 10 seeds × 1 VB = 10,
× 2 AMB = 20. The NEW binary finds **0** on the identical corpus.

Control C (seeds 101–108, per-seed 250) uses a seed range where the old
binary was already clean: old and new both report 0 disagreements, i.e.
the fix removes exactly the disagreement class it targets and changes
nothing else on previously-clean inputs. Control B (seeds 500–503) is the
independent-seed range of `RESULTS-P3.md` §8a. `[measured]`

### 6.3 Artifacts

`camel/results/fix-summary.json`, `fix-replay-repros.json`,
`fix-fixture-replay.json`, `fix-resweep-chunk-0000..0004.json`,
`fix-resweep-summary.json`, `fix-resweep-fixture-replay.json`,
`fix-control-chunk-0000..0001.json`, `fix-control-summary.json`,
`fix-control-fixture-replay.json`, `fix-control-clean-chunk-0000..0001.json`,
`fix-control-clean-summary.json`, `fix-control-clean-fixture-replay.json`.

## 7. Other call sites — audited, no other call sites

* `ring_is_convex` has exactly **one** call site per crate: the stock
  fast-path gate fixed above (`camel-cam-core/src/verify.rs:502`,
  umbrella `verify.rs:500`). `[proved]`
* `camel/crates/camel-exact/src/geom.rs` and the umbrella's vendored
  `src/geom.rs` (byte-identical to each other) contain **no** convex
  shortcut at all — `grep convex` over `camel-exact/src/` returns
  nothing. The exact geometry library carries no instance of the
  assumption. `[proved]`
* `polygon_is_simple` is used for outline / holes / forbidden regions in
  both crates and is untouched; the stock is the only new use. `[proved]`

## 8. Version and changelog

| Crate | Version | Changelog |
|---|---|---|
| `camel/crates/camel-cam-core` | 0.1.1 → **0.1.2** | `CHANGELOG.md` (new) |
| `camel-umbrella/camel` | 0.1.1 → **0.1.2** | `CHANGELOG.md` (new) |

Both changelogs carry the same `### Fixed` entry, verbatim and identical
in both files. No publish was performed (the root publishes 0.1.2 for
both crates).

## 9. Limits

* Agreement on 5,000 generated pairs is **evidence, not proof** of
  equivalence; it bounds nothing outside the generated corpus. `[design]`
* The old baseline was rebuilt from the published 0.1.1 sources, not the
  upstream registry tarball; it is the same source but a local build.
* The two AMBIGUOUS repros are pinned to the crate's documented
  `segment_in_closed_polygon` rule; if the grammar later defines a fill
  convention for non-simple stocks, those two expectations must be
  revisited (the `VERIFIER_BUG` three are convention-independent).
* Throughput is measured on one machine, single process, with the oracle
  in Python — a property of the harness, not of the verifier.
* The 50,000-pair sweep was **not** re-run after the fix; the re-sweep was
  5,000 pairs over the same seed range that contained every disagreement,
  plus two independent controls.
* Nothing was published and no git operation was performed.

## 10. Commands [measured]

```
cd camel && cargo build --release
cd camel && cargo test && cargo test --release
cd camel-umbrella/camel && cargo test && cargo test --release
cd camel && cargo fmt --all

# 0.1.2 binary vs the five repros
cd camel && python3 tools/fuzz_diff.py --total 0 --tag fix --out results \
    --replay-repros results/repros --verifier camel/target/release/camel-verify

# 5,000-pair re-sweep on the seeds that contained the disagreements
cd camel && python3 tools/fuzz_diff.py --total 5000 --per-seed 500 \
    --seed-start 1 --chunk-size 1000 --out results --tag fix-resweep \
    --work /home/proart/fuzz-work/fix-resweep --verifier camel/target/release/camel-verify

# controls
cd camel && python3 tools/fuzz_diff.py --total 2000 --per-seed 500 \
    --seed-start 500 --chunk-size 1000 --out results --tag fix-control \
    --work /home/proart/fuzz-work/fix-control --verifier camel/target/release/camel-verify
cd camel && python3 tools/fuzz_diff.py --total 2000 --per-seed 250 \
    --seed-start 101 --chunk-size 1000 --out results --tag fix-control-clean \
    --work /home/proart/fuzz-work/fix-cc --verifier camel/target/release/camel-verify
```

The same re-sweep and control-C commands were run against the 0.1.1
baseline binary with `--out /home/proart/fuzz-work/fixold` and
`--verifier /home/proart/fuzz-work/old011/target/release/camel-verify`.
