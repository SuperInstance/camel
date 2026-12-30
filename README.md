# camel

Exact computer-aided-manufacturing checks in one crate. **No floating point. No
unsafe. Zero dependencies.**

`camel` verifies a *toolpath + polygon outline* pair against the `camel/cam-pair@0`
schema and answers either `Accepted(Certificate)` — with a content digest of the
exact canonical encoding, reproducible across platforms — or `Rejected(violations)`
with named codes in a pinned check order. All geometry runs over checked exact
rationals on `i128`: an overflowing computation is a typed `ExactError`, never a
silent wrap.

```text
layers:  rat      exact rationals (add/sub/mul/div/cmp, checked)
         geom     orient / segments_intersect / point_in_polygon / polygon_is_simple
         schema   Pair, Move, Trigger, Limits, 15 ViolationCodes
         canon    canonical bytes + pair_digest (pure-Rust SHA-256, FIPS vectors)
         verify   parse -> semantic pass -> Verdict
```

```rust
use camel::{verify_text, Verdict};

let verdict = verify_text(&std::fs::read_to_string("pair.cam").unwrap());
match verdict {
    Verdict::Accept(cert) => println!("ok {}", camel::to_hex(&cert.pair_digest)),
    Verdict::Reject(vs) => vs.iter().for_each(|v| println!("{:?} record {}", v.code, v.index)),
}
```

The `camel-verify` CLI wraps the same call (exit 0 accept, 1 reject, 2 usage/schema).

## Numbers (host x86-64, release) [measured]

- 43.5 us median / 69.5 us p99 per 100-move pair, 2000 iterations.
- 223 fixtures (101 valid incl. the golden pair, 122 invalid across all 15 codes):
  **0 false accepts, 0 false rejects, 0 digest mismatches**; Rust digests equal
  Python `hashlib` on all accepted pairs.
- Canonical re-encode is byte-identical; digest stable across debug/release.

## Why this name

`camel` is the umbrella for the exact-2.5D line: `camel-exact` (kernel) and
`camel-cam-core` (schema + verifier) are the same code split for composition; this
crate is the one-stop, readable whole. Grabbing the short name while it was free.

## Honest demand statement

No known external users. The demand thesis: ob-05 (outside CAD builder) found no
shared exact scalar/predicate kernel in the estate [proved, CRITIQUE-ROLLUP.md:104];
f64 predicates misclassify at 1e-9 tolerance on hostile sketches (the D1 invalid
fixtures include such cases). If you need exact CAM *checking* with a reproducible
certificate, this is for you; if you need generation/solving, that is not here yet.

## Limits

- `no_std` core yes; the CLI and file example use std.
- Not a G-code/CL importer; pairs must be in `camel/cam-pair@0` text form.
- `polygon_is_simple` takes the strict schema reading (collinear overlap is
  non-simple) — documented in `SPEC` at the repository root's docs.

## License

MIT OR Apache-2.0.
