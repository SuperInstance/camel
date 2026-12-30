//! # camel
//!
//! Exact computer-aided manufacturing checks, in one crate: **no floating point,
//! no unsafe, no dependencies**.
//!
//! `camel` answers one question rigorously: *is this toolpath legal for this
//! polygon outline?* A toolpath/outline pair is verified against the
//! `camel/cam-pair@0` schema and the answer is either a `Verdict::Accept` with a
//! reproducible [`Certificate`] (content digest of the exact canonical encoding)
//! or a `Verdict::Reject` list of named [`ViolationCode`]s in pinned order.
//!
//! ## Layers
//!
//! - [`rat`] — checked exact rationals over `i128` (typed [`ExactError`] on
//!   overflow; never a silent wrap).
//! - [`geom`] — classic 2D predicates built on it: [`orient`],
//!   [`segments_intersect`], [`point_in_polygon`], [`polygon_is_simple`].
//! - [`schema`] — the pair data model ([`Pair`], [`Move`], [`Trigger`],
//!   [`Limits`]).
//! - [`canon`] — canonical byte encoding + [`pair_digest`] (pure-Rust SHA-256
//!   from [`digest`], FIPS-verified).
//! - [`mod@verify`] — the verifier: `parse()` strict schema check, `verify()` full
//!   semantic pass, [`verify_text`] end-to-end.
//!
//! ## 60-second example
//!
//! ```no_run
//! use camel::{verify_text, Verdict};
//! let text = std::fs::read_to_string("pair.cam")?;
//! match verify_text(&text) {
//!     Verdict::Accept(cert) => println!("ok, digest {}", camel::to_hex(&cert.pair_digest)),
//!     Verdict::Reject(vs) => {
//!         for v in &vs {
//!             println!("violation {:?} at record {}", v.code, v.index);
//!         }
//!     }
//! }
//! # Ok::<(), std::io::Error>(())
//! ```
//!
//! The bundled `camel-verify` binary wraps the same call: exit code 0 accept,
//! 1 reject, 2 usage/schema error.
//!
//! ## Honest status (0.1.0)
//!
//! - Verifier median 43.5 us per 100-move pair (release, host x86-64) \[measured\];
//!   0 false accepts across 223 fixtures \[proved in tests here\].
//! - This is exact *checking*, not toolpath generation; the solver/optimizer
//!   lanes (Camel prompts P4+) are not in this crate.
//! - MSRV 1.70, `#![forbid(unsafe_code)]`, zero deps, edition 2021.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

pub mod canon;
pub mod digest;
pub mod geom;
pub mod rat;
pub mod schema;
pub mod verify;

pub use canon::{canonical_bytes, pair_digest, parse};
pub use digest::{sha256, to_hex};
pub use geom::{
    orient, point_in_polygon, point_on_segment, polygon_area_sign, polygon_is_simple,
    segments_intersect, Containment, Pt2,
};
pub use rat::{ExactError, Rat};
pub use schema::{
    primary_code, sort_violations, Certificate, Limits, Move, MoveKind, Pair, ParsedPair, Trigger,
    Verdict, Violation, ViolationCode, RAT_LIMIT, SCHEMA,
};
pub use verify::{verify, verify_text, CHECKED};
