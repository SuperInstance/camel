# SPEC — `camel/cam-pair@0` canonical format, verifier semantics (D1 MVP)

Status: implemented by task cam-03 (P1). Normative source: `camel/AGENT-PROMPTS.md`
section 4. If this document and section 4 ever disagree, **section 4 wins** and the
discrepancy is a bug to report.

Evidence labels used below: `[proved]` = finite checks actually run; `[measured]` =
timings/numbers measured on this machine; `[design]` = schema/design choices;
`[inferred]`, `[unverified]` as usual. Measured numbers live in
`camel/results/d1-results.json` and `camel/RESULTS-D1.md`.

## 1. Scope

A `camel/cam-pair@0` file describes an exact 2.5D CAM **pair**: stock + part outline +
holes + forbidden regions + a contiguous rational toolpath + an explicit T-minus trigger
table, with in-file limits and a SHA-256 digest over the canonical prefix. The verifier
either accepts with a certificate or rejects with typed violations. No floats in any
decision path; no external crates; no `unsafe`.

**Not certified** (DESIGN section 5.5): tool radius/clearance offset, arcs/helices,
3D/B-rep/NURBS, robot IK/reach/singularity, dynamics/contact/thermal, material-removal
simulation, controller post-processing. `[design]`

## 2. File grammar (normative; AGENT-PROMPTS section 4.1)

ASCII text, LF endings, exactly one trailing LF, no blank lines, no comments, no leading
or trailing spaces, no CR. Lines in exactly this order:

| # | Line | Constraint |
|---|------|------------|
| 1 | `camel/cam-pair@0` | literal version line |
| 2 | `id <pair_id>` | `[A-Za-z0-9._-]{1,64}` |
| 3 | `depth <rat>` | canonical rational; `> 0` else `DepthInvalid` |
| 4 | `limits <min_x> <max_x> <min_y> <max_y> <max_feed> <max_lead_ticks>` | 5 rationals + 1 integer `>= 0`; requires `min_x <= max_x`, `min_y <= max_y`, `max_feed > 0` else `Schema` |
| 5 | `stock` · points · `end` | `N >= 3` else `EmptyGeometry` |
| 6 | `outline` · points · `end` | `N >= 3` |
| 7 | `hole` · points · `end` (0+) | pair order |
| 8 | `forbidden` · points · `end` (0+) | pair order |
| 9 | `moves <M>` · M move lines | `M >= 1` else `EmptyGeometry` |
| 10 | `triggers <T>` · T trigger lines | sorted by `(at_move asc, action asc bytewise, lead_ticks asc)` |
| 11 | `digest <hex64>` | lowercase hex SHA-256 of lines 1-10 |

- **Point line:** `<x> <y>` (two canonical rationals).
- **Move line:** `move <rapid|cut> <fx> <fy> <tx> <ty> <layer_z> <feed|->` (8 fields).
  `rapid` requires `-`; `cut` requires a canonical rational feed. `0 <= layer_z <= depth`
  for both kinds (range violations are `DepthInvalid`; kind/feed mismatches are
  `FeedInvalid`).
- **Trigger line:** `trigger <at_move> <action> <lead_ticks>`; `at_move` decimal `0..M`,
  `action` `[a-z][a-z0-9_]{0,31}`, `lead_ticks` decimal integer with
  `-max_lead_ticks <= lead_ticks <= 0`; no duplicate `(at_move, action)`.
- **Canonical rational:** `p/q`, `q >= 1`, `gcd(|p|, q) = 1`, no `+`, no leading zeros
  (except the single `0`), sign on `p` only, always a denominator. `2/4`, `1`, `+1/1`,
  `01/1`, `1/-2`, `0/2`, `-0/1`, `1/0` are `Schema` errors.
- **Non-negative decimal integers:** ASCII digits, no `+`, no leading zeros except `0`.
- **Digest:** `prefix` = bytes of lines 1-10, each LF-terminated; `digest` = lowercase hex
  SHA-256 of `prefix`. The pair digest commits to the whole pair including limits.
- **Magnitude bound (`RAT_LIMIT = 2^31 = 2147483648`):** every canonical rational must
  satisfy `|num| <= RAT_LIMIT` and `den <= RAT_LIMIT`; violating it is
  `ArithmeticOverflow` (fail-closed). Any checked i128 operation that overflows inside a
  predicate also yields `ArithmeticOverflow` — the verifier never accepts a pair whose
  exactness was lost.

## 3. Violation codes and pinned check order (section 4.2)

15 codes; `verify` returns **all** violations found; the primary code is the first in
this order: `Schema, ArithmeticOverflow, DigestMismatch, EmptyGeometry, NonSimpleOutline,
MoveOutOfBounds, HoleOutside, Discontinuity, FeedInvalid, DepthInvalid, CutOutsideStock,
CutInForbidden, TriggerIndex, TriggerLead, TriggerDuplicate`.

Semantics (abridged from section 4.2; the prompt pack is normative):

1. **Schema** — syntax, version line, section order, counts vs lines, canonical rational
   form, trigger ordering, limits sanity, trailing whitespace/newline, or canonical
   re-encode differs from input bytes (detail `non-canonical`).
