#!/usr/bin/env python3
"""cam-05 - adversarial differential fuzzer for the `camel/cam-pair@0` format.

Compares the independent Python oracle of `camel/tools/gen_pairs.py` (P2)
against the published Rust verifier `camel-cam-core` 0.1.1 (binary
`camel-verify`) over generated pairs.

Generators
  (a) family-random  - valid families and the 15 invalid families of
      `gen_pairs.py`, drawn from `gen_pairs` internals;
  (b) boundary       - targeted mutations around every threshold of
      AGENT-PROMPTS.md section 4.1 / 4.2 (limits equality, RAT_LIMIT edges,
      denominator grid edges, zero-area transitions, collinear onset,
      cut-boundary tangency, trigger-window edges, sequence-ordering swaps,
      digest staleness);
  (c) corruption     - schema corruptions (byte flips, line drops, key
      reordering, whitespace / newline / encoding damage).

Every pair is compared on four dimensions: verdict, primary violation code,
the full ordered code list, and (for accepted pairs) the digest.

Any disagreement is captured as a minimal repro under
`camel/results/repros/` and adjudicated against the section 4.1 grammar
(grammar wins).  Classes: GENERATOR_BUG (this fuzzer's own generator or its
pre-registered expectation is wrong), VERIFIER_BUG (an implementation
disagrees with the grammar; the published crate is NOT patched here), and
AMBIGUOUS (the grammar does not decide).

Usage
    python3 camel/tools/fuzz_diff.py --total 50000 --chunk-size 1000 \
        --work /home/proart/fuzz-work --out camel/results
    python3 camel/tools/fuzz_diff.py --total 50000 --resume   # continue

Stdlib only.  No cargo publish, no git, no modification of the fixtures.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import random
import subprocess
import sys
import time
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
CAM_ROOT = os.path.dirname(HERE)
DEFAULT_VERIFIER = os.path.join(CAM_ROOT, "target", "release", "camel-verify")
DEFAULT_WORK = "/home/proart/fuzz-work"
DEFAULT_OUT = os.path.join(CAM_ROOT, "results")

RAT_LIMIT = 1 << 31

# --------------------------------------------------------------- gen_pairs


def load_gen_pairs():
    """Load camel/tools/gen_pairs.py as a module (the P2 base)."""
    path = os.path.join(HERE, "gen_pairs.py")
    spec = importlib.util.spec_from_file_location("camel_gen_pairs", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------- small helpers


def F(value, den=1):
    return Fraction(value, den)


def rect(x0, y0, x1, y1, den=1):
    """Axis-aligned rectangle ring, counter-clockwise."""
    return [
        (F(x0, den), F(y0, den)),
        (F(x1, den), F(y0, den)),
        (F(x1, den), F(y1, den)),
        (F(x0, den), F(y1, den)),
    ]


def ring(*points):
    return [(F(x), F(y)) for (x, y) in points]


def mv(kind, frm, to, layer, feed=None):
    return {
        "kind": kind,
        "from": tuple(frm),
        "to": tuple(to),
        "layer": layer,
        "feed": feed,
    }


def tg(at_move, action, lead_ticks):
    return {"at_move": at_move, "action": action, "lead_ticks": lead_ticks}


def case(family, topic, text, intent_verdict, intent_code, note=""):
    return {
        "family": family,
        "topic": topic,
        "text": text,
        "intent_verdict": intent_verdict,
        "intent_code": intent_code,
        "note": note,
    }


def std_pair(gp, scale=1, **over):
    """A minimal, fully valid pair used as the mutation base.

    stock 0..100, outline 10..90, one rapid move at the centre, no holes,
    no forbidden regions, no triggers, depth 10, max_feed 5000,
    max_lead_ticks 64.
    """
    pair = {
        "pair_id": "b0001",
        "depth": F(10),
        "limits": [F(0), F(100, scale), F(0), F(100, scale), F(5000), 64],
        "stock": rect(0, 0, 100, 100, scale),
        "outline": rect(10, 10, 90, 90, scale),
        "holes": [],
        "forbidden": [],
        "moves": [mv("rapid", (F(50, scale), F(50, scale)), (F(50, scale), F(50, scale)), F(0))],
        "triggers": [],
    }
    pair.update(over)
    return pair


def text_of(gp, pair):
    """Canonical file text (re-sealed digest) of a pair dict."""
    return gp.serialize(pair)


# ------------------------------------------------------- boundary builders
#
# Each builder returns a case with a pre-registered intent derived from
# AGENT-PROMPTS.md section 4.1 / 4.2.  intent_code None means "the grammar
# does not decide" (adjudicated as AMBIGUOUS when the two implementations
# differ).

REF_LIMITS = "section 4.1 line 4 (limits sanity); section 4.2 item 6 (closed rectangle)"
REF_CANON = "section 4.1 canonical rational rules; section 4.2 item 1 (Schema)"
REF_BOUND = "section 4.1 magnitude bound RAT_LIMIT; section 4.2 item 2"
REF_ORDER = "section 4.2 pinned check order (1 before 2 before 3 before 4+)"
REF_EMPTY = "section 4.2 item 4 (EmptyGeometry)"
REF_SIMPLE = "section 4.2 item 5 (NonSimpleOutline)"
REF_STOCK = "section 4.2 item 11 (CutOutsideStock)"
REF_FORB = "section 4.2 item 12 (CutInForbidden)"
REF_TRIG = "section 4.2 items 13/14/15 (trigger window)"
REF_SORT = "section 4.1 line 10 (trigger row order); section 4.2 item 1"
REF_SECT = "section 4.1 line order (sections); section 4.2 item 1"
REF_DIGEST = "section 4.1 digest rule; section 4.2 item 3 (DigestMismatch)"
REF_TEXT = "section 4.1 file text rules (ASCII, LF, no blank lines, no padding)"


def boundary_builders():
    """List of (name, builder) boundary cases; each builder is (rng, gp)."""
    builders = []

    def add(name, fn):
        builders.append((name, fn))

    # ---------------------------------------------------------- limits
    def limits_equal_accept(rng, gp):
        scale = rng.choice((1, 2, 4, 5, 10))
        x = rng.randrange(20, 80)
        y = rng.randrange(20, 80)
        pair = std_pair(
            gp,
            scale,
            limits=[F(x, scale), F(x, scale), F(y, scale), F(y, scale), F(5000), 64],
            moves=[
                mv(
                    "rapid",
                    (F(x, scale), F(y, scale)),
                    (F(x, scale), F(y, scale)),
                    F(0),
                )
            ],
        )
        return case(
            "boundary_limits",
            "limits_equal_accept",
            text_of(gp, pair),
            "accept",
            "-",
            "degenerate limits rectangle; the move sits exactly on its corner",
        )

    def limits_equal_outside(rng, gp):
        scale = rng.choice((1, 2, 4, 5, 10))
        x = rng.randrange(20, 80)
        y = rng.randrange(20, 80)
        pair = std_pair(
            gp,
            scale,
            limits=[F(x, scale), F(x, scale), F(y, scale), F(y, scale), F(5000), 64],
            moves=[
                mv(
                    "rapid",
                    (F(x + 1, scale), F(y, scale)),
                    (F(x + 1, scale), F(y, scale)),
                    F(0),
                )
            ],
        )
        return case(
            "boundary_limits",
            "limits_equal_outside",
            text_of(gp, pair),
            "reject",
            "MoveOutOfBounds",
            "one unit outside a degenerate limits rectangle",
        )

    def limits_min_gt_max(rng, gp):
        pair = std_pair(gp, 1, limits=[F(90), F(10), F(0), F(100), F(5000), 64])
        return case(
            "boundary_limits",
            "limits_sanity",
            text_of(gp, pair),
            "reject",
            "Schema",
            "min_x > max_x in the limits line",
        )

    def limits_max_feed_zero(rng, gp):
        pair = std_pair(gp, 1, limits=[F(0), F(100), F(0), F(100), F(0), 64])
        return case(
            "boundary_limits",
            "limits_sanity",
            text_of(gp, pair),
            "reject",
            "Schema",
            "max_feed == 0 in the limits line",
        )

    def limits_feed_equal(rng, gp):
        feed = rng.choice((1200, 2500, 5000))
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(feed), 64],
            moves=[
                mv(
                    "cut",
                    (F(50), F(50)),
                    (F(60), F(50)),
                    F(10),
                    F(feed),
                )
            ],
        )
        return case(
            "boundary_limits",
            "feed_limit_equal",
            text_of(gp, pair),
            "accept",
            "-",
            "cut feed exactly equal to max_feed",
        )

    def limits_feed_over(rng, gp):
        feed = rng.choice((1200, 2500, 5000))
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(feed), 64],
            moves=[
                mv(
                    "cut",
                    (F(50), F(50)),
                    (F(60), F(50)),
                    F(10),
                    F(feed + 1),
                )
            ],
        )
        return case(
            "boundary_limits",
            "feed_limit_over",
            text_of(gp, pair),
            "reject",
            "FeedInvalid",
            "cut feed one unit above max_feed",
        )

    def limits_lead_zero_accept(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(5000), 0],
            triggers=[tg(0, "act_00", 0)],
        )
        return case(
            "boundary_limits",
            "lead_window_edge",
            text_of(gp, pair),
            "accept",
            "-",
            "max_lead_ticks == 0 with lead_ticks == 0",
        )

    def limits_lead_zero_violate(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(5000), 0],
            triggers=[tg(0, "act_00", -1)],
        )
        return case(
            "boundary_limits",
            "lead_window_edge",
            text_of(gp, pair),
            "reject",
            "TriggerLead",
            "max_lead_ticks == 0 with lead_ticks == -1",
        )

    add("limits_equal_accept", limits_equal_accept)
    add("limits_equal_outside", limits_equal_outside)
    add("limits_min_gt_max", limits_min_gt_max)
    add("limits_max_feed_zero", limits_max_feed_zero)
    add("limits_feed_equal", limits_feed_equal)
    add("limits_feed_over", limits_feed_over)
    add("limits_lead_zero_accept", limits_lead_zero_accept)
    add("limits_lead_zero_violate", limits_lead_zero_violate)

    # ------------------------------------------------- magnitude bound
    def bound_depth_at_limit(rng, gp):
        pair = std_pair(gp, 1, depth=F(RAT_LIMIT))
        return case(
            "boundary_rat",
            "rat_bound",
            text_of(gp, pair),
            "accept",
            "-",
            "depth exactly at RAT_LIMIT",
        )

    def bound_depth_over_limit(rng, gp):
        pair = std_pair(gp, 1, depth=F(RAT_LIMIT + 1))
        return case(
            "boundary_rat",
            "rat_bound",
            text_of(gp, pair),
            "reject",
            "ArithmeticOverflow",
            "depth one above RAT_LIMIT",
        )

    def bound_neg_at_limit(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(-RAT_LIMIT), F(100), F(0), F(100), F(5000), 64],
            moves=[
                mv(
                    "rapid",
                    (F(-RAT_LIMIT), F(50)),
                    (F(-RAT_LIMIT), F(50)),
                    F(0),
                )
            ],
        )
        return case(
            "boundary_rat",
            "rat_bound",
            text_of(gp, pair),
            "accept",
            "-",
            "coordinate exactly at -RAT_LIMIT",
        )

    def bound_neg_over_limit(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(-RAT_LIMIT - 1), F(100), F(0), F(100), F(5000), 64],
            moves=[
                mv(
                    "rapid",
                    (F(-RAT_LIMIT - 1), F(50)),
                    (F(-RAT_LIMIT - 1), F(50)),
                    F(0),
                )
            ],
        )
        return case(
            "boundary_rat",
            "rat_bound",
            text_of(gp, pair),
            "reject",
            "ArithmeticOverflow",
            "coordinate one below -RAT_LIMIT",
        )

    def bound_den_at_limit(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(1), F(0), F(1), F(5000), 64],
            stock=ring((0, 0), (Fraction(1, RAT_LIMIT), 0), (Fraction(1, RAT_LIMIT), 1), (0, 1)),
            outline=ring((0, 0), (Fraction(1, RAT_LIMIT), 0), (Fraction(1, RAT_LIMIT), 1), (0, 1)),
            moves=[
                mv(
                    "rapid",
                    (Fraction(1, RAT_LIMIT), Fraction(1, 2)),
                    (Fraction(1, RAT_LIMIT), Fraction(1, 2)),
                    F(0),
                )
            ],
        )
        return case(
            "boundary_rat",
            "rat_bound",
            text_of(gp, pair),
            "accept",
            "-",
            "denominator exactly at RAT_LIMIT",
        )

    def bound_den_over_limit(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(1), F(0), F(1), F(5000), 64],
            stock=ring((0, 0), (Fraction(1, RAT_LIMIT + 1), 0), (Fraction(1, RAT_LIMIT + 1), 1), (0, 1)),
            outline=ring((0, 0), (Fraction(1, RAT_LIMIT + 1), 0), (Fraction(1, RAT_LIMIT + 1), 1), (0, 1)),
        )
        return case(
            "boundary_rat",
            "rat_bound",
            text_of(gp, pair),
            "reject",
            "ArithmeticOverflow",
            "denominator one above RAT_LIMIT",
        )

    def bound_noncanonical_and_over(rng, gp):
        # 4294967296/2 is both non-canonical (gcd 2) and above RAT_LIMIT.
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[2] = "depth 4294967296/2"
        return case(
            "boundary_rat",
            "canonical_vs_bound",
            gp.reseal(lines),
            "reject",
            "Schema",
            "non-canonical rational that also exceeds RAT_LIMIT (order evidence)",
        )

    add("bound_depth_at_limit", bound_depth_at_limit)
    add("bound_depth_over_limit", bound_depth_over_limit)
    add("bound_neg_at_limit", bound_neg_at_limit)
    add("bound_neg_over_limit", bound_neg_over_limit)
    add("bound_den_at_limit", bound_den_at_limit)
    add("bound_den_over_limit", bound_den_over_limit)
    add("bound_noncanonical_and_over", bound_noncanonical_and_over)

    # ------------------------------------------------- canonical forms
    def canon_zero_den_form(rng, gp):
        pair = std_pair(gp, 1, depth=F(0, 1))
        lines = gp.canonical_lines(pair)
        lines[2] = "depth 0/2"
        return case(
            "boundary_canon",
            "canonical_form",
            gp.reseal(lines),
            "reject",
            "Schema",
            "zero written as 0/2 instead of 0/1",
        )

    def canon_not_lowest(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[2] = "depth 20/4"
        return case(
            "boundary_canon",
            "canonical_form",
            gp.reseal(lines),
            "reject",
            "Schema",
            "rational not in lowest terms",
        )

    def canon_sign_on_den(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[2] = "depth 10/-2"
        return case(
            "boundary_canon",
            "canonical_form",
            gp.reseal(lines),
            "reject",
            "Schema",
            "sign on the denominator",
        )

    def canon_leading_zero(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[2] = "depth 010/1"
        return case(
            "boundary_canon",
            "canonical_form",
            gp.reseal(lines),
            "reject",
            "Schema",
            "leading zero in the numerator",
        )

    def canon_plus_sign(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[2] = "depth +10/1"
        return case(
            "boundary_canon",
            "canonical_form",
            gp.reseal(lines),
            "reject",
            "Schema",
            "explicit plus sign",
        )

    def canon_missing_den(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[2] = "depth 10"
        return case(
            "boundary_canon",
            "canonical_form",
            gp.reseal(lines),
            "reject",
            "Schema",
            "rational without a denominator",
        )

    def canon_den_grid(rng, gp):
        # canonical but unusual denominators: reduced, in bounds
        den = rng.choice((3, 7, 9, 11, 13))
        num = rng.choice((1, 2, 3))
        if num % den == 0:
            num = 1
        pair = std_pair(gp, 1, depth=F(num, den))
        return case(
            "boundary_canon",
            "denominator_grid",
            text_of(gp, pair),
            "accept",
            "-",
            "reduced rational with denominator outside the generator grid",
        )

    add("canon_zero_den_form", canon_zero_den_form)
    add("canon_not_lowest", canon_not_lowest)
    add("canon_sign_on_den", canon_sign_on_den)
    add("canon_leading_zero", canon_leading_zero)
    add("canon_plus_sign", canon_plus_sign)
    add("canon_missing_den", canon_missing_den)
    add("canon_den_grid", canon_den_grid)

    # ------------------------------------------------------- zero area
    def area_hole_zero(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[ring((20, 20), (40, 20), (30, 20))],
        )
        return case(
            "boundary_area",
            "zero_area_hole",
            text_of(gp, pair),
            "reject",
            "EmptyGeometry",
            "hole with three collinear points (zero area)",
        )

    def area_forbidden_zero(rng, gp):
        pair = std_pair(
            gp,
            1,
            forbidden=[ring((20, 20), (40, 20), (30, 20))],
        )
        return case(
            "boundary_area",
            "zero_area_hole",
            text_of(gp, pair),
            "reject",
            "EmptyGeometry",
            "forbidden region with three collinear points (zero area)",
        )

    def area_hole_thin(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[ring((20, 20), (40, 20), (30, 21))],
        )
        return case(
            "boundary_area",
            "zero_area_hole",
            text_of(gp, pair),
            "accept",
            "-",
            "hole one unit off the degenerate line (positive area)",
        )

    def area_hole_two_points(rng, gp):
        pair = std_pair(gp, 1, holes=[ring((20, 20), (40, 20))])
        return case(
            "boundary_area",
            "empty_geometry",
            text_of(gp, pair),
            "reject",
            "EmptyGeometry",
            "hole with fewer than three points",
        )

    def area_stock_zero(rng, gp):
        pair = std_pair(gp, 1, stock=ring((0, 0), (50, 0), (100, 0)))
        return case(
            "boundary_area",
            "zero_area_stock",
            text_of(gp, pair),
            "reject",
            None,
            "zero-area stock polygon: section 4.2 item 4 names hole/forbidden only",
        )

    def area_outline_zero(rng, gp):
        pair = std_pair(gp, 1, outline=ring((10, 10), (50, 10), (90, 10)))
        return case(
            "boundary_area",
            "zero_area_stock",
            text_of(gp, pair),
            "reject",
            None,
            "zero-area outline polygon: section 4.2 item 4 names hole/forbidden only",
        )

    add("area_hole_zero", area_hole_zero)
    add("area_forbidden_zero", area_forbidden_zero)
    add("area_hole_thin", area_hole_thin)
    add("area_hole_two_points", area_hole_two_points)
    add("area_stock_zero", area_stock_zero)
    add("area_outline_zero", area_outline_zero)

    # ------------------------------------------------- collinear onset
    def collinear_continuation(rng, gp):
        pair = std_pair(
            gp,
            1,
            outline=ring((10, 10), (50, 10), (90, 10), (90, 90), (10, 90)),
        )
        return case(
            "boundary_collinear",
            "collinear_continuation",
            text_of(gp, pair),
            "accept",
            "-",
            "three collinear vertices in a row (straight continuation)",
        )

    def collinear_foldback(rng, gp):
        pair = std_pair(
            gp,
            1,
            outline=ring((10, 10), (50, 10), (30, 10), (90, 90), (10, 90)),
        )
        return case(
            "boundary_collinear",
            "collinear_foldback",
            text_of(gp, pair),
            "reject",
            "NonSimpleOutline",
            "adjacent edges fold back collinearly",
        )

    def collinear_hole_foldback(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[ring((20, 20), (40, 20), (30, 20), (30, 30))],
        )
        return case(
            "boundary_collinear",
            "collinear_foldback",
            text_of(gp, pair),
            "reject",
            "NonSimpleOutline",
            "hole with a collinear fold-back",
        )

    def collinear_repeat_vertex(rng, gp):
        pair = std_pair(
            gp,
            1,
            outline=ring((10, 10), (50, 10), (50, 10), (90, 90), (10, 90)),
        )
        return case(
            "boundary_collinear",
            "collinear_foldback",
            text_of(gp, pair),
            "reject",
            "NonSimpleOutline",
            "repeated non-closing vertex",
        )

    add("collinear_continuation", collinear_continuation)
    add("collinear_foldback", collinear_foldback)
    add("collinear_hole_foldback", collinear_hole_foldback)
    add("collinear_repeat_vertex", collinear_repeat_vertex)

    # -------------------------------------------------- cut tangency
    def cut_on_stock_boundary(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("cut", (F(0), F(0)), (F(100), F(0)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_on_boundary",
            text_of(gp, pair),
            "accept",
            "-",
            "cut lying exactly on the stock boundary",
        )

    def cut_endpoint_on_boundary(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("cut", (F(0), F(0)), (F(50), F(50)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_on_boundary",
            text_of(gp, pair),
            "accept",
            "-",
            "cut endpoint exactly on the stock boundary",
        )

    def cut_crosses_stock(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(-10), F(110), F(-10), F(110), F(5000), 64],
            moves=[
                mv("cut", (F(50), F(0)), (F(50), F(-1)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_crosses_stock",
            text_of(gp, pair),
            "reject",
            "CutOutsideStock",
            "cut crossing the stock boundary to the outside",
        )

    def cut_touches_forbidden_corner(rng, gp):
        pair = std_pair(
            gp,
            1,
            forbidden=[rect(50, 50, 60, 60)],
            moves=[
                mv("cut", (F(40), F(50)), (F(50), F(50)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_touch_forbidden",
            text_of(gp, pair),
            "reject",
            "CutInForbidden",
            "cut touching a forbidden region corner (touch counts)",
        )

    def cut_misses_forbidden(rng, gp):
        pair = std_pair(
            gp,
            1,
            forbidden=[rect(50, 50, 60, 60)],
            moves=[
                mv("cut", (F(40), F(50)), (F(49), F(50)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_touch_forbidden",
            text_of(gp, pair),
            "accept",
            "-",
            "cut stopping one unit short of the forbidden region",
        )

    def cut_crosses_forbidden(rng, gp):
        pair = std_pair(
            gp,
            1,
            forbidden=[rect(50, 50, 60, 60)],
            moves=[
                mv("cut", (F(40), F(50)), (F(70), F(50)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_touch_forbidden",
            text_of(gp, pair),
            "reject",
            "CutInForbidden",
            "cut crossing a forbidden region",
        )

    def cut_touches_hole(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[rect(50, 50, 60, 60)],
            moves=[
                mv("cut", (F(40), F(50)), (F(50), F(50)), F(10), F(1200)),
            ],
        )
        return case(
            "boundary_tangency",
            "cut_touch_forbidden",
            text_of(gp, pair),
            "reject",
            "CutInForbidden",
            "cut touching a hole corner",
        )

    add("cut_on_stock_boundary", cut_on_stock_boundary)
    add("cut_endpoint_on_boundary", cut_endpoint_on_boundary)
    add("cut_crosses_stock", cut_crosses_stock)
    add("cut_touches_forbidden_corner", cut_touches_forbidden_corner)
    add("cut_misses_forbidden", cut_misses_forbidden)
    add("cut_crosses_forbidden", cut_crosses_forbidden)
    add("cut_touches_hole", cut_touches_hole)

    # ------------------------------------------------- trigger window
    def trig_at_move_last(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("rapid", (F(50), F(50)), (F(50), F(50)), F(0)),
                mv("rapid", (F(50), F(50)), (F(50), F(50)), F(0)),
                mv("rapid", (F(50), F(50)), (F(50), F(50)), F(0)),
            ],
            triggers=[tg(2, "act_00", -1)],
        )
        return case(
            "boundary_trigger",
            "trigger_index",
            text_of(gp, pair),
            "accept",
            "-",
            "at_move == M-1",
        )

    def trig_at_move_m(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("rapid", (F(50), F(50)), (F(50), F(50)), F(0)),
                mv("rapid", (F(50), F(50)), (F(50), F(50)), F(0)),
                mv("rapid", (F(50), F(50)), (F(50), F(50)), F(0)),
            ],
            triggers=[tg(3, "act_00", -1)],
        )
        return case(
            "boundary_trigger",
            "trigger_index",
            text_of(gp, pair),
            "reject",
            "TriggerIndex",
            "at_move == M",
        )

    def trig_lead_at_limit(rng, gp):
        max_lead = rng.choice((16, 32, 64, 100))
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(5000), max_lead],
            triggers=[tg(0, "act_00", -max_lead)],
        )
        return case(
            "boundary_trigger",
            "trigger_lead",
            text_of(gp, pair),
            "accept",
            "-",
            "lead_ticks == -max_lead_ticks",
        )

    def trig_lead_below_limit(rng, gp):
        max_lead = rng.choice((16, 32, 64, 100))
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(5000), max_lead],
            triggers=[tg(0, "act_00", -max_lead - 1)],
        )
        return case(
            "boundary_trigger",
            "trigger_lead",
            text_of(gp, pair),
            "reject",
            "TriggerLead",
            "lead_ticks == -max_lead_ticks - 1",
        )

    def trig_lead_positive(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(0, "act_00", 1)])
        return case(
            "boundary_trigger",
            "trigger_lead",
            text_of(gp, pair),
            "reject",
            "TriggerLead",
            "lead_ticks == +1",
        )

    def trig_lead_zero(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(0, "act_00", 0)])
        return case(
            "boundary_trigger",
            "trigger_lead",
            text_of(gp, pair),
            "accept",
            "-",
            "lead_ticks == 0",
        )

    def trig_duplicate(rng, gp):
        pair = std_pair(
            gp,
            1,
            triggers=[tg(0, "act_00", -5), tg(0, "act_00", -2)],
        )
        return case(
            "boundary_trigger",
            "trigger_duplicate",
            text_of(gp, pair),
            "reject",
            "TriggerDuplicate",
            "two triggers with the same (at_move, action)",
        )

    def trig_unsorted(rng, gp):
        pair = std_pair(
            gp,
            1,
            triggers=[tg(1, "act_01", -1), tg(0, "act_00", -1)],
        )
        return case(
            "boundary_trigger",
            "trigger_sorting",
            text_of(gp, pair),
            "reject",
            "Schema",
            "trigger rows out of the pinned order",
        )

    def trig_duplicate_unsorted(rng, gp):
        pair = std_pair(
            gp,
            1,
            triggers=[tg(0, "act_00", -1), tg(0, "act_00", -5)],
        )
        return case(
            "boundary_trigger",
            "trigger_sorting",
            text_of(gp, pair),
            "reject",
            "Schema",
            "duplicate (at_move, action) whose rows are not sorted by lead_ticks",
        )

    def trig_action_max_len(rng, gp):
        action = "a" + "b" * 31
        pair = std_pair(gp, 1, triggers=[tg(0, action, -1)])
        return case(
            "boundary_trigger",
            "trigger_action",
            text_of(gp, pair),
            "accept",
            "-",
            "action of exactly 32 characters",
        )

    def trig_action_too_long(rng, gp):
        action = "a" + "b" * 32
        pair = std_pair(gp, 1, triggers=[tg(0, action, -1)])
        return case(
            "boundary_trigger",
            "trigger_action",
            text_of(gp, pair),
            "reject",
            "Schema",
            "action of 33 characters",
        )

    def trig_action_bad_char(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(0, "Act_00", -1)])
        return case(
            "boundary_trigger",
            "trigger_action",
            text_of(gp, pair),
            "reject",
            "Schema",
            "action not matching [a-z][a-z0-9_]*",
        )

    add("trig_at_move_last", trig_at_move_last)
    add("trig_at_move_m", trig_at_move_m)
    add("trig_lead_at_limit", trig_lead_at_limit)
    add("trig_lead_below_limit", trig_lead_below_limit)
    add("trig_lead_positive", trig_lead_positive)
    add("trig_lead_zero", trig_lead_zero)
    add("trig_duplicate", trig_duplicate)
    add("trig_unsorted", trig_unsorted)
    add("trig_duplicate_unsorted", trig_duplicate_unsorted)
    add("trig_action_max_len", trig_action_max_len)
    add("trig_action_too_long", trig_action_too_long)
    add("trig_action_bad_char", trig_action_bad_char)

    # -------------------------------------------------- ordering swaps
    def order_swap_move_lines(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("cut", (F(20), F(20)), (F(60), F(20)), F(10), F(1200)),
                mv("cut", (F(60), F(20)), (F(60), F(60)), F(10), F(1200)),
            ],
        )
        lines = gp.canonical_lines(pair)
        idx = gp.move_line_indices(lines)
        lines[idx[0]], lines[idx[1]] = lines[idx[1]], lines[idx[0]]
        return case(
            "boundary_order",
            "section_order",
            gp.reseal(lines),
            "reject",
            "Discontinuity",
            "two move lines swapped (re-sealed digest)",
        )

    def order_swap_id_depth(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[1], lines[2] = lines[2], lines[1]
        return case(
            "boundary_order",
            "section_order",
            gp.reseal(lines),
            "reject",
            "Schema",
            "id and depth lines swapped",
        )

    def order_forbidden_before_hole(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[rect(20, 20, 30, 30)],
            forbidden=[rect(60, 60, 70, 70)],
        )
        lines = gp.canonical_lines(pair)
        hole_start = lines.index("hole")
        hole_end = hole_start + 1 + len(pair["holes"][0]) + 1
        forb_start = lines.index("forbidden")
        forb_end = forb_start + 1 + len(pair["forbidden"][0]) + 1
        hole_block = lines[hole_start:hole_end]
        forb_block = lines[forb_start:forb_end]
        new_lines = lines[:hole_start] + forb_block + hole_block + lines[forb_end:]
        return case(
            "boundary_order",
            "section_order",
            gp.reseal(new_lines),
            "reject",
            "Schema",
            "forbidden section placed before the hole section",
        )

    def order_triggers_before_moves(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(0, "act_00", -1)])
        lines = gp.canonical_lines(pair)
        moves_idx = lines.index("moves 1")
        trig_idx = lines.index("triggers 1")
        new_lines = lines[:moves_idx] + lines[trig_idx:] + lines[moves_idx:trig_idx]
        return case(
            "boundary_order",
            "section_order",
            gp.reseal(new_lines),
            "reject",
            "Schema",
            "triggers section placed before the moves section",
        )

    def order_move_count_mismatch(rng, gp):
        pair = std_pair(gp, 1)
        lines = gp.canonical_lines(pair)
        lines[lines.index("moves 1")] = "moves 2"
        return case(
            "boundary_order",
            "counts",
            gp.reseal(lines),
            "reject",
            "Schema",
            "move count larger than the number of move lines",
        )

    def order_trigger_count_mismatch(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(0, "act_00", -1)])
        lines = gp.canonical_lines(pair)
        lines[lines.index("triggers 1")] = "triggers 2"
        return case(
            "boundary_order",
            "counts",
            gp.reseal(lines),
            "reject",
            "Schema",
            "trigger count larger than the number of trigger lines",
        )

    add("order_swap_move_lines", order_swap_move_lines)
    add("order_swap_id_depth", order_swap_id_depth)
    add("order_forbidden_before_hole", order_forbidden_before_hole)
    add("order_triggers_before_moves", order_triggers_before_moves)
    add("order_move_count_mismatch", order_move_count_mismatch)
    add("order_trigger_count_mismatch", order_trigger_count_mismatch)

    # ---------------------------------------------------------- digest
    def digest_stale(rng, gp):
        pair = std_pair(gp, 1)
        text = text_of(gp, pair)
        pos = text.rindex("digest ") + 7
        old = text[pos]
        new = "0" if old != "0" else "1"
        return case(
            "boundary_digest",
            "digest_order",
            text[:pos] + new + text[pos + 1 :],
            "reject",
            "DigestMismatch",
            "one hex digit of the digest changed",
        )

    def digest_stale_and_semantic(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("cut", (F(50), F(50)), (F(60), F(50)), F(10), F(6000)),
            ],
        )
        text = text_of(gp, pair)
        pos = text.rindex("digest ") + 7
        old = text[pos]
        new = "0" if old != "0" else "1"
        return case(
            "boundary_digest",
            "digest_order",
            text[:pos] + new + text[pos + 1 :],
            "reject",
            "DigestMismatch",
            "stale digest plus a FeedInvalid (check-order evidence)",
        )

    def digest_ok_with_feed_invalid(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[
                mv("cut", (F(50), F(50)), (F(60), F(50)), F(10), F(6000)),
            ],
        )
        return case(
            "boundary_digest",
            "digest_order",
            text_of(gp, pair),
            "reject",
            "FeedInvalid",
            "same semantic error with a correct digest",
        )

    add("digest_stale", digest_stale)
    add("digest_stale_and_semantic", digest_stale_and_semantic)
    add("digest_ok_with_feed_invalid", digest_ok_with_feed_invalid)

    # ------------------------------------- hole containment thresholds
    def hole_vertex_on_outline(rng, gp):
        pair = std_pair(gp, 1, holes=[rect(10, 20, 30, 40)])
        return case(
            "boundary_hole",
            "hole_outside",
            text_of(gp, pair),
            "reject",
            "HoleOutside",
            "hole vertex exactly on the outline boundary (not strictly Inside)",
        )

    def hole_edge_on_outline(rng, gp):
        pair = std_pair(gp, 1, holes=[rect(10, 10, 30, 30)])
        return case(
            "boundary_hole",
            "hole_outside",
            text_of(gp, pair),
            "reject",
            "HoleOutside",
            "hole edge lying on the outline boundary",
        )

    def holes_touching(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[rect(20, 20, 30, 30), rect(30, 30, 40, 40)],
        )
        return case(
            "boundary_hole",
            "hole_outside",
            text_of(gp, pair),
            "reject",
            "HoleOutside",
            "two holes touching in one corner",
        )

    def holes_overlapping(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[rect(20, 20, 40, 40), rect(30, 30, 50, 50)],
        )
        return case(
            "boundary_hole",
            "hole_outside",
            text_of(gp, pair),
            "reject",
            "HoleOutside",
            "two overlapping holes",
        )

    def hole_equal_outline(rng, gp):
        pair = std_pair(gp, 1, holes=[rect(10, 10, 90, 90)])
        return case(
            "boundary_hole",
            "hole_outside",
            text_of(gp, pair),
            "reject",
            "HoleOutside",
            "hole identical to the outline",
        )

    add("hole_vertex_on_outline", hole_vertex_on_outline)
    add("hole_edge_on_outline", hole_edge_on_outline)
    add("holes_touching", holes_touching)
    add("holes_overlapping", holes_overlapping)
    add("hole_equal_outline", hole_equal_outline)

    # ------------------------------------------ simplicity thresholds
    def bowtie_outline(rng, gp):
        # a bow-tie with non-zero area, so the primary code is the simplicity one
        pair = std_pair(gp, 1, outline=ring((10, 10), (90, 80), (90, 20), (10, 80)))
        return case(
            "boundary_simple",
            "collinear_foldback",
            text_of(gp, pair),
            "reject",
            "NonSimpleOutline",
            "bow-tie outline: non-adjacent edges cross",
        )

    def repeated_nonadjacent_vertex(rng, gp):
        pair = std_pair(
            gp,
            1,
            outline=ring((10, 10), (90, 10), (90, 90), (10, 10), (50, 50)),
        )
        return case(
            "boundary_simple",
            "collinear_foldback",
            text_of(gp, pair),
            "reject",
            "NonSimpleOutline",
            "non-adjacent repeated vertex",
        )

    def vertex_on_nonadjacent_edge(rng, gp):
        pair = std_pair(
            gp,
            1,
            outline=ring((10, 10), (90, 10), (90, 90), (50, 10), (10, 90)),
        )
        return case(
            "boundary_simple",
            "collinear_foldback",
            text_of(gp, pair),
            "reject",
            "NonSimpleOutline",
            "vertex lying on a non-adjacent edge",
        )

    def hole_repeated_closing_vertex(rng, gp):
        pair = std_pair(
            gp,
            1,
            holes=[ring((20, 20), (40, 20), (40, 40), (20, 40), (20, 20))],
        )
        return case(
            "boundary_simple",
            "repeated_vertex",
            text_of(gp, pair),
            "reject",
            None,
            "hole repeating its closing vertex (section 4.2 says non-closing)",
        )

    add("bowtie_outline", bowtie_outline)
    add("repeated_nonadjacent_vertex", repeated_nonadjacent_vertex)
    add("vertex_on_nonadjacent_edge", vertex_on_nonadjacent_edge)
    add("hole_repeated_closing_vertex", hole_repeated_closing_vertex)

    # ------------------------------------------ integer domain limits
    def max_lead_i32_max(rng, gp):
        pair = std_pair(gp, 1, limits=[F(0), F(100), F(0), F(100), F(5000), 2147483647])
        return case(
            "boundary_int",
            "int_range",
            text_of(gp, pair),
            "accept",
            "-",
            "max_lead_ticks at i32::MAX",
        )

    def max_lead_i32_over(rng, gp):
        pair = std_pair(gp, 1, limits=[F(0), F(100), F(0), F(100), F(5000), 2147483648])
        return case(
            "boundary_int",
            "int_range",
            text_of(gp, pair),
            "reject",
            "Schema",
            "max_lead_ticks one above i32::MAX",
        )

    def lead_i32_min(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(5000), 2147483647],
            triggers=[tg(0, "act_00", -2147483648)],
        )
        return case(
            "boundary_int",
            "int_range",
            text_of(gp, pair),
            "reject",
            "TriggerLead",
            "lead_ticks at i32::MIN (outside the lead window)",
        )

    def lead_i32_under(rng, gp):
        pair = std_pair(
            gp,
            1,
            limits=[F(0), F(100), F(0), F(100), F(5000), 2147483647],
            triggers=[tg(0, "act_00", -2147483649)],
        )
        return case(
            "boundary_int",
            "int_range",
            text_of(gp, pair),
            "reject",
            "Schema",
            "lead_ticks one below i32::MIN",
        )

    def at_move_u32_max(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(4294967295, "act_00", -1)])
        return case(
            "boundary_int",
            "int_range",
            text_of(gp, pair),
            "reject",
            "TriggerIndex",
            "at_move at u32::MAX",
        )

    def at_move_u32_over(rng, gp):
        pair = std_pair(gp, 1, triggers=[tg(4294967296, "act_00", -1)])
        return case(
            "boundary_int",
            "int_range",
            text_of(gp, pair),
            "reject",
            "Schema",
            "at_move one above u32::MAX",
        )

    add("max_lead_i32_max", max_lead_i32_max)
    add("max_lead_i32_over", max_lead_i32_over)
    add("lead_i32_min", lead_i32_min)
    add("lead_i32_under", lead_i32_under)
    add("at_move_u32_max", at_move_u32_max)
    add("at_move_u32_over", at_move_u32_over)

    # ------------------------------------- degenerate moves and layers
    def cut_zero_length(rng, gp):
        pair = std_pair(
            gp,
            1,
            moves=[mv("cut", (F(50), F(50)), (F(50), F(50)), F(10), F(1200))],
        )
        return case(
            "boundary_move",
            "cut_zero_length",
            text_of(gp, pair),
            "accept",
            "-",
            "cut segment of zero length inside the stock",
        )

    def layer_equal_depth(rng, gp):
        pair = std_pair(
            gp,
            1,
            depth=F(10),
            moves=[mv("cut", (F(20), F(20)), (F(60), F(20)), F(10), F(1200))],
        )
        return case(
            "boundary_move",
            "layer_window",
            text_of(gp, pair),
            "accept",
            "-",
            "layer_z exactly equal to the depth",
        )

    def layer_above_depth(rng, gp):
        pair = std_pair(
            gp,
            1,
            depth=F(10),
            moves=[mv("cut", (F(20), F(20)), (F(60), F(20)), F(11), F(1200))],
        )
        return case(
            "boundary_move",
            "layer_window",
            text_of(gp, pair),
            "reject",
            "DepthInvalid",
            "layer_z one unit above the depth",
        )

    add("cut_zero_length", cut_zero_length)
    add("layer_equal_depth", layer_equal_depth)
    add("layer_above_depth", layer_above_depth)

    # ------------------------------------------------ concave stock
    NOTCH = [
        (0, 0),
        (30, 0),
        (30, 20),
        (70, 20),
        (70, 0),
        (100, 0),
        (100, 100),
        (0, 100),
    ]

    def concave_stock_cut_on_edge(rng, gp):
        pair = std_pair(
            gp,
            1,
            stock=ring(*NOTCH),
            outline=rect(10, 30, 90, 90),
            moves=[mv("cut", (F(30), F(20)), (F(70), F(20)), F(10), F(1200))],
        )
        return case(
            "boundary_stock",
            "cut_on_boundary",
            text_of(gp, pair),
            "accept",
            "-",
            "cut along the notch edge of a concave stock (boundary allowed)",
        )

    def concave_stock_cut_in_notch(rng, gp):
        pair = std_pair(
            gp,
            1,
            stock=ring(*NOTCH),
            outline=rect(10, 30, 90, 90),
            moves=[mv("cut", (F(40), F(10)), (F(60), F(10)), F(10), F(1200))],
        )
        return case(
            "boundary_stock",
            "cut_crosses_stock",
            text_of(gp, pair),
            "reject",
            "CutOutsideStock",
            "cut entirely inside the notch of a concave stock",
        )

    def concave_stock_cut_through_vertex(rng, gp):
        pair = std_pair(
            gp,
            1,
            stock=ring(*NOTCH),
            outline=rect(10, 30, 90, 90),
            moves=[mv("cut", (F(30), F(20)), (F(30), F(60)), F(10), F(1200))],
        )
        return case(
            "boundary_stock",
            "cut_crosses_stock",
            text_of(gp, pair),
            "accept",
            "-",
            "cut from a reflex vertex into the stock interior",
        )

    add("concave_stock_cut_on_edge", concave_stock_cut_on_edge)
    add("concave_stock_cut_in_notch", concave_stock_cut_in_notch)
    add("concave_stock_cut_through_vertex", concave_stock_cut_through_vertex)

    # ----------------------------------------- non-simple (star) stock
    #
    # Section 4.2 item 5 checks the outline, the holes and the forbidden
    # regions for simplicity, but never the stock polygon, so a self-
    # intersecting stock is a legal input.  The interior of such a polygon is
    # not defined by the grammar, and the two implementations resolve it
    # differently.
    STAR = [(0, 10), (-6, -8), (9, 3), (-9, 3), (6, -8)]

    def star_pair(rng, gp, move):
        return std_pair(
            gp,
            1,
            stock=ring(*STAR),
            outline=rect(-20, -20, 20, 20),
            limits=[F(-20), F(20), F(-20), F(20), F(5000), 64],
            moves=[move],
        )

    def nonsimple_stock_cut_exits(rng, gp):
        # Both endpoints are inside the star, but the segment passes through a
        # point that is outside under every fill convention: the cut leaves the
        # stock, so section 4.2 item 11 mandates CutOutsideStock.
        a, b = rng.choice(
            [
                ((-7, 2), (-5, -7)),
                ((-7, 2), (-3, -2)),
                ((-7, 2), (-4, -6)),
            ]
        )
        pair = star_pair(
            rng,
            gp,
            mv(
                "cut",
                (F(a[0]), F(a[1])),
                (F(b[0]), F(b[1])),
                F(10),
                F(1200),
            ),
        )
        return case(
            "boundary_stock",
            "nonsimple_stock",
            text_of(gp, pair),
            "reject",
            "CutOutsideStock",
            "cut leaves a self-intersecting stock (midpoint outside)",
        )

    def nonsimple_stock_cut_to_tip(rng, gp):
        # The segment leaves the central region and enters an arm exactly at
        # the point where two star edges cross: contained under the nonzero
        # fill, outside under the even-odd fill.
        pair = star_pair(
            rng,
            gp,
            mv("cut", (F(0), F(0)), (F(9), F(3)), F(10), F(1200)),
        )
        return case(
            "boundary_stock",
            "nonsimple_stock_ambiguous",
            text_of(gp, pair),
            "reject",
            None,
            "cut through the crossing point of a self-intersecting stock",
        )

    def nonsimple_stock_cut_endpoint_outside(rng, gp):
        pair = star_pair(
            rng,
            gp,
            mv("cut", (F(6), F(0)), (F(5), F(1)), F(10), F(1200)),
        )
        return case(
            "boundary_stock",
            "nonsimple_stock",
            text_of(gp, pair),
            "reject",
            "CutOutsideStock",
            "cut with an endpoint outside a self-intersecting stock",
        )

    def nonsimple_stock_cut_along_edge(rng, gp):
        pair = star_pair(
            rng,
            gp,
            mv("cut", (F(9), F(3)), (F(-9), F(3)), F(10), F(1200)),
        )
        return case(
            "boundary_stock",
            "nonsimple_stock_ambiguous",
            text_of(gp, pair),
            "reject",
            None,
            "cut along a star edge of a self-intersecting stock",
        )

    def nonsimple_stock_no_cut(rng, gp):
        pair = star_pair(
            rng,
            gp,
            mv("rapid", (F(0), F(0)), (F(1), F(1)), F(0)),
        )
        return case(
            "boundary_stock",
            "nonsimple_stock",
            text_of(gp, pair),
            "accept",
            "-",
            "self-intersecting stock with a rapid move (no containment test)",
        )

    add("nonsimple_stock_cut_exits", nonsimple_stock_cut_exits)
    add("nonsimple_stock_cut_to_tip", nonsimple_stock_cut_to_tip)
    add("nonsimple_stock_cut_endpoint_outside", nonsimple_stock_cut_endpoint_outside)
    add("nonsimple_stock_cut_along_edge", nonsimple_stock_cut_along_edge)
    add("nonsimple_stock_no_cut", nonsimple_stock_no_cut)

    return builders


# ------------------------------------------------------------- corruption


GOLDEN_PAIR = """camel/cam-pair@0
id p0001
depth 10/1
limits 0/1 100/1 0/1 100/1 5000/1 64
stock
0/1 0/1
100/1 0/1
100/1 100/1
0/1 100/1
end
outline
10/1 10/1
90/1 10/1
90/1 90/1
10/1 90/1
end
hole
40/1 40/1
60/1 40/1
60/1 60/1
40/1 60/1
end
forbidden
20/1 20/1
35/1 20/1
35/1 35/1
20/1 35/1
end
moves 5
move rapid 5/1 5/1 10/1 10/1 0/1 -
move cut 10/1 10/1 90/1 10/1 10/1 1200/1
move cut 90/1 10/1 90/1 90/1 10/1 1200/1
move cut 90/1 90/1 10/1 90/1 10/1 1200/1
move cut 10/1 90/1 10/1 10/1 10/1 1200/1
triggers 1
trigger 1 spindle_on -20
digest 1bfe285084ddea5e1e03a8bcb095f28ffa9d8dcb67f6699376397e066aae0058
"""


def corruption_ops():
    """Schema-corruption mutations: byte flips, line drops, key reordering.

    The corruption target is drawn from three bases: the P2 mutation base, a
    family-valid pair, and the normative golden pair of AGENT-PROMPTS.md
    section 4.3.
    """

    def base_text(rng, gp):
        choice = rng.randrange(3)
        if choice == 0:
            return text_of(gp, gp.base_pair())
        if choice == 1:
            params = gp.valid_params(random.Random(rng.randrange(1 << 30)), rng.randrange(200))
            pair, _family = gp.build_valid_pair(random.Random(rng.randrange(1 << 30)), 3, params)
            return gp.serialize(pair)
        return GOLDEN_PAIR

    def byte_flip(rng, gp):
        text = base_text(rng, gp)
        index = rng.randrange(len(text))
        char = text[index]
        alphabet = "abcdefghijklmnopqrstuvwxyz0123456789/ -"
        replacement = rng.choice([c for c in alphabet if c != char])
        return text[:index] + replacement + text[index + 1 :]

    def byte_flip_in_digest(rng, gp):
        text = base_text(rng, gp)
        index = rng.randrange(text.rindex("digest ") + 7, len(text) - 1)
        char = text[index]
        alphabet = "0123456789abcdef"
        replacement = rng.choice([c for c in alphabet if c != char])
        return text[:index] + replacement + text[index + 1 :]

    def line_drop(rng, gp):
        text = base_text(rng, gp)
        lines = text.split("\n")[:-1]
        index = rng.randrange(len(lines))
        del lines[index]
        return "\n".join(lines) + "\n"

    def key_reorder_id_depth(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        lines[1], lines[2] = lines[2], lines[1]
        return "\n".join(lines) + "\n"

    def key_reorder_limits(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        fields = lines[3].split(" ")
        fields[1], fields[2] = fields[2], fields[1]
        lines[3] = " ".join(fields)
        return "\n".join(lines) + "\n"

    def key_reorder_sections(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        stock = lines.index("stock")
        outline = lines.index("outline")
        block = lines[stock : outline + 1]
        # swap the stock and outline section blocks
        new_lines = lines[:stock] + block[5:] + block[:5] + lines[outline + 1 :]
        return "\n".join(new_lines) + "\n"

    def key_reorder_point_lines(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        stock = lines.index("stock")
        lines[stock + 1], lines[stock + 2] = lines[stock + 2], lines[stock + 1]
        return "\n".join(lines) + "\n"

    def trailing_space(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        index = rng.randrange(len(lines))
        lines[index] = lines[index] + " "
        return "\n".join(lines) + "\n"

    def blank_line(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        index = rng.randrange(len(lines) + 1)
        lines.insert(index, "")
        return "\n".join(lines) + "\n"

    def missing_final_lf(rng, gp):
        return base_text(rng, gp)[:-1]

    def double_final_lf(rng, gp):
        return base_text(rng, gp) + "\n"

    def crlf_line_endings(rng, gp):
        return base_text(rng, gp).replace("\n", "\r\n")

    def empty_file(rng, gp):
        return ""

    def non_ascii_byte(rng, gp):
        text = base_text(rng, gp)
        index = rng.randrange(len(text))
        return text[:index] + "\u00e9" + text[index + 1 :]

    def version_uppercase(rng, gp):
        return base_text(rng, gp).replace("camel/cam-pair@0", "camel/CAM-pair@0", 1)

    def truncate_last_line(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        del lines[-1]
        return "\n".join(lines) + "\n"

    def duplicate_line(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        index = rng.randrange(len(lines))
        lines.insert(index, lines[index])
        return "\n".join(lines) + "\n"

    def swap_adjacent_lines(rng, gp):
        lines = base_text(rng, gp).split("\n")[:-1]
        index = rng.randrange(len(lines) - 1)
        lines[index], lines[index + 1] = lines[index + 1], lines[index]
        return "\n".join(lines) + "\n"

    def null_byte(rng, gp):
        text = base_text(rng, gp)
        index = rng.randrange(len(text))
        return text[:index] + "\x00" + text[index + 1 :]

    return [
        ("truncate_last_line", truncate_last_line, "the last line removed"),
        ("duplicate_line", duplicate_line, "one line duplicated"),
        ("swap_adjacent_lines", swap_adjacent_lines, "two adjacent lines swapped"),
        ("null_byte", null_byte, "a NUL byte inserted"),
        ("byte_flip", byte_flip, "byte flip in the body"),
        ("byte_flip_in_digest", byte_flip_in_digest, "byte flip in the digest line"),
        ("line_drop", line_drop, "one line dropped"),
        ("key_reorder_id_depth", key_reorder_id_depth, "id and depth lines swapped"),
        ("key_reorder_limits", key_reorder_limits, "min_x and max_x swapped"),
        ("key_reorder_sections", key_reorder_sections, "stock and outline sections swapped"),
        ("key_reorder_point_lines", key_reorder_point_lines, "two stock vertices swapped"),
        ("trailing_space", trailing_space, "trailing space on a line"),
        ("blank_line", blank_line, "a blank line inserted"),
        ("missing_final_lf", missing_final_lf, "the final LF removed"),
        ("double_final_lf", double_final_lf, "a second final LF appended"),
        ("crlf_line_endings", crlf_line_endings, "CRLF line endings"),
        ("empty_file", empty_file, "empty file"),
        ("non_ascii_byte", non_ascii_byte, "non-ASCII byte (outside the API's &str domain)"),
        ("version_uppercase", version_uppercase, "version line with upper-case letters"),
    ]


# --------------------------------------------------------- mixed (semantic)
#
# Resealed semantic mutations of a valid pair: the digest is recomputed, so
# the primary code is the semantic one (check-order evidence).


def mixed_builders():
    """Resealed semantic mutations of a valid pair.

    Each builder returns (pair, expected_primary_code, note).  The digest is
    recomputed, so the primary code is the semantic one and the pinned check
    order is exercised.
    """
    builders = []

    def add(name, fn):
        builders.append((name, fn))

    def base(rng, gp):
        return gp.base_pair()

    def move_out_of_bounds(rng, gp):
        pair = base(rng, gp)
        pair["moves"][0]["to"] = (F(150), F(50))
        return pair, "MoveOutOfBounds", "move endpoint outside the limits rectangle"

    def discontinuity(rng, gp):
        pair = base(rng, gp)
        pair["moves"][2]["from"] = (F(11), F(11))
        return pair, "Discontinuity", "move chain broken"

    def feed_invalid(rng, gp):
        pair = base(rng, gp)
        pair["moves"][0]["feed"] = F(0)
        return pair, "FeedInvalid", "cut feed of zero"

    def depth_invalid_layer(rng, gp):
        pair = base(rng, gp)
        pair["moves"][0]["layer"] = F(11)
        return pair, "DepthInvalid", "layer_z above the depth"

    def depth_invalid_zero(rng, gp):
        pair = base(rng, gp)
        pair["depth"] = F(0)
        return pair, "DepthInvalid", "depth of zero"

    def cut_outside_stock(rng, gp):
        pair = base(rng, gp)
        pair["stock"] = rect(0, 0, 50, 50)
        return pair, "CutOutsideStock", "cut leaves the (shrunken) stock"

    def cut_in_forbidden(rng, gp):
        pair = base(rng, gp)
        gp.set_move_endpoint(pair, 0, "to", (F(65), F(65)))
        return pair, "CutInForbidden", "cut through a forbidden region"

    def hole_outside(rng, gp):
        pair = base(rng, gp)
        pair["holes"][0] = rect(95, 95, 105, 105)
        return pair, "HoleOutside", "hole vertex outside the outline"

    def rapid_with_feed(rng, gp):
        pair = base(rng, gp)
        pair["moves"][-1]["kind"] = "rapid"
        pair["moves"][-1]["feed"] = F(1200)
        return pair, "FeedInvalid", "rapid move carrying a numeric feed"

    def cut_without_feed(rng, gp):
        pair = base(rng, gp)
        pair["moves"][0]["feed"] = None
        return pair, "FeedInvalid", "cut move with feed '-'"

    add("move_out_of_bounds", move_out_of_bounds)
    add("discontinuity", discontinuity)
    add("feed_invalid", feed_invalid)
    add("depth_invalid_layer", depth_invalid_layer)
    add("depth_invalid_zero", depth_invalid_zero)
    add("cut_outside_stock", cut_outside_stock)
    add("cut_in_forbidden", cut_in_forbidden)
    add("hole_outside", hole_outside)
    add("rapid_with_feed", rapid_with_feed)
    add("cut_without_feed", cut_without_feed)
    return builders


# ------------------------------------------------------------- adjudication
#
# Pre-registered adjudication table: topic -> the section of AGENT-PROMPTS.md
# that decides the case.  The intent carried by each case is the reading of
# that section; the two implementations are then measured against it.

TOPIC_REFERENCE = {
    "limits_equal_accept": REF_LIMITS,
    "limits_equal_outside": REF_LIMITS,
    "limits_sanity": REF_LIMITS,
    "feed_limit_equal": REF_LIMITS,
    "feed_limit_over": "section 4.1 move line (feed <= max_feed); section 4.2 item 9",
    "lead_window_edge": REF_TRIG,
    "rat_bound": REF_BOUND,
    "canonical_vs_bound": REF_ORDER,
    "canonical_form": REF_CANON,
    "denominator_grid": REF_CANON,
    "zero_area_hole": REF_EMPTY,
    "zero_area_stock": REF_EMPTY,
    "empty_geometry": REF_EMPTY,
    "collinear_continuation": REF_SIMPLE,
    "collinear_foldback": REF_SIMPLE,
    "cut_on_boundary": REF_STOCK,
    "cut_crosses_stock": REF_STOCK,
    "cut_touch_forbidden": REF_FORB,
    "trigger_index": REF_TRIG,
    "trigger_lead": REF_TRIG,
    "trigger_duplicate": REF_TRIG,
    "trigger_sorting": REF_SORT,
    "trigger_action": "section 4.1 trigger line (action pattern)",
    "section_order": REF_SECT,
    "counts": "section 4.2 item 1 (counts vs lines)",
    "digest_order": REF_DIGEST,
    "hole_outside": "section 4.2 item 7 (HoleOutside)",
    "nonsimple_stock": "section 4.2 item 11 (cut containment) with a stock polygon that "
    "section 4.2 never requires to be simple",
    "nonsimple_stock_ambiguous": "section 4.2 item 11; the interior of a self-intersecting "
    "stock polygon is not defined by the grammar",
    "repeated_vertex": "section 4.2 item 5 (repeated non-closing vertex)",
    "int_range": "section 4.1 integer fields; SPEC.md section 6 (i32/u32 domain limits)",
    "cut_zero_length": "section 4.2 item 11 (degenerate segment)",
    "layer_window": "section 4.2 item 10 (0 <= layer_z <= depth)",
    "corruption": REF_TEXT,
    "family_random": "section 4.1 grammar as a whole",
    "mixed_semantic": "section 4.2 semantic items",
}


# Topics whose outcome the grammar does not decide: a disagreement there is
# AMBIGUOUS even when one side matches the pre-registered intent.
AMBIGUOUS_TOPICS = {
    "nonsimple_stock_ambiguous",
    "repeated_vertex",
    "zero_area_stock",
}


def adjudicate(entry, oracle_res, rust_res):
    """Classify a disagreement.  Returns (class, subtype, explanation)."""
    intent_v = entry["intent_verdict"]
    intent_c = entry["intent_code"]
    o_verdict = oracle_res["verdict"]
    r_verdict = rust_res["verdict"]
    o_code = oracle_res["code"]
    r_code = rust_res["code"]
    reference = TOPIC_REFERENCE.get(entry["topic"], "no pre-registered reference")

    def side_ok(verdict, code):
        if verdict != intent_v:
            return False
        if intent_c is None:
            return True
        if intent_c == "-":
            return code == "-"
        return code == intent_c

    o_ok = side_ok(o_verdict, o_code)
    r_ok = side_ok(r_verdict, r_code)

    if entry["topic"] in AMBIGUOUS_TOPICS:
        return (
            "AMBIGUOUS",
            "grammar_does_not_decide",
            "%s; the oracle says %s/%s and the Rust verifier says %s/%s, and the grammar "
            "does not decide which is right" % (reference, o_verdict, o_code, r_verdict, r_code),
        )

    if o_ok and r_ok:
        return ("NONE", "none", "both sides match the pre-registered intent")
    if r_ok and not o_ok:
        return (
            "VERIFIER_BUG",
            "python_oracle",
            "the Python oracle disagrees with %s; the Rust verifier matches it "
            "(camel-cam-core untouched: reported, not patched)" % reference,
        )
    if o_ok and not r_ok:
        return (
            "VERIFIER_BUG",
            "rust_camel_cam_core",
            "camel-cam-core 0.1.1 disagrees with %s; the Python oracle matches it "
            "(published crate NOT patched: root decides 0.1.2)" % reference,
        )
    # Neither side matches the pre-registered intent.
    if o_verdict == r_verdict and o_code == r_code:
        return (
            "GENERATOR_BUG",
            "wrong_expectation",
            "both implementations agree, so the pre-registered expectation of "
            "this fuzzer case is wrong (fix the case, not the implementations)",
        )
    if intent_v == "accept":
        return (
            "GENERATOR_BUG",
            "malformed_case",
            "both implementations reject a case this fuzzer built as valid; the "
            "generated text is malformed (fix the generator)",
        )
    return (
        "AMBIGUOUS",
        "both_sides_differ",
        "neither side matches %s; the grammar does not decide this case" % reference,
    )


# -------------------------------------------------------------- evaluation


def evaluate_chunk(gp, entries, work_dir, verifier):
    """Write the entries, run the Rust verifier, and compare every pair."""
    os.makedirs(work_dir, exist_ok=True)
    paths = []
    for index, entry in enumerate(entries):
        path = os.path.join(work_dir, "%06d.pair" % index)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(entry["text"])
        paths.append(path)

    proc = subprocess.run([verifier] + paths, capture_output=True, text=True)
    rust = {}
    for line in proc.stdout.splitlines():
        parts = line.split(" ")
        if len(parts) < 3:
            continue
        action = parts[0]
        path = parts[1]
        payload = " ".join(parts[2:])
        if action == "accept":
            rust[path] = {"verdict": "accept", "code": "-", "codes": [], "digest": payload}
        else:
            codes = payload.split(",")
            rust[path] = {
                "verdict": "reject",
                "code": codes[0] if codes else "-",
                "codes": codes,
                "digest": None,
            }
    stderr_head = proc.stderr[:4000]
    return paths, rust, stderr_head


def compare(entry, oracle_res, rust_res):
    """Compare one pair on the four dimensions.  Returns a list of differences."""
    diffs = []
    if oracle_res["verdict"] != rust_res["verdict"]:
        diffs.append("verdict")
    if oracle_res["code"] != rust_res["code"]:
        diffs.append("primary_code")
    if list(oracle_res["codes"]) != list(rust_res["codes"]):
        if sorted(oracle_res["codes"]) == sorted(rust_res["codes"]):
            diffs.append("code_order_only")
        else:
            diffs.append("code_multiset")
    if oracle_res["verdict"] == "accept" and rust_res["verdict"] == "accept":
        if oracle_res["digest"] != rust_res["digest"]:
            diffs.append("digest")
    return diffs


# ------------------------------------------------------------------ driver


def generate_entry(gp, seed, local, boundary, corrupts, mixed):
    """Deterministic generation of one fuzz case."""
    rng = random.Random("camel-fuzz:%d:%d" % (seed, local))
    kind = local % 5
    if kind == 0:
        # (a) family-random, valid families.
        index = local // 5
        params = gp.valid_params(rng, index)
        pair, family = gp.build_valid_pair(rng, index, params)
        return case(
            "family_random_valid",
            "family_random",
            gp.serialize(pair),
            "accept",
            "-",
            "valid family %s" % family,
        )
    if kind == 1:
        # (a) family-random, the 15 invalid families of gen_pairs.
        code, generator = gp.INVALID_FAMILIES[(local // 5) % len(gp.INVALID_FAMILIES)]
        produced = generator(rng)
        name, text = produced[(local // (5 * len(gp.INVALID_FAMILIES))) % len(produced)]
        return case(
            "family_random_invalid",
            "family_random",
            text,
            "reject",
            code,
            "invalid family %s / %s" % (code, name),
        )
    if kind == 2:
        # (b) boundary-targeted mutations.
        name, builder = boundary[(local // 5) % len(boundary)]
        entry = builder(rng, gp)
        entry["note"] = "%s (%s)" % (entry["note"], name)
        return entry
    if kind == 3:
        # (c) schema corruption.
        name, op, note = corrupts[(local // 5) % len(corrupts)]
        text = op(rng, gp)
        return case(
            "corruption",
            "corruption",
            text,
            "reject",
            None,
            "%s (%s)" % (note, name),
        )
    # (d) mixed: resealed semantic mutations of a valid pair.
    name, builder = mixed[(local // 5) % len(mixed)]
    pair, code, note = builder(rng, gp)
    return case(
        "mixed_semantic",
        "mixed_semantic",
        gp.serialize(pair),
        "reject",
        code,
        "resealed semantic mutation (%s): %s" % (name, note),
    )


def replay_fixtures(gp, args):
    """Read-only replay of the existing P2 / held-out corpora.

    The fixtures are never modified: they are copied into the work directory,
    verified, and compared against the oracle.
    """
    roots = [
        os.path.join(CAM_ROOT, "fixtures", "p2"),
        os.path.join(CAM_ROOT, "fixtures", "heldout"),
    ]
    items = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for name in sorted(filenames):
                if not name.endswith(".pair"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, "r", encoding="ascii") as handle:
                    items.append((os.path.relpath(path, CAM_ROOT), handle.read()))

    work_dir = os.path.join(args.work, "fixture-replay")
    os.makedirs(work_dir, exist_ok=True)
    entries = [
        {"family": "fixture_replay", "topic": "family_random", "text": text,
         "intent_verdict": "accept", "intent_code": None, "note": rel}
        for (rel, text) in items
    ]
    paths, rust, stderr_head = evaluate_chunk(gp, entries, work_dir, args.verifier)
    differences = []
    counts = {"accept": 0, "reject": 0}
    for index, entry in enumerate(entries):
        oracle_res = gp.oracle(entry["text"])
        counts[oracle_res["verdict"]] += 1
        rust_res = rust.get(paths[index])
        diffs = compare(entry, oracle_res, rust_res or
                        {"verdict": "?", "code": "?", "codes": [], "digest": None})
        if diffs:
            differences.append(
                {
                    "fixture": entry["note"],
                    "difference": diffs,
                    "oracle": oracle_res,
                    "rust": rust_res,
                }
            )
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        os.rmdir(work_dir)
    except OSError:
        pass
    payload = {
        "fixtures": len(entries),
        "roots": [os.path.relpath(root, CAM_ROOT) for root in roots],
        "verdicts": counts,
        "differences": differences,
        "verifier_stderr_head": stderr_head,
    }
    with open(os.path.join(args.out, "%s-fixture-replay.json" % args.tag), "w", encoding="utf-8",
              newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return payload


def replay_repros(gp, args):
    """Replay the .pair files of a directory (e.g. camel/results/repros).

    The files are copied into the work directory, verified, and compared
    against the oracle; nothing in the replayed directory is modified.
    """
    items = []
    for dirpath, dirnames, filenames in os.walk(args.replay_repros):
        dirnames.sort()
        for name in sorted(filenames):
            if not name.endswith(".pair"):
                continue
            path = os.path.join(dirpath, name)
            with open(path, "r", encoding="ascii") as handle:
                items.append((os.path.relpath(path, CAM_ROOT), handle.read()))
    items.sort()

    work_dir = os.path.join(args.work, "repro-replay")
    os.makedirs(work_dir, exist_ok=True)
    entries = [
        {"family": "repro_replay", "topic": "nonsimple_stock", "text": text,
         "intent_verdict": "reject", "intent_code": None, "note": rel}
        for (rel, text) in items
    ]
    paths, rust, stderr_head = evaluate_chunk(gp, entries, work_dir, args.verifier)
    records = []
    differences = 0
    for index, entry in enumerate(entries):
        oracle_res = gp.oracle(entry["text"])
        rust_res = rust.get(paths[index]) or {
            "verdict": "?", "code": "?", "codes": [], "digest": None
        }
        diffs = compare(entry, oracle_res, rust_res)
        if diffs:
            differences += 1
        records.append(
            {
                "repro": entry["note"],
                "difference": diffs,
                "oracle": {
                    "verdict": oracle_res["verdict"],
                    "code": oracle_res["code"],
                    "codes": oracle_res["codes"],
                },
                "rust": {
                    "verdict": rust_res["verdict"],
                    "code": rust_res["code"],
                    "codes": rust_res["codes"],
                    "digest": rust_res["digest"],
                },
            }
        )
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        os.rmdir(work_dir)
    except OSError:
        pass

    payload = {
        "repros": len(entries),
        "root": os.path.relpath(args.replay_repros, CAM_ROOT),
        "differences": differences,
        "records": records,
        "verifier": args.verifier,
        "verifier_stderr_head": stderr_head,
    }
    out_path = os.path.join(args.out, "%s-replay-repros.json" % args.tag)
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps({"repros": len(entries), "differences": differences}, indent=2))
    return payload


def chunk_path(out_dir, index, tag="fuzz"):
    return os.path.join(out_dir, "%s-chunk-%04d.json" % (tag, index))


def run_chunk(gp, chunk_index, start, end, args, boundary, corrupts, mixed):
    entries = []
    for position in range(start, end):
        seed = args.seed_start + position // args.per_seed
        local = position % args.per_seed
        try:
            entries.append(generate_entry(gp, seed, local, boundary, corrupts, mixed))
        except Exception as exc:  # generator bug: record and continue
            entries.append(
                case(
                    "generator_error",
                    "family_random",
                    "",
                    "reject",
                    None,
                    "generator raised %s: %s" % (type(exc).__name__, exc),
                )
            )
    work_dir = os.path.join(args.work, "chunk-%04d" % chunk_index)
    paths, rust, stderr_head = evaluate_chunk(gp, entries, work_dir, args.verifier)

    stats = {
        "pairs": len(entries),
        "verdicts": {"accept": 0, "reject": 0},
        "codes": {},
        "families": {},
        "topics": {},
        "oracle_vs_intent_mismatches": 0,
        "disagreements": 0,
        "disagreement_classes": {},
    }
    disagreements = []
    intent_mismatches = []
    repro_dir = os.path.join(args.out, "repros")
    for index, entry in enumerate(entries):
        path = paths[index]
        oracle_res = gp.oracle(entry["text"])
        rust_res = rust.get(path)
        stats["families"][entry["family"]] = stats["families"].get(entry["family"], 0) + 1
        stats["topics"][entry["topic"]] = stats["topics"].get(entry["topic"], 0) + 1
        stats["verdicts"][oracle_res["verdict"]] += 1
        code = oracle_res["code"]
        if code != "-":
            stats["codes"][code] = stats["codes"].get(code, 0) + 1
        intent_ok = entry["intent_verdict"] == oracle_res["verdict"] and (
            entry["intent_code"] is None or entry["intent_code"] == oracle_res["code"]
        )
        if not intent_ok:
            stats["oracle_vs_intent_mismatches"] += 1
            intent_mismatches.append(
                {
                    "chunk": chunk_index,
                    "index": index,
                    "family": entry["family"],
                    "topic": entry["topic"],
                    "note": entry["note"],
                    "intent": {
                        "verdict": entry["intent_verdict"],
                        "code": entry["intent_code"],
                    },
                    "oracle": {
                        "verdict": oracle_res["verdict"],
                        "code": oracle_res["code"],
                        "codes": oracle_res["codes"],
                    },
                }
            )
        if rust_res is None:
            diffs = ["no_verifier_output"]
        else:
            diffs = compare(entry, oracle_res, rust_res)
        if not diffs:
            continue
        stats["disagreements"] += 1
        klass, subtype, explanation = adjudicate(entry, oracle_res, rust_res or
                                                {"verdict": "?", "code": "?", "codes": [],
                                                 "digest": None})
        stats["disagreement_classes"][klass] = stats["disagreement_classes"].get(klass, 0) + 1
        os.makedirs(repro_dir, exist_ok=True)
        digest_hex = hashlib.sha256(entry["text"].encode("utf-8")).hexdigest()[:12]
        repro_name = "repro-%s-%s.pair" % (digest_hex, subtype)
        repro_path = os.path.join(repro_dir, repro_name)
        if not os.path.exists(repro_path):
            with open(repro_path, "w", encoding="utf-8", newline="") as handle:
                handle.write(entry["text"])
        disagreements.append(
            {
                "chunk": chunk_index,
                "index": index,
                "family": entry["family"],
                "topic": entry["topic"],
                "note": entry["note"],
                "difference": diffs,
                "class": klass,
                "subtype": subtype,
                "explanation": explanation,
                "reference": TOPIC_REFERENCE.get(entry["topic"], ""),
                "oracle": {
                    "verdict": oracle_res["verdict"],
                    "code": oracle_res["code"],
                    "codes": oracle_res["codes"],
                    "digest": oracle_res["digest"],
                },
                "rust": {
                    "verdict": (rust_res or {}).get("verdict"),
                    "code": (rust_res or {}).get("code"),
                    "codes": (rust_res or {}).get("codes"),
                    "digest": (rust_res or {}).get("digest"),
                },
                "intent": {
                    "verdict": entry["intent_verdict"],
                    "code": entry["intent_code"],
                },
                "repro": os.path.relpath(repro_path, CAM_ROOT),
                "content_sha256_12": digest_hex,
            }
        )

    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        os.rmdir(work_dir)
    except OSError:
        pass

    payload = {
        "chunk": chunk_index,
        "complete": True,
        "range": [start, end],
        "seed_start": args.seed_start,
        "per_seed": args.per_seed,
        "stats": stats,
        "disagreements": disagreements,
        "intent_mismatches": intent_mismatches,
        "verifier_stderr_head": stderr_head,
        "wall_s": round(time.time() - args._chunk_started, 3),
    }
    with open(chunk_path(args.out, chunk_index, args.tag), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return payload


def main():
    parser = argparse.ArgumentParser(description="camel/cam-pair@0 differential fuzzer")
    parser.add_argument("--total", type=int, default=50000)
    parser.add_argument("--per-seed", type=int, default=500)
    parser.add_argument("--seed-start", type=int, default=1)
    parser.add_argument("--chunk-size", type=int, default=1000)
    parser.add_argument("--work", default=DEFAULT_WORK)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--verifier", default=DEFAULT_VERIFIER)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit-chunks", type=int, default=0)
    parser.add_argument(
        "--tag",
        default="fuzz",
        help="filename tag for the chunk/summary/replay artifacts (default: fuzz)",
    )
    parser.add_argument(
        "--replay-repros",
        default="",
        help="replay every .pair file in this directory against the oracle and "
        "the verifier, writing <tag>-replay-repros.json",
    )
    args = parser.parse_args()

    if not os.path.exists(args.verifier):
        print("verifier not found: %s" % args.verifier, file=sys.stderr)
        return 2

    gp = load_gen_pairs()
    boundary = boundary_builders()
    corrupts = corruption_ops()
    mixed = mixed_builders()

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    total_chunks = (args.total + args.chunk_size - 1) // args.chunk_size
    if args.limit_chunks:
        total_chunks = min(total_chunks, args.limit_chunks)

    started = time.time()
    done = 0
    skipped = 0
    for chunk_index in range(total_chunks):
        start = chunk_index * args.chunk_size
        end = min(start + args.chunk_size, args.total)
        path = chunk_path(args.out, chunk_index, args.tag)
        if args.resume and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if payload.get("complete"):
                    skipped += 1
                    done += payload["stats"]["pairs"]
                    continue
            except (OSError, ValueError):
                pass
        args._chunk_started = time.time()
        payload = run_chunk(gp, chunk_index, start, end, args, boundary, corrupts, mixed)
        done += payload["stats"]["pairs"]
        print(
            "chunk %d/%d pairs=%d disagreements=%d (%.1fs elapsed)"
            % (chunk_index + 1, total_chunks, payload["stats"]["pairs"],
               payload["stats"]["disagreements"], time.time() - started),
            file=sys.stderr,
            flush=True,
        )

    elapsed = time.time() - started

    if args.replay_repros:
        replay_repros(gp, args)

    replay_path = os.path.join(args.out, "%s-fixture-replay.json" % args.tag)
    if not (args.resume and os.path.exists(replay_path)):
        replay = replay_fixtures(gp, args)
        print(
            "fixture replay: %d fixtures, %d differences"
            % (replay["fixtures"], len(replay["differences"])),
            file=sys.stderr,
            flush=True,
        )

    summary = aggregate(args, elapsed, done, skipped)
    with open(os.path.join(args.out, "%s-summary.json" % args.tag), "w", encoding="utf-8",
              newline="\n") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps(summary["headline"], indent=2))
    return 0


def aggregate(args, elapsed, done, skipped):
    families = {}
    codes = {}
    classes = {}
    disagreements = []
    topics = {}
    pairs = 0
    oracle_vs_intent = 0
    chunks = 0
    chunk_files = sorted(
        name for name in os.listdir(args.out) if name.startswith("%s-chunk-" % args.tag)
    )
    chunk_wall = 0.0
    for name in chunk_files:
        with open(os.path.join(args.out, name), "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not payload.get("complete"):
            continue
        chunks += 1
        chunk_wall += float(payload.get("wall_s", 0.0))
        stats = payload["stats"]
        pairs += stats["pairs"]
        oracle_vs_intent += stats["oracle_vs_intent_mismatches"]
        for key, value in stats["families"].items():
            families[key] = families.get(key, 0) + value
        for key, value in stats["codes"].items():
            codes[key] = codes.get(key, 0) + value
        for key, value in stats["topics"].items():
            topics[key] = topics.get(key, 0) + value
        for item in payload["disagreements"]:
            klass = item["class"]
            classes[klass] = classes.get(klass, 0) + 1
            disagreements.append(item)
    replay = None
    replay_path = os.path.join(args.out, "%s-fixture-replay.json" % args.tag)
    if os.path.exists(replay_path):
        with open(replay_path, "r", encoding="utf-8") as handle:
            replay = json.load(handle)
    repros = []
    repro_dir = os.path.join(args.out, "repros")
    if os.path.isdir(repro_dir):
        repros = sorted(os.listdir(repro_dir))
    # The measurement time is the sum of the per-chunk times, so the
    # numbers survive a resumed run (where this process measures almost no
    # time at all).
    measured_s = chunk_wall if chunk_wall > 0 else elapsed
    throughput = (pairs / measured_s) if measured_s > 0 else 0.0
    return {
        "pairs": pairs,
        "chunks": chunks,
        "chunks_skipped_on_resume": skipped,
        "wall_s": round(measured_s, 3),
        "process_wall_s": round(elapsed, 3),
        "throughput_pairs_per_s": round(throughput, 2),
        "families": families,
        "topics": topics,
        "oracle_codes": codes,
        "disagreements": len(disagreements),
        "disagreement_classes": classes,
        "oracle_vs_intent_mismatches": oracle_vs_intent,
        "repro_files": len(repros),
        "fixture_replay": (
            {
                "fixtures": replay["fixtures"],
                "differences": len(replay["differences"]),
            }
            if replay
            else None
        ),
        "disagreement_records": disagreements,
        "headline": {
            "pairs": pairs,
            "disagreements": len(disagreements),
            "disagreement_classes": classes,
            "repro_files": len(repros),
            "fixture_replay": (
                {"fixtures": replay["fixtures"], "differences": len(replay["differences"])}
                if replay
                else None
            ),
            "wall_s": round(measured_s, 3),
            "throughput_pairs_per_s": round(throughput, 2),
        },
        "limits": [
            "agreement on N generated pairs is evidence, not proof of equivalence",
            "the corpus is generated, not adversarial to the Rust implementation's "
            "internal representation",
            "non-UTF-8 input is outside the verifier API domain (verify_text takes &str)",
        ],
    }


if __name__ == "__main__":
    sys.exit(main())
