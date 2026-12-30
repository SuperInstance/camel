# Changelog

All notable changes to this project will be documented in this file.

## 0.1.3 — 2026-12-30

### Changed

- Metadata: keywords set to `cad`, `cnc`, `manufacturing`, `toolpath`,
  `exact-arithmetic`; categories set to `mathematics`, `development-tools`,
  `algorithms`. The `no-std` category was removed: the published crate is a
  host (`std`) crate — it uses `std::error::Error`, `String` and `Vec` and
  carries no `#![no_std]` attribute.
- README: the feature line that advertised a `no_std` core was corrected to
  state that this is a host crate (std) whose geometric kernel avoids all float
  types and could be carved to no_std in a future release. The old line
  overstated the crate's portability guarantee.

## 0.1.2 — 2026-12-30

### Fixed

Convex containment fast-path was unsound for non-simple stock polygons: consistent turn signs do not imply half-plane containment when the outline self-intersects. The fast path now requires polygon simplicity. Found by differential fuzzing against an independent oracle (100 disagreements / 50,000 pairs); all 5 repros now verdict-correct.
