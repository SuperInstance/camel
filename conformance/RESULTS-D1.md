# RESULTS-D1.md — task cam-03 (re-dispatch): D1 MVP build report

Date: 2026-12-29. Workspace: `.research-cache/camel/`. Prompt executed: P1
(`camel/AGENT-PROMPTS.md` §5), with the re-dispatch's explicit assignment of
`camel/tools/` + `camel/fixtures/` (P2's `gen_pairs.py` was NOT created; P2 owns it —
this task's generator is `tools/gen_d1_fixtures.py`).

Evidence labels: `[proved]` finite checks run; `[measured]` timings/numbers on this
machine; `[design]` schema choices; `[inferred]`; `[unverified]`.

## 1. Prior state found (re-dispatch requirement)

- Found: `camel/Cargo.toml` (workspace, members `crates/*`), `camel/crates/camel-exact/`
  (`Cargo.toml`, `src/{lib.rs,rat.rs,geom.rs}` — compiled cleanly, **0 tests**),
  `camel/scratch/` (cam-01 probe scripts + RESULTS.md), `camel/fixtures/golden.pair`
  (extracted by this task from AGENT-PROMPTS.md §4.3 — 594 bytes, digest verified with
  Python `hashlib` before use). **No** `camel-cam-core`, `tools/`, `fixtures/valid|invalid`,
  `results/`, `SPEC.md`, or `RESULTS-D1.md` existed.
- Decision: prior `camel-exact` logic was reviewed line-by-line and kept `[proved]`:
  - `Rat` normalization, checked `add/sub/mul/div` (cross-cancellation before multiply;
    product of normalized rationals stays normalized — proven by case analysis and tests),
    continued-fraction `cmp` fallback for overflow-safe ordering,
    `orient` fast/reduced fallback (both checked, fail-closed),
    `segments_intersect`, `point_in_polygon` (single-pass boundary+winding),
    `polygon_is_simple`, `polygon_area_sign`.
  - Initially misread `polygon_is_simple` as over-flagging straight continuations; after
    tracing the actual argument order of `point_on_segment_known_collinear`, the code
    implements the **literal** §4.2 reading (overlap/fold-back non-simple; straight
    continuation simple). Kept as-is; documented in SPEC.md §3.5 `[design]`.
- Added: 16 `camel-exact` tests (rat + geom), including the straight-vs-fold-back cases.
- Nothing was discarded; `camel/scratch/*` untouched (P1 constraint).

## 2. What was built

- `crates/camel-exact/` — kept + tested. `#![forbid(unsafe_code)]`,
  `#![deny(clippy::float_arithmetic)]`, `#![deny(missing_docs)]`; std (not `no_std`);
  zero dependencies.
- `crates/camel-cam-core/` — new: `schema.rs` (15 `ViolationCode`s with pinned order),
  `canon.rs` (canonical encoder + strict parser), `digest.rs` (pure-Rust SHA-256 + FIPS
  vectors), `verify.rs` (semantic checks in pinned order, certificate, `verify_text`),
  bins `camel-verify` (CLI) and `bench-verify` (latency harness); tests: golden (6),
  tamper (22), generated-valid (3), digest unit vectors (4).
- `SPEC.md` — grammar, check order, certificate, honest limits, deviations, evidence labels.
- `tools/gen_d1_fixtures.py` — deterministic generator (Python stdlib only) + Rust
  cross-check; writes `fixtures/{valid,invalid}/*.pair` + `manifest.tsv`.
- `fixtures/` — 100 generated valid (incl. 10 pairs with exactly 100 moves) +
  `golden.pair` + 122 invalid (15 codes × 8, Schema × 10) + manifest.
- `results/d1-results.json`, `results/d1-fixtures-check.json`, this report.

## 3. Measured numbers `[measured]`

Environment: AMD Ryzen AI 9 HX 370 w/ Radeon 890M; rustc/cargo 1.99.1; Ubuntu 26.04 (WSL2).

| Item | Threshold | Observed | Verdict |
|---|---|---|---|
| `cargo test` debug | green | 51/51 pass | pass |
| `cargo test --release` | green | 51/51 pass | pass |
| `cargo clippy --all-targets -- -D warnings` | clean | clean | pass |
| `cargo fmt --check` | clean | clean | pass |
| `cargo doc` (RUSTDOCFLAGS='-D warnings') | clean | clean | pass |
| Float ban `\bf(32|64)\b` in `crates/*/src` | 0 hits | 0 hits | pass |
| Zero deps | exact | camel-exact: none; camel-cam-core: camel-exact only; no dev-deps | pass |
| Golden pair (§4.3) | accept + digest match | accepted; digest `1bfe2850…e0058` == spec; 594 bytes | pass |
| Tamper suite | ≥15 cases, 0 accepted, 0 wrong codes | 22 cases; 22/22 rejected with exact expected primary code | pass |
| Fixture cross-check (T1) | 0 false accepts/rejects | 223 checked: 0 false accepts, 0 false rejects, 0 code mismatches | pass |
| Latency (T3): `verify_text`, 100-move valid pair, release | median ≤ 50 µs, p99 ≤ 100 µs, ≥1000 iters after ≥100 warm-up | median **43.5 µs**, p99 **69.5 µs** (2000 iters, 200 warm-up, `fixtures/valid/v1000.pair`); range over v1000/v1002/v1007: 43.5–44.4 µs median | pass |
| Digest re-encode (T2) | byte-identical 100/100 | 30/30 in-test generated pairs; 101/101 valid fixtures (re-encode check inside `verify_text`) | pass |
| Single-byte digest sensitivity | 100/100 sampled positions | 100/100 change the digest | pass |
| SHA-256 vectors | "", "abc", 56-byte, 1e6×'a' | all 4 pass (56-byte vector cross-checked with Python `hashlib` — first-pinned value was wrong, corrected) | pass |
| Cross-language digest | Python == Rust | 101/101 accepted pairs (incl. golden) — Python `hashlib` over independently recomputed prefix == Rust digest == recorded digest | pass |
| Reproducibility | 2 test runs identical | identical (name+result lines diffed) | pass |
| Generator determinism | same seed identical | seed 42 twice → identical tree digest `d87163a9…`; seed 43 differs | pass |

Latency optimization history `[measured]`: first correct implementation was median
239 µs (stage profile: parse 16 µs, re-encode 19 µs ×2, verify 173 µs dominated by
CutInForbidden's ~29k `orient` calls). Exact optimizations (no checks dropped):
integer `orient` fast path; bounding-box pre-filters (crossing ⇒ overlapping boxes);
region bboxes computed once; single canonical encoding + precomputed digest in
`verify_text`; buffer-writing canonical encoder (`Rat::write_canonical`); fixed-buffer
line tokenization; weak-convexity fast path for cut containment (segment between two
points of a closed convex set is contained — exact). Result: verify 173→31 µs,
re-encode 19→7 µs, parse 16→12.5 µs, full 239→43.5 µs.

## 4. Bugs found and fixed during the build (honest record)

1. **SHA-256 K[7] constant** — first-pinned `0xab1c5ed1` was wrong; derived the true
   constants from first principles (frac parts of cube roots of the first 64 primes,
   integer arithmetic) and fixed to `0xab1c5ed5`. All FIPS vectors pass after `[proved]`.
2. **56-byte FIPS vector** — first-pinned digest wrong; corrected against `hashlib`.
3. **Canonical encoder missing `line.clear()`** — version/id lines concatenated; caught by
   the golden-pair test.
4. **Generator mutation bugs caught by the Rust cross-check loop** (this is exactly what
   the 223-fixture cross-check is for): zero-area symmetric bowties hitting
   EmptyGeometry before NonSimpleOutline (fixed with asymmetric crossed rings);
   single-vertex hole mutations creating non-simple holes (fixed with whole simple-ring
   replacements); a no-op mutation when the base had no holes (fixed by constructing one);
   a CutInForbidden mutation breaking contiguity (fixed by repairing the predecessor move).
   Final state: 0 disagreements `[proved]`.
5. **rustc 1.99.1 toolchain bug** `[proved]`: signed `saturating_sub` at the lower clamp
   miscompiles — `0i64.saturating_sub(1)` evaluates to `-1` (wrapping behaviour); standalone
   `rustc -O` probes confirmed; `u32`/`usize` variants correct. Crate code avoids signed
   `saturating_*` entirely (`digest.rs` uses `checked_mul`); the test generator uses an
   explicit conditional. Recorded in SPEC.md §7.

## 5. Deviations / additive decisions (recorded in SPEC.md)

- `canonical_bytes(pair, limits)` and `pair_digest(pair, limits)` take `&Limits` (the
  `limits` line is part of the canonical prefix; DESIGN §5.4's sketch omitted it) `[design]`.
- Zero-area **stock/outline** also report `EmptyGeometry` (additive fail-closed; §4.2 lists
  zero-area only for holes/forbidden — reads as an omission) `[design]`.
- `verify`'s certificate lists all 11 checked predicates incl. `schema`/`digest` (established
  by the caller on the `verify_text` path) `[design]`.
- Integer fields beyond target range (`at_move > u32::MAX`, lead/`max_lead_ticks` beyond
  `i32`) are `Schema` errors (field domain) `[design]`.
- Simplicity: literal §4.2 reading — straight continuations are simple; collinear
  overlap/fold-back is not `[design]` + `[proved]` by tests.
- `Rat::add/sub/mul/div` keep P1-mandated names with `#[allow(clippy::should_implement_trait)]`
  (checked `Result` signature intentionally differs from `std::ops`) `[design]`.
- Extra zero-dep bins beyond the P1 list: `bench-verify` (acceptance latency harness),
  `canon-dump` (canonical re-encode debugging aid) `[design]`.

## 6. Kills checked (P1 kill conditions)

- Tampered pair accepted: **0** (22 tamper cases + 122 invalid fixtures) `[proved]`.
- Valid pair rejected with wrong code: **0** false rejects; **0** wrong primary codes `[proved]`.
- Float required in an accepted predicate / `unsafe`: **none** `[proved]`.
- Median verify > 100 µs: **no** (43.5 µs); no check was dropped `[measured]`.
- Digest nondeterminism / cross-language mismatch: **none** `[proved]`.
- Non-fail-closed overflow: **none by construction** (every predicate op checked; overflow
  → `ArithmeticOverflow`) `[design]` + fixture-range `[proved]`.

## 7. Files written (this task)

- `camel/crates/camel-exact/tests/{rat_tests.rs,geom_tests.rs}` (new tests; src kept from prior state)
- `camel/crates/camel-cam-core/{Cargo.toml,src/{lib.rs,schema.rs,canon.rs,digest.rs,verify.rs},src/bin/{camel-verify.rs,bench-verify.rs,canon-dump.rs},tests/{golden.rs,tamper.rs,gen_valid.rs}}`
- `camel/SPEC.md`, `camel/RESULTS-D1.md`
- `camel/tools/gen_d1_fixtures.py`
- `camel/fixtures/{golden.pair,valid/*.pair (100),invalid/*.pair (122),manifest.tsv}`
- `camel/results/{d1-results.json,d1-fixtures-check.json}`
- `camel/scratch/{debug_dims.rs.probe,part2.py.used,canon_fn.rs.used,bench-stages.rs.probe}` (diagnostic artifacts moved out of build paths; nothing deleted)

## 8. What is NOT claimed

- Not certified: tool radius/clearance, arcs/helices, 3D/B-rep/NURBS, robot IK/reach,
  dynamics/contact/thermal, material-removal simulation, controller post-processing (DESIGN §5.5).
- The fixture generator is **not** the P2 oracle; it constructs by conservative geometry and
  relies on the Rust verifier + Python `hashlib` cross-checks. A fully independent Python
  semantic oracle remains P2's job `[unverified]` for this task.
- Latency numbers are for this machine, release build, the designated 100-move fixture shape
  (small outline, ≤2 holes, ≤1 forbidden region); larger rings (e.g. 100-vertex outlines)
  cost more due to the O(n²) simplicity check `[measured]` for the fixture shape only.
- `cargo doc --no-deps -- -D warnings` as literally written in the task gates is not valid
  cargo syntax; the equivalent `RUSTDOCFLAGS='-D warnings' cargo doc --no-deps` was used and
  passes `[proved]`.