2. **ArithmeticOverflow** — rational beyond `RAT_LIMIT`, or checked-operation overflow.
3. **DigestMismatch** — recorded digest differs from recomputed SHA-256(prefix).
4. **EmptyGeometry** — stock/outline < 3 points, hole/forbidden < 3 points, `M == 0`, or
   zero-area (degenerate) hole/forbidden polygon. **Additive strictness** `[design]`:
   zero-area *stock* or *outline* also reports `EmptyGeometry` (section 4.2 lists
   zero-area only for holes/forbidden; accepting degenerate stock/outline reads as an
   omission, and fail-closed is the documented posture).
5. **NonSimpleOutline** — outline, any hole, or any forbidden polygon is not simple.
   Simplicity (literal section 4.2 reading, `[proved]` by tests): >= 3 vertices; no
   repeated vertex; non-adjacent edges neither intersect nor touch; adjacent edges share
   only their common vertex — collinear **overlap/fold-back** is non-simple, while a
   **straight continuation** (three collinear vertices, edges touching only at the common
   vertex) **is simple**. `[design]` section 4.2's wording is ambiguous here; this
   implementation takes the literal reading and documents it.
6. **MoveOutOfBounds** — a move's `from`/`to` outside the closed rectangle
   `[min_x,max_x] x [min_y,max_y]`.
7. **HoleOutside** — a hole vertex not strictly `Inside` the outline, a hole edge
touching/crossing the outline, or two holes touching/intersecting.
8. **Discontinuity** — for `i >= 1`, `moves[i].from != moves[i-1].to` (exact equality).
9. **FeedInvalid** — `rapid` with numeric feed; `cut` with `-`, feed `<= 0`, or feed
   `> max_feed`.
10. **DepthInvalid** — `depth <= 0`, or some move's `layer_z < 0` or `> depth`.
11. **CutOutsideStock** — a cut segment not fully contained in the closed stock polygon.
    Exact test `[design]`: both endpoints not `Outside`, and no proper (transversal)
    crossing of any stock edge; lying on the stock boundary is allowed.
12. **CutInForbidden** — a cut segment intersects any forbidden region or any hole
    (closed sets: touch or cross, endpoint inside counts); detail names
    `forbidden <k>` or `hole <k>`.
13. **TriggerIndex** — `at_move >= M`.
14. **TriggerLead** — `lead_ticks > 0` or `< -max_lead_ticks`.
15. **TriggerDuplicate** — two triggers share `(at_move, action)`.

Predicates (all `camel-exact`, checked i128, no floats): `orient`,
`segments_intersect` (closed; touch/overlap count), `point_in_polygon`
(`Inside/Outside/Boundary`, exact), `polygon_is_simple` (O(n^2)), `polygon_area_sign`
(shoelace sign; 0 = degenerate).

## 4. Certificate

On accept: `{ schema: "camel/cam-pair@0", pair_digest: [u8;32], checked: [...] }` where
`checked` is exactly:

`schema, digest, polygon_simplicity, hole_containment, move_bounds, contiguity, feeds,
depth, cut_in_stock, cut_avoid_forbidden, triggers`.

`schema` and `digest` are established by `verify_text` (parse + re-encode + digest) before
`verify` can accept; `verify(pair, limits)` records the same fixed list so the certificate
is complete on both paths. `[design]`

## 5. Honest limits

- Fixtures (all families except `ArithmeticOverflow`) keep `den <= 10^3` and
  `|num| <= 10^9` so reasonable checked implementations do not overflow; that safe
  arithmetic range is an honest limit, `[proved]` only for the fixture ranges.
- Fail-closed: within `RAT_LIMIT`, any overflow in a checked operation rejects the pair
  with `ArithmeticOverflow`; the verifier never accepts a pair whose exactness was lost.
- The O(n^2) simplicity check is fine for fixture-scale rings (<= ~100 vertices);
  `[measured]` latency in `d1-results.json`.

## 6. API surface (additive deviations from DESIGN section 5.4, recorded here)

- `camel-exact` uses **std** (not `no_std`), `[design]`; `#![forbid(unsafe_code)]`,
  `#![deny(clippy::float_arithmetic)]`, `#![deny(missing_docs)]`.
- `Rat::add/sub/mul/div` keep the P1-mandated names and return `Result<Rat, ExactError>`;
  `#[allow(clippy::should_implement_trait)]` is applied with justification (the checked
  signature intentionally differs from `std::ops`).
- `canonical_bytes(pair, limits)` and `pair_digest(pair, limits)` take `&Limits` because
  the `limits` line is part of the canonical prefix (DESIGN's sketch omitted it).
- `ViolationCode::ArithmeticOverflow` is the 15th code (additive, fail-closed).
- Integer fields beyond their target range (`at_move > u32::MAX`, `lead_ticks` beyond
  `i32`, `max_lead_ticks > i32::MAX`) are `Schema` errors (domain of the field), `[design]`.
- `camel-cam-core` may use std (CLI); depends only on `camel-exact`; no dev-dependencies.
- CLI `camel-verify <file.pair> [...]`: stdout `accept <path> <hex64>` or
  `reject <path> <CODE>[,<CODE>...]` (pinned order, primary first); exit 0 all accepted,
  1 any rejected, 2 I/O error; diagnostics on stderr only.

## 7. Environment finding (recorded honestly)

`[proved]` on this machine: rustc 1.99.1 miscompiles **signed** `saturating_sub` at the
lower clamp (`0i64.saturating_sub(1)` evaluates to `-1`, i.e. wrapping behaviour;
`u32`/`usize` variants are correct). Crate code avoids signed `saturating_sub` entirely;
`digest.rs` uses `checked_mul` instead of `saturating_mul`. See `RESULTS-D1.md`.
