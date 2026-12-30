#!/usr/bin/env python3
"""P2 normative 2.5D pair generator + independent Python oracle (task cam-04).

Implements the `camel/cam-pair@0` grammar of AGENT-PROMPTS.md section 4
INDEPENDENTLY of the Rust verifier: own strict parser, own exact predicates
(built on fractions.Fraction), own SHA-256 digest (hashlib).  It

  * generates a deterministic corpus of valid and invalid pairs by construction
    family (seed-pinned, documented seeds),
  * computes the expected verdict / expected primary violation code with the
    independent oracle and refuses to write a fixture whose oracle verdict
    disagrees with its by-construction label,
  * writes the corpus plus manifest.tsv (per-file expectation rows), and
  * cross-checks every fixture against the Rust `camel-verify` binary.

Stdlib only: argparse, hashlib, json, os, random, subprocess, sys, time,
fractions.Fraction, math.gcd.

Usage:
    python3 camel/tools/gen_pairs.py --seed 42 --out camel/fixtures/p2 \
        --valid 240 --invalid 240
    python3 camel/tools/gen_pairs.py --seed 20261229 --out camel/fixtures/heldout
"""
import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from fractions import Fraction
from math import gcd

SCHEMA_LINE = "camel/cam-pair@0"
RAT_LIMIT = 1 << 31

# Pinned check order of AGENT-PROMPTS.md section 4.2.  The primary violation
# code of a rejection is the first code in this list that occurs.
CODE_ORDER = [
    "Schema",
    "ArithmeticOverflow",
    "DigestMismatch",
    "EmptyGeometry",
    "NonSimpleOutline",
    "MoveOutOfBounds",
    "HoleOutside",
    "Discontinuity",
    "FeedInvalid",
    "DepthInvalid",
    "CutOutsideStock",
    "CutInForbidden",
    "TriggerIndex",
    "TriggerLead",
    "TriggerDuplicate",
]
CODE_RANK = {code: i for i, code in enumerate(CODE_ORDER)}


class SchemaViolation(Exception):
    """The file violates the section 4.1 grammar (violation code Schema)."""


class BoundViolation(Exception):
    """A rational exceeds RAT_LIMIT (violation code ArithmeticOverflow)."""


# --------------------------------------------------------------- scalars


def _ascii_digits(text):
    return text != "" and all("0" <= ch <= "9" for ch in text)


def parse_rat(token):
    """Parse a canonical rational `p/q` per section 4.1.

    Canonical means: denominator always present, q >= 1, gcd(|p|, q) == 1, no
    `+`, no leading zeros (except the single `0`), sign on the numerator only.
    Raises SchemaViolation for a non-canonical token and BoundViolation when the
    value exceeds RAT_LIMIT (fail-closed magnitude bound).
    """
    if token.count("/") != 1:
        raise SchemaViolation("rational %r: expected exactly one '/'" % token)
    num_s, den_s = token.split("/")
    negative = num_s.startswith("-")
    if negative:
        num_s = num_s[1:]
    if not _ascii_digits(num_s):
        raise SchemaViolation("rational %r: numerator is not decimal digits" % token)
    if not _ascii_digits(den_s):
        raise SchemaViolation("rational %r: denominator is not decimal digits" % token)
    if len(num_s) > 1 and num_s[0] == "0":
        raise SchemaViolation("rational %r: leading zero in numerator" % token)
    if len(den_s) > 1 and den_s[0] == "0":
        raise SchemaViolation("rational %r: leading zero in denominator" % token)
    if negative and num_s == "0":
        raise SchemaViolation("rational %r: negative zero" % token)
    if den_s == "0":
        raise SchemaViolation("rational %r: zero denominator" % token)
    if num_s == "0" and den_s != "1":
        raise SchemaViolation("rational %r: zero must be written 0/1" % token)
    numerator = int(num_s)
    if negative:
        numerator = -numerator
    denominator = int(den_s)
    if gcd(abs(numerator), denominator) != 1:
        raise SchemaViolation("rational %r: not in lowest terms" % token)
    if abs(numerator) > RAT_LIMIT or denominator > RAT_LIMIT:
        raise BoundViolation("rational %r exceeds RAT_LIMIT" % token)
    return Fraction(numerator, denominator)


def parse_uint(token):
    """Non-negative decimal integer (no '+', no leading zeros except '0')."""
    if not _ascii_digits(token):
        raise SchemaViolation("integer %r: not decimal digits" % token)
    if len(token) > 1 and token[0] == "0":
        raise SchemaViolation("integer %r: leading zero" % token)
    return int(token)


def parse_int(token):
    """Signed decimal integer (optional '-', no '-0', no leading zeros)."""
    body = token[1:] if token.startswith("-") else token
    if not _ascii_digits(body):
        raise SchemaViolation("integer %r: not decimal digits" % token)
    if len(body) > 1 and body[0] == "0":
        raise SchemaViolation("integer %r: leading zero" % token)
    if token.startswith("-") and body == "0":
        raise SchemaViolation("integer %r: negative zero" % token)
    return int(token)


def fmt_rat(value):
    """Canonical text of a Fraction: always `num/den`, den > 0, reduced."""
    return "%d/%d" % (value.numerator, value.denominator)


def _is_pair_id(token):
    return (
        token != ""
        and len(token) <= 64
        and all(ch.isascii() and (ch.isalnum() or ch in "._-") for ch in token)
    )


def _is_action(token):
    return (
        token != ""
        and token[0].isascii()
        and token[0].islower()
        and len(token) <= 32
        and all(ch.isascii() and (ch.islower() or ch.isdigit() or ch == "_") for ch in token)
    )


def _is_hex64(token):
    return len(token) == 64 and all(ch in "0123456789abcdef" for ch in token)


# ----------------------------------------------------------------- parsing


def _split_lines(text):
    if not text.isascii():
        raise SchemaViolation("file contains non-ASCII bytes")
    if "\r" in text:
        raise SchemaViolation("file contains CR (LF line endings required)")
    if not text.endswith("\n"):
        raise SchemaViolation("missing trailing LF")
    lines = text.split("\n")[:-1]
    if not lines:
        raise SchemaViolation("empty file")
    for index, line in enumerate(lines):
        if line == "":
            raise SchemaViolation("blank line at line %d" % (index + 1))
        if line.startswith(" ") or line.endswith(" "):
            raise SchemaViolation("leading/trailing space at line %d" % (index + 1))
        for ch in line:
            if not (0x20 <= ord(ch) <= 0x7E):
                raise SchemaViolation("non-printable byte at line %d" % (index + 1))
    return lines


def parse_pair(text):
    """Strictly parse canonical `camel/cam-pair@0` text.

    Returns a dict with the parsed sections.  Raises SchemaViolation /
    BoundViolation for any grammar violation; the caller maps them to the
    Schema / ArithmeticOverflow violation codes.
    """
    lines = _split_lines(text)
    position = [0]

    def take():
        if position[0] >= len(lines):
            return None
        line = lines[position[0]]
        position[0] += 1
        return line

    def expect_keyword(keyword):
        line = take()
        if line != keyword:
            raise SchemaViolation(
                "expected section %r, found %r" % (keyword, line)
            )
        return line

    def read_ring():
        ring = []
        while True:
            line = take()
            if line is None:
                raise SchemaViolation("unterminated polygon section (missing 'end')")
            if line == "end":
                return ring
            tokens = line.split(" ")
            if len(tokens) != 2:
                raise SchemaViolation("point line %r must have exactly 2 fields" % line)
            ring.append((parse_rat(tokens[0]), parse_rat(tokens[1])))

    if take() != SCHEMA_LINE:
        raise SchemaViolation("wrong or missing version line")

    line = take()
    if line is None:
        raise SchemaViolation("file truncated after version line")
    tokens = line.split(" ")
    if len(tokens) != 2 or tokens[0] != "id" or not _is_pair_id(tokens[1]):
        raise SchemaViolation("malformed 'id' line %r" % line)
    pair_id = tokens[1]

    line = take()
    if line is None:
        raise SchemaViolation("file truncated after id line")
    tokens = line.split(" ")
    if len(tokens) != 2 or tokens[0] != "depth":
        raise SchemaViolation("malformed 'depth' line %r" % line)
    depth = parse_rat(tokens[1])

    line = take()
    if line is None:
        raise SchemaViolation("file truncated after depth line")
    tokens = line.split(" ")
    if len(tokens) != 7 or tokens[0] != "limits":
        raise SchemaViolation("malformed 'limits' line %r" % line)
    min_x = parse_rat(tokens[1])
    max_x = parse_rat(tokens[2])
    min_y = parse_rat(tokens[3])
    max_y = parse_rat(tokens[4])
    max_feed = parse_rat(tokens[5])
    max_lead = parse_uint(tokens[6])
    if max_lead > 0x7FFFFFFF:
        raise SchemaViolation("max_lead_ticks out of i32 range")
    if min_x > max_x:
        raise SchemaViolation("limits: min_x > max_x")
    if min_y > max_y:
        raise SchemaViolation("limits: min_y > max_y")
    if max_feed <= 0:
        raise SchemaViolation("limits: max_feed must be > 0")
    limits = (min_x, max_x, min_y, max_y, max_feed, max_lead)

    expect_keyword("stock")
    stock = read_ring()
    expect_keyword("outline")
    outline = read_ring()

    holes = []
    while position[0] < len(lines) and lines[position[0]] == "hole":
        position[0] += 1
        holes.append(read_ring())
    forbidden = []
    while position[0] < len(lines) and lines[position[0]] == "forbidden":
        position[0] += 1
        forbidden.append(read_ring())

    line = take()
    if line is None:
        raise SchemaViolation("file truncated before 'moves' section")
    tokens = line.split(" ")
    if len(tokens) != 2 or tokens[0] != "moves":
        raise SchemaViolation("malformed 'moves' line %r" % line)
    move_count = parse_uint(tokens[1])
    moves = []
    for _ in range(move_count):
        line = take()
        if line is None:
            raise SchemaViolation("move lines truncated")
        tokens = line.split(" ")
        if len(tokens) != 8 or tokens[0] != "move":
            raise SchemaViolation("malformed move line %r" % line)
        kind = tokens[1]
        if kind not in ("rapid", "cut"):
            raise SchemaViolation("unknown move kind %r" % kind)
        feed = None if tokens[7] == "-" else parse_rat(tokens[7])
        moves.append(
            {
                "kind": kind,
                "from": (parse_rat(tokens[2]), parse_rat(tokens[3])),
                "to": (parse_rat(tokens[4]), parse_rat(tokens[5])),
                "layer": parse_rat(tokens[6]),
                "feed": feed,
            }
        )

    line = take()
    if line is None:
        raise SchemaViolation("file truncated before 'triggers' section")
    tokens = line.split(" ")
    if len(tokens) != 2 or tokens[0] != "triggers":
        raise SchemaViolation("malformed 'triggers' line %r" % line)
    trigger_count = parse_uint(tokens[1])
    triggers = []
    for _ in range(trigger_count):
        line = take()
        if line is None:
            raise SchemaViolation("trigger lines truncated")
        tokens = line.split(" ")
        if len(tokens) != 4 or tokens[0] != "trigger":
            raise SchemaViolation("malformed trigger line %r" % line)
        at_move = parse_uint(tokens[1])
        if at_move > 0xFFFFFFFF:
            raise SchemaViolation("trigger at_move out of u32 range")
        if not _is_action(tokens[2]):
            raise SchemaViolation("trigger action %r malformed" % tokens[2])
        lead = parse_int(tokens[3])
        if lead < -0x80000000 or lead > 0x7FFFFFFF:
            raise SchemaViolation("trigger lead_ticks out of i32 range")
        triggers.append({"at_move": at_move, "action": tokens[2], "lead_ticks": lead})
    for row, nxt in zip(triggers, triggers[1:]):
        if (row["at_move"], row["action"], row["lead_ticks"]) > (
            nxt["at_move"],
            nxt["action"],
            nxt["lead_ticks"],
        ):
            raise SchemaViolation("trigger rows not sorted")

    line = take()
    if line is None:
        raise SchemaViolation("missing digest line")
    tokens = line.split(" ")
    if len(tokens) != 2 or tokens[0] != "digest" or not _is_hex64(tokens[1]):
        raise SchemaViolation("malformed 'digest' line %r" % line)
    recorded_digest = tokens[1]
    if position[0] < len(lines):
        raise SchemaViolation("trailing content after digest line")

    return {
        "pair_id": pair_id,
        "depth": depth,
        "limits": limits,
        "stock": stock,
        "outline": outline,
        "holes": holes,
        "forbidden": forbidden,
        "moves": moves,
        "triggers": triggers,
        "recorded_digest": recorded_digest,
    }


# ------------------------------------------------------------- serialization


def canonical_lines(pair):
    """Canonical lines 1-10 of the grammar (everything before the digest line)."""
    limits = pair["limits"]
    out = [
        SCHEMA_LINE,
        "id " + pair["pair_id"],
        "depth " + fmt_rat(pair["depth"]),
        "limits "
        + " ".join(fmt_rat(v) for v in limits[:5])
        + " %d" % limits[5],
    ]
    for key in ("stock", "outline"):
        out.append(key)
        for (x, y) in pair[key]:
            out.append("%s %s" % (fmt_rat(x), fmt_rat(y)))
        out.append("end")
    for section, key in (("hole", "holes"), ("forbidden", "forbidden")):
        for ring in pair[key]:
            out.append(section)
            for (x, y) in ring:
                out.append("%s %s" % (fmt_rat(x), fmt_rat(y)))
            out.append("end")
    out.append("moves %d" % len(pair["moves"]))
    for move in pair["moves"]:
        feed = "-" if move["feed"] is None else fmt_rat(move["feed"])
        out.append(
            "move %s %s %s %s %s %s %s"
            % (
                move["kind"],
                fmt_rat(move["from"][0]),
                fmt_rat(move["from"][1]),
                fmt_rat(move["to"][0]),
                fmt_rat(move["to"][1]),
                fmt_rat(move["layer"]),
                feed,
            )
        )
    out.append("triggers %d" % len(pair["triggers"]))
    for trigger in pair["triggers"]:
        out.append(
            "trigger %d %s %d"
            % (trigger["at_move"], trigger["action"], trigger["lead_ticks"])
        )
    return out


def prefix_text(lines):
    return "".join(line + "\n" for line in lines)


def pair_digest(lines):
    """Lowercase hex SHA-256 of the bytes of lines 1-10 (each LF-terminated)."""
    return hashlib.sha256(prefix_text(lines).encode("ascii")).hexdigest()


def serialize(pair):
    """Canonical file text of a pair: lines 1-10 plus the correct digest line."""
    lines = canonical_lines(pair)
    return prefix_text(lines) + "digest " + pair_digest(lines) + "\n"


def reseal(lines):
    """Re-seal a list of lines (1-10) with the correct digest line."""
    return prefix_text(lines) + "digest " + pair_digest(lines) + "\n"



# ------------------------------------------------------- exact predicates
#
# Independent implementations of the predicates of AGENT-PROMPTS.md section 4.2,
# written from SPEC.md (not transliterated from the Rust sources).  All
# arithmetic is exact rational arithmetic (fractions.Fraction); no floats.


INSIDE = "Inside"
OUTSIDE = "Outside"
BOUNDARY = "Boundary"


def orient(a, b, c):
    """Sign of the cross product (b - a) x (c - a): 1, -1 or 0."""
    value = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def between(value, low, high):
    """True iff `value` lies between `low` and `high` (either order)."""
    if low <= high:
        return low <= value <= high
    return high <= value <= low


def point_on_segment(point, a, b):
    """True iff `point` lies on the closed segment [a, b]."""
    if a == b:
        return point == a
    if orient(a, b, point) != 0:
        return False
    return between(point[0], a[0], b[0]) and between(point[1], a[1], b[1])


def segments_intersect(a, b, c, d):
    """True iff the closed segments [a, b] and [c, d] meet (touching counts)."""
    if a == b and c == d:
        return a == c
    if a == b:
        return point_on_segment(a, c, d)
    if c == d:
        return point_on_segment(c, a, b)
    o1 = orient(a, b, c)
    o2 = orient(a, b, d)
    o3 = orient(c, d, a)
    o4 = orient(c, d, b)
    if o1 == 0 and point_on_segment(c, a, b):
        return True
    if o2 == 0 and point_on_segment(d, a, b):
        return True
    if o3 == 0 and point_on_segment(a, c, d):
        return True
    if o4 == 0 and point_on_segment(b, c, d):
        return True
    straddle_ab = (o1 > 0 and o2 < 0) or (o1 < 0 and o2 > 0)
    straddle_cd = (o3 > 0 and o4 < 0) or (o3 < 0 and o4 > 0)
    return straddle_ab and straddle_cd


def point_in_polygon(point, polygon):
    """Exact containment of `point` in `polygon`: Inside / Outside / Boundary."""
    count = len(polygon)
    if count == 0:
        return OUTSIDE
    if count == 1:
        return BOUNDARY if point == polygon[0] else OUTSIDE
    if count == 2:
        on = point_on_segment(point, polygon[0], polygon[1]) or point_on_segment(
            point, polygon[1], polygon[0]
        )
        return BOUNDARY if on else OUTSIDE
    winding = 0
    for i in range(count):
        a = polygon[i]
        b = polygon[(i + 1) % count]
        turn = orient(a, b, point)
        if turn == 0 and point_on_segment(point, a, b):
            return BOUNDARY
        if a[1] <= point[1]:
            if b[1] > point[1] and turn > 0:
                winding += 1
        elif b[1] <= point[1] and turn < 0:
            winding -= 1
    return INSIDE if winding != 0 else OUTSIDE


def polygon_is_simple(polygon):
    """True iff the ring is simple (no repeated vertex, no edge self-contact).

    A straight continuation (three collinear vertices) is simple; a collinear
    overlap or fold-back is not (section 4.2 literal reading, SPEC.md section 3.5).
    """
    count = len(polygon)
    if count < 3:
        return False
    for i in range(count):
        for j in range(i + 1, count):
            if polygon[i] == polygon[j]:
                return False
    for i in range(count):
        a = polygon[i]
        b = polygon[(i + 1) % count]
        for j in range(i + 1, count):
            c = polygon[j]
            d = polygon[(j + 1) % count]
            adjacent = j == i + 1 or (i == 0 and j == count - 1)
            if adjacent:
                if j == i + 1:
                    prev, shared, nxt = a, b, d
                else:
                    prev, shared, nxt = c, a, b
                if orient(prev, shared, nxt) == 0 and (
                    point_on_segment(prev, shared, nxt)
                    or point_on_segment(nxt, prev, shared)
                ):
                    return False
            elif segments_intersect(a, b, c, d):
                return False
    return True


def polygon_area_sign(polygon):
    """Sign of the shoelace area: 1, -1 or 0 (degenerate)."""
    count = len(polygon)
    if count < 3:
        return 0
    total = Fraction(0)
    for i in range(count):
        a = polygon[i]
        b = polygon[(i + 1) % count]
        total += a[0] * b[1] - a[1] * b[0]
    if total > 0:
        return 1
    if total < 0:
        return -1
    return 0


def segment_in_closed_polygon(p, q, polygon):
    """True iff the closed segment [p, q] lies inside the closed polygon.

    Endpoints must not be outside; a segment that crosses the boundary to the
    outside is rejected, lying on the boundary is allowed.
    """
    if point_in_polygon(p, polygon) == OUTSIDE:
        return False
    if point_in_polygon(q, polygon) == OUTSIDE:
        return False
    count = len(polygon)
    for i in range(count):
        c = polygon[i]
        d = polygon[(i + 1) % count]
        o1 = orient(c, d, p)
        o2 = orient(c, d, q)
        o3 = orient(p, q, c)
        o4 = orient(p, q, d)
        edge_straddle = (o1 > 0 and o2 < 0) or (o1 < 0 and o2 > 0)
        seg_straddle = (o3 > 0 and o4 < 0) or (o3 < 0 and o4 > 0)
        if edge_straddle and seg_straddle:
            return False
    return True


def segment_hits_closed_region(p, q, region):
    """True iff the closed segment [p, q] meets the closed region (touch counts)."""
    if point_in_polygon(p, region) == INSIDE:
        return True
    if point_in_polygon(q, region) == INSIDE:
        return True
    count = len(region)
    for i in range(count):
        if segments_intersect(p, q, region[i], region[(i + 1) % count]):
            return True
    return False


# ------------------------------------------------------------- the oracle


def oracle(text):
    """Independent oracle: verdict + primary violation code for a pair file.

    Returns a dict with `verdict` ("accept"/"reject"), `code` (the primary
    violation code of the pinned order, or "-" when accepted), `codes` (all
    codes found) and `digest` (the recomputed pair digest when accepted).
    """
    try:
        pair = parse_pair(text)
    except SchemaViolation:
        return {"verdict": "reject", "code": "Schema", "codes": ["Schema"], "digest": None}
    except BoundViolation:
        return {
            "verdict": "reject",
            "code": "ArithmeticOverflow",
            "codes": ["ArithmeticOverflow"],
            "digest": None,
        }

    lines = canonical_lines(pair)
    # Canonical re-encoding must be byte-identical to the input prefix.
    input_prefix = text[: text.rindex("\n", 0, len(text) - 1) + 1]
    if prefix_text(lines) != input_prefix:
        return {"verdict": "reject", "code": "Schema", "codes": ["Schema"], "digest": None}

    computed = pair_digest(lines)
    if computed != pair["recorded_digest"]:
        return {
            "verdict": "reject",
            "code": "DigestMismatch",
            "codes": ["DigestMismatch"],
            "digest": None,
        }

    codes = semantic_codes(pair)
    if codes:
        primary = min(codes, key=lambda c: CODE_RANK[c])
        # Duplicates are kept: the Rust verifier reports one violation per
        # offending element, and the cross-check compares the full multiset.
        ordered = sorted(codes, key=lambda c: CODE_RANK[c])
        return {
            "verdict": "reject",
            "code": primary,
            "codes": ordered,
            "digest": None,
        }
    return {"verdict": "accept", "code": "-", "codes": [], "digest": computed}


def semantic_codes(pair):
    """All semantic violation codes of section 4.2, in no particular order."""
    codes = []
    limits = pair["limits"]
    min_x, max_x, min_y, max_y, max_feed, max_lead = limits
    stock = pair["stock"]
    outline = pair["outline"]
    holes = pair["holes"]
    forbidden = pair["forbidden"]
    moves = pair["moves"]
    triggers = pair["triggers"]
    depth = pair["depth"]

    # 4. EmptyGeometry (SPEC.md section 3.4: zero-area stock/outline too).
    if len(stock) < 3:
        codes.append("EmptyGeometry")
    elif polygon_area_sign(stock) == 0:
        codes.append("EmptyGeometry")
    if len(outline) < 3:
        codes.append("EmptyGeometry")
    elif polygon_area_sign(outline) == 0:
        codes.append("EmptyGeometry")
    for hole in holes:
        if len(hole) < 3:
            codes.append("EmptyGeometry")
        elif polygon_area_sign(hole) == 0:
            codes.append("EmptyGeometry")
    for region in forbidden:
        if len(region) < 3:
            codes.append("EmptyGeometry")
        elif polygon_area_sign(region) == 0:
            codes.append("EmptyGeometry")
    if not moves:
        codes.append("EmptyGeometry")

    # 5. NonSimpleOutline.
    if len(outline) >= 3 and not polygon_is_simple(outline):
        codes.append("NonSimpleOutline")
    for hole in holes:
        if len(hole) >= 3 and not polygon_is_simple(hole):
            codes.append("NonSimpleOutline")
    for region in forbidden:
        if len(region) >= 3 and not polygon_is_simple(region):
            codes.append("NonSimpleOutline")

    # 6. MoveOutOfBounds.
    for move in moves:
        for point in (move["from"], move["to"]):
            if (
                point[0] < min_x
                or point[0] > max_x
                or point[1] < min_y
                or point[1] > max_y
            ):
                codes.append("MoveOutOfBounds")
                break

    # 7. HoleOutside.
    if len(outline) >= 3:
        for hole in holes:
            if len(hole) < 3:
                continue
            outside = False
            for vertex in hole:
                if point_in_polygon(vertex, outline) != INSIDE:
                    codes.append("HoleOutside")
                    outside = True
                    break
            if outside:
                continue
            for i in range(len(hole)):
                a = hole[i]
                b = hole[(i + 1) % len(hole)]
                for j in range(len(outline)):
                    c = outline[j]
                    d = outline[(j + 1) % len(outline)]
                    if segments_intersect(a, b, c, d):
                        codes.append("HoleOutside")
                        break
                else:
                    continue
                break
        for k in range(len(holes)):
            for j in range(k + 1, len(holes)):
                first = holes[k]
                second = holes[j]
                if len(first) < 3 or len(second) < 3:
                    continue
                touching = False
                for i in range(len(first)):
                    a = first[i]
                    b = first[(i + 1) % len(first)]
                    for l in range(len(second)):
                        c = second[l]
                        d = second[(l + 1) % len(second)]
                        if segments_intersect(a, b, c, d):
                            touching = True
                            break
                    if touching:
                        break
                if touching:
                    codes.append("HoleOutside")

    # 8. Discontinuity.
    for i in range(1, len(moves)):
        if moves[i]["from"] != moves[i - 1]["to"]:
            codes.append("Discontinuity")

    # 9. FeedInvalid.
    for move in moves:
        if move["kind"] == "rapid":
            if move["feed"] is not None:
                codes.append("FeedInvalid")
        else:
            feed = move["feed"]
            if feed is None:
                codes.append("FeedInvalid")
            elif feed <= 0:
                codes.append("FeedInvalid")
            elif feed > max_feed:
                codes.append("FeedInvalid")

    # 10. DepthInvalid.
    if depth <= 0:
        codes.append("DepthInvalid")
    for move in moves:
        if move["layer"] < 0 or move["layer"] > depth:
            codes.append("DepthInvalid")

    # 11. CutOutsideStock.
    if len(stock) >= 3:
        for move in moves:
            if move["kind"] != "cut":
                continue
            if not segment_in_closed_polygon(move["from"], move["to"], stock):
                codes.append("CutOutsideStock")

    # 12. CutInForbidden.
    for move in moves:
        if move["kind"] != "cut":
            continue
        for region in forbidden:
            if len(region) >= 3 and segment_hits_closed_region(
                move["from"], move["to"], region
            ):
                codes.append("CutInForbidden")
        for hole in holes:
            if len(hole) >= 3 and segment_hits_closed_region(
                move["from"], move["to"], hole
            ):
                codes.append("CutInForbidden")

    # 13-15. Triggers.
    move_count = len(moves)
    seen = set()
    for trigger in triggers:
        if trigger["at_move"] >= move_count:
            codes.append("TriggerIndex")
        if trigger["lead_ticks"] > 0 or trigger["lead_ticks"] < -max_lead:
            codes.append("TriggerLead")
        key = (trigger["at_move"], trigger["action"])
        if key in seen:
            codes.append("TriggerDuplicate")
        seen.add(key)

    return codes



# ================================================================ generation
#
# Geometry is laid out on an integer grid and then scaled by 1/s with
# s in {1, 2, 4, 5, 10}, so every coordinate is a canonical rational whose
# denominator is one of the allowed values.  All dimensions below are grid
# units.


GRID_SCALES = (1, 2, 4, 5, 10)
MARGIN = 8


def grid_point(x, y, scale):
    return (Fraction(x, scale), Fraction(y, scale))


def rect_points(x0, y0, x1, y1, scale):
    return [
        grid_point(x0, y0, scale),
        grid_point(x1, y0, scale),
        grid_point(x1, y1, scale),
        grid_point(x0, y1, scale),
    ]


def stock_ring(kind, sw, sh, scale):
    """Stock polygon: a rectangle or a convex corner-clipped rectangle."""
    if kind == "rect":
        return rect_points(0, 0, sw, sh, scale)
    clip = MARGIN
    return [
        grid_point(0, 0, scale),
        grid_point(sw, 0, scale),
        grid_point(sw, sh - clip, scale),
        grid_point(sw - clip, sh, scale),
        grid_point(0, sh, scale),
    ]


def outline_ring(kind, sw, sh, scale):
    """Part outline strictly inside the stock: rectangle, L-shape or notched.

    Returns (ring, band_top) where band_top is the highest grid y that is
    guaranteed to be strictly inside the outline for every variant.
    """
    m = MARGIN
    if kind == "rect":
        return rect_points(m, m, sw - m, sh - m, scale), sh - m
    if kind == "lshape":
        cut = (sh - 2 * m) // 3
        band_top = sh - m - cut - 4
        return (
            [
                grid_point(m, m, scale),
                grid_point(sw - m, m, scale),
                grid_point(sw - m, band_top + 4, scale),
                grid_point(sw - m - cut, band_top + 4, scale),
                grid_point(sw - m - cut, sh - m, scale),
                grid_point(m, sh - m, scale),
            ],
            band_top,
        )
    depth = (sh - 2 * m) // 3
    band_top = sh - m - depth - 4
    nx1 = m + (sw - 2 * m) // 4
    nx2 = m + 2 * (sw - 2 * m) // 4
    return (
        [
            grid_point(m, m, scale),
            grid_point(sw - m, m, scale),
            grid_point(sw - m, sh - m, scale),
            grid_point(nx2, sh - m, scale),
            grid_point(nx2, band_top + 4, scale),
            grid_point(nx1, band_top + 4, scale),
            grid_point(nx1, sh - m, scale),
            grid_point(m, sh - m, scale),
        ],
        band_top,
    )


def hole_and_forbidden(sw, band_top, n_holes, n_forbidden, scale):
    """Small disjoint squares in bands that are strictly inside the outline."""
    m = MARGIN
    holes = []
    for i in range(n_holes):
        x = m + 4 + 16 * i
        holes.append(rect_points(x, m + 4, x + 6, m + 10, scale))
    forbidden = []
    for i in range(n_forbidden):
        x = m + 4 + 16 * i
        forbidden.append(rect_points(x, m + 14, x + 6, m + 20, scale))
    return holes, forbidden


def contour_ring(x0, y0, cw, ch, scale):
    """Closed interior contour: a rectangle walked as four cuts."""
    return [
        grid_point(x0, y0, scale),
        grid_point(x0 + cw, y0, scale),
        grid_point(x0 + cw, y0 + ch, scale),
        grid_point(x0, y0 + ch, scale),
    ]


def build_valid_pair(rng, index, params):
    """Build a valid pair by construction.

    Returns (pair_dict, family_label).  Every emitted pair is checked by the
    independent oracle before it is written; the caller aborts on a mismatch.
    """
    scale = params["scale"]
    sw = params["sw"]
    sh = params["sh"]
    stock = stock_ring(params["stock_kind"], sw, sh, scale)
    outline, band_top = outline_ring(params["outline_kind"], sw, sh, scale)
    holes, forbidden = hole_and_forbidden(
        sw, band_top, params["n_holes"], params["n_forbidden"], scale
    )

    depth = Fraction(params["depth"])
    max_feed = Fraction(params["max_feed"])
    max_lead = params["max_lead"]

    moves = []
    if params["outline_tour"]:
        count = len(outline)
        for i in range(count):
            moves.append(
                {
                    "kind": "cut",
                    "from": outline[i],
                    "to": outline[(i + 1) % count],
                    "layer": params["layers"][i % len(params["layers"])],
                    "feed": params["feeds"][i % len(params["feeds"])],
                }
            )

    cx0, cy0, cw, ch = params["contour"]
    contour = contour_ring(cx0, cy0, cw, ch, scale)
    if params["contour_tour"]:
        if moves:
            moves.append(
                {
                    "kind": "rapid",
                    "from": outline[0],
                    "to": contour[0],
                    "layer": Fraction(0),
                    "feed": None,
                }
            )
        for lap in range(params["contour_laps"]):
            count = len(contour)
            for i in range(count):
                moves.append(
                    {
                        "kind": "cut",
                        "from": contour[i],
                        "to": contour[(i + 1) % count],
                        "layer": params["layers"][(lap + i) % len(params["layers"])],
                        "feed": params["feeds"][(lap + i) % len(params["feeds"])],
                    }
                )
    if params["close_contour"] and moves:
        last = moves[-1]
        moves.append(
            {
                "kind": "rapid",
                "from": last["to"],
                "to": outline[0],
                "layer": Fraction(0),
                "feed": None,
            }
        )

    move_count = len(moves)
    triggers = []
    used = set()
    for i in range(params["n_triggers"]):
        while True:
            at = rng.randrange(move_count)
            if at not in used:
                used.add(at)
                break
        triggers.append(
            {
                "at_move": at,
                "action": "act_%02d" % i,
                "lead_ticks": -rng.randrange(max_lead + 1) if max_lead else 0,
            }
        )
    triggers.sort(key=lambda t: (t["at_move"], t["action"], t["lead_ticks"]))

    pair = {
        "pair_id": "v%04d" % index,
        "depth": depth,
        "limits": (
            Fraction(0),
            Fraction(sw, scale),
            Fraction(0),
            Fraction(sh, scale),
            max_feed,
            max_lead,
        ),
        "stock": stock,
        "outline": outline,
        "holes": holes,
        "forbidden": forbidden,
        "moves": moves,
        "triggers": triggers,
    }
    return pair, params["family"]


def valid_params(rng, index):
    """Parameter draw for one valid family instance.

    The richness targets of P2 (>=80% with a hole, >=50% with a forbidden
    region, >=50% with a trigger, >=10 pairs with exactly 100 moves) are met
    by construction: the family of a pair is a deterministic function of its
    index, and only the geometry (scale, size, feeds, leads) is random.
    """
    scale = rng.choice(GRID_SCALES)
    sw = rng.randrange(100, 151)
    sh = rng.randrange(100, 151)
    stock_kind = "rect" if index % 4 else "clipped"
    outline_kind = ("rect", "lshape", "notch")[index % 3]
    depth = rng.choice((5, 8, 10, 12, 20))
    max_feed = rng.choice((1200, 2500, 4000, 5000))
    max_lead = rng.choice((16, 32, 64, 100))
    # Richness margins: 90% with a hole, 75% with a forbidden region,
    # 75% with a trigger (P2 targets are 80% / 50% / 50%).
    n_holes = 0 if index % 10 == 0 else 1 + (index % 4)
    n_forbidden = 0 if index % 4 == 3 else 1 + (index % 3)
    n_triggers = 0 if index % 4 == 3 else 1 + (index % 6)
    hundred = index % 12 == 5
    layers = [Fraction(0), Fraction(depth, 2), Fraction(depth)]
    feeds = [Fraction(rng.randrange(1, max_feed + 1))]
    if hundred:
        # Exactly 100 moves: 25 laps of a four-cut interior contour.
        contour = (MARGIN + 4, MARGIN + 24, 24, 8)
        params = {
            "scale": scale,
            "sw": sw,
            "sh": sh,
            "stock_kind": stock_kind,
            "outline_kind": outline_kind,
            "depth": depth,
            "max_feed": max_feed,
            "max_lead": max_lead,
            "n_holes": n_holes,
            "n_forbidden": n_forbidden,
            "n_triggers": n_triggers,
            "layers": layers,
            "feeds": feeds,
            "outline_tour": False,
            "contour_tour": True,
            "contour": contour,
            "contour_laps": 25,
            "close_contour": False,
            "family": "valid_100moves",
        }
        return params
    params = {
        "scale": scale,
        "sw": sw,
        "sh": sh,
        "stock_kind": stock_kind,
        "outline_kind": outline_kind,
        "depth": depth,
        "max_feed": max_feed,
        "max_lead": max_lead,
        "n_holes": n_holes,
        "n_forbidden": n_forbidden,
        "n_triggers": n_triggers,
        "layers": layers,
        "feeds": feeds,
        "outline_tour": True,
        "contour_tour": True,
        "contour": (MARGIN + 4, MARGIN + 24, rng.choice((20, 28)), rng.choice((8, 12))),
        "contour_laps": 1,
        "close_contour": True,
        "family": "valid_%s_%s" % (stock_kind, outline_kind),
    }
    return params



# ============================================================ invalid corpus
#
# Each invalid family mutates a valid base so that exactly one rule of
# section 4.2 is violated; the by-construction expectation is the target
# violation code, and the independent oracle must agree before writing.


def base_pair(**kwargs):
    """A small, fully valid base pair used as the mutation base.

    Layout: stock 0..100, outline 10..90, one hole at 30..40, one forbidden
    region at 60..70, a four-cut interior contour at 45..55, ten moves.
    """
    params = {
        "sw": 100,
        "sh": 100,
        "margin": 10,
        "holes": [(30, 30, 40, 40)],
        "forbidden": [(60, 60, 70, 70)],
        "limits": (0, 0, 100, 100),
        "depth": 10,
        "max_feed": 5000,
        "max_lead": 64,
        "outline_tour": True,
        "contour": (45, 45, 55, 55),
        "triggers": [(1, "act_00", -5), (3, "act_01", -10)],
        "outline": None,
        "stock": None,
    }
    params.update(kwargs)
    sw, sh, margin = params["sw"], params["sh"], params["margin"]
    stock = params["stock"] or rect_points(0, 0, sw, sh, 1)
    outline = params["outline"] or rect_points(
        margin, margin, sw - margin, sh - margin, 1
    )
    holes = [rect_points(a, b, c, d, 1) for (a, b, c, d) in params["holes"]]
    forbidden = [
        rect_points(a, b, c, d, 1) for (a, b, c, d) in params["forbidden"]
    ]

    moves = []
    if params["outline_tour"]:
        count = len(outline)
        for i in range(count):
            moves.append(
                {
                    "kind": "cut",
                    "from": outline[i],
                    "to": outline[(i + 1) % count],
                    "layer": Fraction(params["depth"]),
                    "feed": Fraction(1200),
                }
            )
    cx0, cy0, cx1, cy1 = params["contour"]
    contour = rect_points(cx0, cy0, cx1, cy1, 1)
    if moves:
        moves.append(
            {
                "kind": "rapid",
                "from": outline[0],
                "to": contour[0],
                "layer": Fraction(0),
                "feed": None,
            }
        )
    for i in range(4):
        moves.append(
            {
                "kind": "cut",
                "from": contour[i],
                "to": contour[(i + 1) % 4],
                "layer": Fraction(params["depth"]),
                "feed": Fraction(1200),
            }
        )
    moves.append(
        {
            "kind": "rapid",
            "from": contour[0],
            "to": outline[0],
            "layer": Fraction(0),
            "feed": None,
        }
    )

    triggers = [
        {"at_move": at, "action": action, "lead_ticks": lead}
        for (at, action, lead) in params["triggers"]
    ]
    triggers.sort(key=lambda t: (t["at_move"], t["action"], t["lead_ticks"]))

    lx0, ly0, lx1, ly1 = params["limits"]
    return {
        "pair_id": "x0000",
        "depth": Fraction(params["depth"]),
        # A list (not a tuple): the overflow family mutates single entries.
        "limits": [
            Fraction(lx0),
            Fraction(lx1),
            Fraction(ly0),
            Fraction(ly1),
            Fraction(params["max_feed"]),
            params["max_lead"],
        ],
        "stock": stock,
        "outline": outline,
        "holes": holes,
        "forbidden": forbidden,
        "moves": moves,
        "triggers": triggers,
    }


def body_lines(pair):
    """Canonical lines 1-10 of a pair (everything before the digest line)."""
    return canonical_lines(pair)


def body_text(lines):
    """Canonical text of a pair body plus a correct digest line."""
    return prefix_text(lines) + "digest " + pair_digest(lines) + "\n"


def find_line(lines, prefix):
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            return i
    raise KeyError(prefix)


def move_line_indices(lines):
    start = find_line(lines, "moves ") + 1
    out = []
    while start + len(out) < len(lines) and lines[start + len(out)].startswith("move "):
        out.append(start + len(out))
    return out


def trigger_line_indices(lines):
    start = find_line(lines, "triggers ") + 1
    out = []
    while start + len(out) < len(lines) and lines[start + len(out)].startswith("trigger "):
        out.append(start + len(out))
    return out


def set_move_endpoint(pair, index, end, point):
    """Set the `from`/`to` endpoint of a move and repair continuity."""
    move = pair["moves"][index]
    move[end] = (Fraction(point[0]), Fraction(point[1]))
    if end == "to" and index + 1 < len(pair["moves"]):
        pair["moves"][index + 1]["from"] = move["to"]
    if end == "from" and index > 0:
        pair["moves"][index - 1]["to"] = move["from"]


def schema_family(rng):
    """Schema: syntax, canonical form, counts, ordering, limits sanity."""
    out = []
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "s%04d" % index
        lines = body_lines(pair)
        kind = index % 16
        if kind == 0:  # wrong version line
            lines[0] = "camel/cam-pair@1"
        elif kind == 1:  # non-canonical rational (not in lowest terms)
            lines[2] = "depth 4/2"
        elif kind == 2:  # signed rational with an explicit plus
            lines[find_line(lines, "outline") + 1] = "+8/1 8/1"
        elif kind == 3:  # missing 'end' of the outline section
            start = find_line(lines, "outline") + 1
            while lines[start] != "end":
                start += 1
            del lines[start]
        elif kind == 4:  # move count does not match the number of move lines
            i = find_line(lines, "moves ")
            lines[i] = "moves %d" % (int(lines[i].split(" ")[1]) + 1)
        elif kind == 5:  # trigger rows out of order
            idx = trigger_line_indices(lines)
            lines[idx[0]], lines[idx[1]] = lines[idx[1]], lines[idx[0]]
        elif kind == 6:  # blank line
            lines.insert(5, "")
        elif kind == 7:  # leading space
            lines[1] = " " + lines[1]
        elif kind == 8:  # limits: min_x > max_x
            i = find_line(lines, "limits ")
            toks = lines[i].split(" ")
            toks[1], toks[2] = toks[2], toks[1]
            lines[i] = " ".join(toks)
        elif kind == 9:  # trailing space
            lines[4] = lines[4] + " "
        elif kind == 10:  # rational without a denominator
            lines[2] = "depth 10"
        elif kind == 11:  # malformed pair id
            lines[1] = "id p/0001"
        elif kind == 12:  # malformed trigger action
            idx = trigger_line_indices(lines)
            toks = lines[idx[0]].split(" ")
            toks[2] = toks[2].upper()
            lines[idx[0]] = " ".join(toks)
        elif kind == 13:  # move line with too few fields
            i = move_line_indices(lines)[0]
            lines[i] = "move cut 10/1 10/1 20/1 20/1 10/1"
        elif kind == 14:  # point line with three fields
            lines[find_line(lines, "stock") + 1] = "0/1 0/1 0/1"
        else:  # trigger lead that is not an integer
            idx = trigger_line_indices(lines)
            toks = lines[idx[0]].split(" ")
            toks[3] = "x5"
            lines[idx[0]] = " ".join(toks)
        out.append(("schema_%02d" % kind, body_text(lines)))
    return out


def overflow_family(rng):
    """ArithmeticOverflow: a canonical rational beyond RAT_LIMIT."""
    out = []
    cases = [
        ("depth_big", lambda p: p.__setitem__("depth", Fraction(5000000000))),
        ("depth_big_den", lambda p: p.__setitem__("depth", Fraction(1, 10000000000))),
        ("limits_min_x", lambda p: p["limits"].__setitem__(0, Fraction(3000000000))),
        ("limits_max_feed", lambda p: p["limits"].__setitem__(4, Fraction(2147483649))),
        ("stock_point", lambda p: p["stock"].__setitem__(1, (Fraction(3000000000), Fraction(0)))),
        ("outline_point", lambda p: p["outline"].__setitem__(2, (Fraction(2147483649), Fraction(90)))),
        ("hole_point", lambda p: p["holes"][0].__setitem__(0, (Fraction(-3000000000), Fraction(30)))),
        ("forbidden_point", lambda p: p["forbidden"][0].__setitem__(1, (Fraction(4000000000), Fraction(60)))),
        ("move_from", lambda p: p["moves"][0].__setitem__("from", (Fraction(2500000000), Fraction(0)))),
        ("move_to", lambda p: p["moves"][0].__setitem__("to", (Fraction(0), Fraction(2500000000)))),
        ("move_layer", lambda p: p["moves"][0].__setitem__("layer", Fraction(3000000000))),
        ("move_feed", lambda p: p["moves"][0].__setitem__("feed", Fraction(5000000000))),
        ("limits_max_y", lambda p: p["limits"].__setitem__(3, Fraction(2147483649))),
        ("limits_min_y", lambda p: p["limits"].__setitem__(2, Fraction(-2147483649))),
        ("stock_big_den", lambda p: p["stock"].__setitem__(2, (Fraction(100), Fraction(1, 3000000000)))),
        ("outline_big_den", lambda p: p["outline"].__setitem__(3, (Fraction(10), Fraction(1, 2147483649)))),
    ]
    for index, (name, mutate) in enumerate(cases):
        pair = base_pair()
        pair["pair_id"] = "o%04d" % index
        mutate(pair)
        out.append((name, serialize(pair)))
    return out


def digest_family(rng):
    """DigestMismatch: recorded digest differs from the recomputed digest."""
    out = []
    for index in range(8):
        pair = base_pair()
        pair["pair_id"] = "d%04d" % index
        lines = body_lines(pair)
        text = body_text(lines)
        digest_line = "digest " + pair_digest(lines)
        pos = len("digest ") + index
        flip = "0" if digest_line[pos] != "0" else "1"
        out.append(
            ("flip_%d" % index, text.replace(digest_line, digest_line[:pos] + flip + digest_line[pos + 1:]))
        )
    for index in range(8):
        pair = base_pair()
        pair["pair_id"] = "d%04d" % (8 + index)
        # The body is edited but the recorded digest is left stale: the file
        # stays canonical, only the digest no longer matches the prefix.
        lines = body_lines(pair)
        idx = move_line_indices(lines)
        move_idx = idx[index % len(idx)]
        toks = lines[move_idx].split(" ")
        num, den = toks[4].split("/")
        toks[4] = "%d/%s" % (int(num) + 1, den)
        lines[move_idx] = " ".join(toks)
        stale = body_text(body_lines(pair))
        edited = stale.split("\n")
        edited[move_idx] = lines[move_idx]
        out.append(("edit_move_%d" % index, "".join(l + "\n" for l in edited[:-1])))
    return out


def empty_geometry_family(rng):
    """EmptyGeometry: degenerate rings or an empty move list.

    Sixteen distinct variants.  All but one violate ONLY the EmptyGeometry
    rule of section 4.2 step 4:

      * A ring with fewer than three points is degenerate but is not tested
        for simplicity (the Rust verifier only runs the simplicity predicate
        on rings with >= 3 points), so it reports EmptyGeometry alone.
      * A ring with an empty move list reports EmptyGeometry alone; the
        triggers are removed with it, otherwise the empty move list would
        also trip TriggerIndex.

    The exception is `hole_zero_area_collinear`: a zero-area hole polygon
    is necessarily collinear, and the closing edge of a collinear ring
    overlaps its first edge, so the Rust simplicity predicate also reports
    NonSimpleOutline.  The primary code stays EmptyGeometry (rank 3 before
    rank 4); see camel/RESULTS-P2.md for the adjudication.
    """
    out = []
    two = lambda a, b: [
        (Fraction(a[0]), Fraction(a[1])),
        (Fraction(b[0]), Fraction(b[1])),
    ]
    one = lambda a: [(Fraction(a[0]), Fraction(a[1]))]
    collinear = lambda a, b, c: [
        (Fraction(a[0]), Fraction(a[1])),
        (Fraction(b[0]), Fraction(b[1])),
        (Fraction(c[0]), Fraction(c[1])),
    ]
    variants = [
        # (name, mutation)
        ("outline_two_points", lambda p: p.__setitem__("outline", p["outline"][:2])),
        ("no_moves", lambda p: (p.__setitem__("moves", []), p.__setitem__("triggers", []))),
        ("hole_zero_area_collinear", lambda p: p.__setitem__(
            "holes", [collinear((30, 30), (40, 30), (50, 30))])),
        ("hole_two_points", lambda p: p.__setitem__(
            "holes", [two((30, 30), (40, 30))])),
        ("forbidden_two_points", lambda p: p.__setitem__(
            "forbidden", [two((60, 60), (70, 60))])),
        ("stock_two_points", lambda p: p.__setitem__("stock", p["stock"][:2])),
        ("hole_one_point", lambda p: p.__setitem__("holes", [one((30, 30))])),
        ("forbidden_one_point", lambda p: p.__setitem__("forbidden", [one((60, 60))])),
        ("outline_one_point", lambda p: p.__setitem__("outline", p["outline"][:1])),
        ("stock_one_point", lambda p: p.__setitem__("stock", p["stock"][:1])),
        ("outline_two_and_hole_two", lambda p: (
            p.__setitem__("outline", p["outline"][:2]),
            p.__setitem__("holes", [two((30, 30), (40, 30))]))),
        ("outline_one_and_forbidden_one", lambda p: (
            p.__setitem__("outline", p["outline"][:1]),
            p.__setitem__("forbidden", [one((60, 60))]))),
        ("stock_one_and_hole_two", lambda p: (
            p.__setitem__("stock", p["stock"][:1]),
            p.__setitem__("holes", [two((30, 30), (40, 30))]))),
        ("stock_two_and_forbidden_one", lambda p: (
            p.__setitem__("stock", p["stock"][:2]),
            p.__setitem__("forbidden", [one((60, 60))]))),
        ("outline_two_and_no_moves", lambda p: (
            p.__setitem__("outline", p["outline"][:2]),
            p.__setitem__("moves", []),
            p.__setitem__("triggers", []))),
        ("stock_one_outline_one_no_moves", lambda p: (
            p.__setitem__("stock", p["stock"][:1]),
            p.__setitem__("outline", p["outline"][:1]),
            p.__setitem__("moves", []),
            p.__setitem__("triggers", []))),
    ]
    for index, (name, mutate) in enumerate(variants):
        pair = base_pair()
        pair["pair_id"] = "e%04d" % index
        mutate(pair)
        out.append((name, serialize(pair)))
    return out


def nonsimple_family(rng):
    """NonSimpleOutline: a self-intersecting or degenerate ring."""
    out = []
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "n%04d" % index
        kind = index % 8
        if kind == 0:  # crossed outline (asymmetric: non-zero signed area)
            pair["outline"] = [
                (Fraction(10), Fraction(10)),
                (Fraction(90), Fraction(10)),
                (Fraction(20), Fraction(60)),
                (Fraction(70), Fraction(60)),
            ]
            pair["holes"] = []
            pair["forbidden"] = []
        elif kind == 1:  # repeated non-closing vertex in the outline
            pair["outline"][1] = pair["outline"][0]
            pair["holes"] = []
            pair["forbidden"] = []
        elif kind == 2:  # collinear fold-back in the outline
            pair["outline"] = [
                (Fraction(10), Fraction(10)),
                (Fraction(90), Fraction(10)),
                (Fraction(60), Fraction(10)),
                (Fraction(90), Fraction(90)),
                (Fraction(10), Fraction(90)),
            ]
            pair["holes"] = []
            pair["forbidden"] = []
        elif kind == 3:  # hole with a collinear fold-back
            pair["holes"] = [[
                (Fraction(30), Fraction(30)),
                (Fraction(40), Fraction(30)),
                (Fraction(35), Fraction(30)),
                (Fraction(40), Fraction(40)),
            ]]
        elif kind == 4:  # forbidden region with a collinear fold-back
            pair["forbidden"] = [[
                (Fraction(60), Fraction(60)),
                (Fraction(70), Fraction(60)),
                (Fraction(65), Fraction(60)),
                (Fraction(70), Fraction(70)),
            ]]
        elif kind == 5:  # hole with a repeated vertex
            pair["holes"] = [[
                (Fraction(30), Fraction(30)),
                (Fraction(40), Fraction(30)),
                (Fraction(40), Fraction(40)),
                (Fraction(30), Fraction(30)),
            ]]
        elif kind == 6:  # forbidden region with a repeated vertex
            pair["forbidden"] = [[
                (Fraction(60), Fraction(60)),
                (Fraction(70), Fraction(60)),
                (Fraction(70), Fraction(70)),
                (Fraction(60), Fraction(60)),
            ]]
        else:  # crossed hole ring (asymmetric: non-zero signed area)
            pair["holes"] = [[
                (Fraction(30), Fraction(30)),
                (Fraction(44), Fraction(30)),
                (Fraction(32), Fraction(44)),
                (Fraction(40), Fraction(40)),
            ]]
        out.append(("nonsimple_%02d" % kind, serialize(pair)))
    return out


def move_oob_family(rng):
    """MoveOutOfBounds: a move endpoint outside the limits rectangle.

    The base carries no hole and no forbidden region, and every mutated
    endpoint is still inside the stock polygon, so the ONLY rule the fixture
    violates is the move-bounds rule (section 4.2 step 6).  The limits
    rectangle is the inner (10,10)-(90,90) box while the stock is the outer
    (0,0)-(100,100) box, so an endpoint can be inside the stock and outside
    the limits at the same time.
    """
    out = []
    cases = [
        ("last_rapid_to_right", 9, "to", (95, 50)),
        ("last_rapid_to_left", 9, "to", (5, 50)),
        ("last_rapid_to_top", 9, "to", (50, 95)),
        ("last_rapid_to_bottom", 9, "to", (50, 5)),
        ("first_cut_from_right", 0, "from", (95, 50)),
        ("first_cut_from_left", 0, "from", (5, 50)),
        ("first_cut_from_top", 0, "from", (50, 95)),
        ("first_cut_from_bottom", 0, "from", (50, 5)),
        ("contour_to_right", 5, "to", (95, 50)),
        ("contour_to_left", 5, "to", (5, 50)),
        ("contour_to_top", 5, "to", (50, 95)),
        ("contour_to_bottom", 5, "to", (50, 5)),
        ("contour_corner_tr", 5, "to", (95, 95)),
        ("contour_corner_bl", 5, "to", (5, 5)),
        ("outline_cut_to_right", 1, "to", (95, 10)),
        ("outline_cut_to_left", 1, "to", (5, 10)),
    ]
    for index, (name, move_index, end, point) in enumerate(cases):
        pair = base_pair(limits=(10, 10, 90, 90), holes=[], forbidden=[])
        pair["pair_id"] = "m%04d" % index
        set_move_endpoint(pair, move_index, end, point)
        out.append((name, serialize(pair)))
    return out


def hole_outside_family(rng):
    """HoleOutside: a hole that is not strictly inside the outline."""
    out = []
    for index in range(16):
        pair = base_pair(
            holes=[(30, 30, 40, 40), (50, 30, 60, 40)],
            outline_tour=False,
            contour=(20, 55, 50, 80),
        )
        pair["pair_id"] = "h%04d" % index
        kind = index % 8
        if kind == 0:  # hole entirely left of the outline
            pair["holes"][0] = rect_points(-10, 30, 0, 40, 1)
        elif kind == 1:  # hole entirely above the outline
            pair["holes"][0] = rect_points(30, 95, 40, 105, 1)
        elif kind == 2:  # hole edge lying on the outline edge
            pair["holes"][0] = rect_points(30, 10, 40, 20, 1)
        elif kind == 3:  # hole crossing the outline edge
            pair["holes"][0] = rect_points(5, 30, 20, 40, 1)
        elif kind == 4:  # hole entirely right of the outline
            pair["holes"][0] = rect_points(95, 30, 105, 40, 1)
        elif kind == 5:  # hole crossing the top outline edge
            pair["holes"][0] = rect_points(30, 85, 40, 95, 1)
        elif kind == 6:  # two holes intersecting
            pair["holes"][1] = rect_points(35, 30, 45, 40, 1)
        else:  # two holes touching edge to edge
            pair["holes"][1] = rect_points(40, 30, 50, 40, 1)
        out.append(("holeoutside_%02d" % kind, serialize(pair)))
    return out


def discontinuity_family(rng):
    """Discontinuity: a move does not start where the previous one ended."""
    out = []
    for index in range(16):
        pair = base_pair(outline_tour=False, contour=(20, 55, 50, 80))
        pair["pair_id"] = "c%04d" % index
        move_index = 1 + (index % (len(pair["moves"]) - 1))
        move = pair["moves"][move_index]
        move["from"] = (move["from"][0] + 1, move["from"][1])
        out.append(("discontinuity_%02d" % index, serialize(pair)))
    return out


def feed_family(rng):
    """FeedInvalid: bad feed values or a rapid that carries a feed."""
    out = []
    bad_feeds = [
        ("feed_zero", Fraction(0)),
        ("feed_negative", Fraction(-1)),
        ("feed_negative_half", Fraction(-1, 2)),
        ("feed_above_max", Fraction(5001)),
        ("feed_way_above_max", Fraction(100000)),
        ("feed_missing", None),
        ("feed_negative_third", Fraction(-1, 2)),
        ("feed_just_above_max", Fraction(10001, 2)),
    ]
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "f%04d" % index
        if index % 2 == 0:
            name, value = bad_feeds[index // 2]
            target = None
            for move in pair["moves"]:
                if move["kind"] == "cut":
                    target = move
                    break
            target["feed"] = value
        else:
            name = "rapid_with_feed_%02d" % index
            target = None
            for move in pair["moves"]:
                if move["kind"] == "rapid":
                    target = move
                    break
            target["feed"] = Fraction(1200)
        out.append((name, serialize(pair)))
    return out


def depth_family(rng):
    """DepthInvalid: depth or layer height out of range."""
    out = []
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "t%04d" % index
        kind = index % 8
        if kind == 0:
            pair["moves"][0]["layer"] = Fraction(11)
        elif kind == 1:
            pair["moves"][0]["layer"] = Fraction(-1)
        elif kind == 2:
            pair["depth"] = Fraction(0)
        elif kind == 3:
            pair["depth"] = Fraction(-10)
        elif kind == 4:
            pair["moves"][1]["layer"] = Fraction(20)
        elif kind == 5:
            pair["moves"][1]["layer"] = Fraction(-1, 2)
        elif kind == 6:
            pair["moves"][2]["layer"] = Fraction(31, 2)
        else:
            pair["moves"][2]["layer"] = Fraction(-1, 4)
        out.append(("depthinvalid_%02d" % kind, serialize(pair)))
    return out


def cut_outside_stock_family(rng):
    """CutOutsideStock: a cut segment that is not inside the closed stock."""
    out = []
    for index in range(16):
        pair = base_pair(limits=(-20, -20, 120, 120))
        pair["pair_id"] = "g%04d" % index
        kind = index % 8
        if kind == 0:
            set_move_endpoint(pair, 5, "to", (105, 50))
        elif kind == 1:
            set_move_endpoint(pair, 5, "to", (-5, 50))
        elif kind == 2:
            set_move_endpoint(pair, 5, "to", (50, 105))
        elif kind == 3:
            set_move_endpoint(pair, 5, "to", (50, -5))
        elif kind == 4:
            set_move_endpoint(pair, 1, "to", (105, 10))
        elif kind == 5:
            set_move_endpoint(pair, 1, "to", (10, 105))
        elif kind == 6:
            set_move_endpoint(pair, 6, "to", (105, 55))
        else:
            set_move_endpoint(pair, 6, "to", (45, 105))
        out.append(("cutoutsidestock_%02d" % kind, serialize(pair)))
    return out


def cut_in_forbidden_family(rng):
    """CutInForbidden: a cut segment that meets a forbidden region or a hole."""
    out = []
    for index in range(16):
        pair = base_pair(
            holes=[(20, 20, 30, 30)],
            forbidden=[(60, 60, 70, 70)],
            outline_tour=False,
            contour=(20, 55, 80, 75),
        )
        pair["pair_id"] = "i%04d" % index
        kind = index % 8
        if kind == 0:  # cut strictly inside a forbidden region
            set_move_endpoint(pair, 1, "from", (63, 63))
            set_move_endpoint(pair, 1, "to", (67, 67))
        elif kind == 1:  # cut crossing a forbidden region
            set_move_endpoint(pair, 1, "from", (55, 65))
            set_move_endpoint(pair, 1, "to", (75, 65))
        elif kind == 2:  # cut endpoint inside a forbidden region
            set_move_endpoint(pair, 1, "from", (65, 65))
            set_move_endpoint(pair, 1, "to", (75, 65))
        elif kind == 3:  # cut crossing a hole
            set_move_endpoint(pair, 1, "from", (15, 25))
            set_move_endpoint(pair, 1, "to", (35, 25))
        elif kind == 4:  # cut endpoint inside a hole
            set_move_endpoint(pair, 1, "from", (25, 25))
            set_move_endpoint(pair, 1, "to", (35, 25))
        elif kind == 5:  # cut touching a hole boundary
            set_move_endpoint(pair, 1, "from", (15, 20))
            set_move_endpoint(pair, 1, "to", (25, 30))
        elif kind == 6:  # cut crossing both regions
            set_move_endpoint(pair, 1, "from", (15, 25))
            set_move_endpoint(pair, 1, "to", (75, 65))
        else:  # cut grazing a forbidden corner
            set_move_endpoint(pair, 1, "from", (55, 60))
            set_move_endpoint(pair, 1, "to", (65, 70))
        out.append(("cutinforbidden_%02d" % kind, serialize(pair)))
    return out


def trigger_index_family(rng):
    """TriggerIndex: a trigger at_move that is not below the move count."""
    out = []
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "r%04d" % index
        move_count = len(pair["moves"])
        if index % 2 == 0:
            pair["triggers"][0]["at_move"] = move_count + index // 2
        else:
            pair["triggers"][0]["at_move"] = 1000 + index
        pair["triggers"].sort(
            key=lambda t: (t["at_move"], t["action"], t["lead_ticks"])
        )
        out.append(("triggerindex_%02d" % index, serialize(pair)))
    return out


def trigger_lead_family(rng):
    """TriggerLead: a trigger lead outside [-max_lead_ticks, 0]."""
    out = []
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "l%04d" % index
        if index % 2 == 0:
            pair["triggers"][0]["lead_ticks"] = -(pair["limits"][5] + 1 + index)
        else:
            pair["triggers"][0]["lead_ticks"] = 1 + index
        pair["triggers"].sort(
            key=lambda t: (t["at_move"], t["action"], t["lead_ticks"])
        )
        out.append(("triggerlead_%02d" % index, serialize(pair)))
    return out


def trigger_duplicate_family(rng):
    """TriggerDuplicate: two trigger rows sharing (at_move, action)."""
    out = []
    for index in range(16):
        pair = base_pair()
        pair["pair_id"] = "u%04d" % index
        first = pair["triggers"][0]
        if index % 3 == 0:  # exact duplicate row
            pair["triggers"].insert(1, dict(first))
        elif index % 3 == 1:  # duplicate with a different lead
            copy = dict(first)
            copy["lead_ticks"] = first["lead_ticks"] - 1
            pair["triggers"].insert(1, copy)
        else:  # duplicate of the second row
            pair["triggers"].append(dict(pair["triggers"][1]))
        pair["triggers"].sort(
            key=lambda t: (t["at_move"], t["action"], t["lead_ticks"])
        )
        out.append(("triggerduplicate_%02d" % index, serialize(pair)))
    return out


INVALID_FAMILIES = [
    ("Schema", schema_family),
    ("ArithmeticOverflow", overflow_family),
    ("DigestMismatch", digest_family),
    ("EmptyGeometry", empty_geometry_family),
    ("NonSimpleOutline", nonsimple_family),
    ("MoveOutOfBounds", move_oob_family),
    ("HoleOutside", hole_outside_family),
    ("Discontinuity", discontinuity_family),
    ("FeedInvalid", feed_family),
    ("DepthInvalid", depth_family),
    ("CutOutsideStock", cut_outside_stock_family),
    ("CutInForbidden", cut_in_forbidden_family),
    ("TriggerIndex", trigger_index_family),
    ("TriggerLead", trigger_lead_family),
    ("TriggerDuplicate", trigger_duplicate_family),
]



# ============================================================ driver / CLI


def build_corpus(seed, n_valid, n_invalid):
    """Generate the corpus deterministically.

    Returns (valid_entries, invalid_entries) where each entry is a dict with
    fixture_id, path, expected_verdict, expected_code, family and text.
    """
    rng = random.Random(seed)
    valid_entries = []
    invalid_entries = []

    for index in range(n_valid):
        params = valid_params(rng, index)
        pair, family = build_valid_pair(rng, index, params)
        text = serialize(pair)
        result = oracle(text)
        if result["verdict"] != "accept" or result["code"] != "-":
            raise SystemExit(
                "oracle rejected a by-construction valid fixture\n"
                "fixture: v%04d\nfamily: %s\nverdict: %s\ncode: %s\n%s"
                % (index, family, result["verdict"], result["code"], text)
            )
        valid_entries.append(
            {
                "fixture_id": "v%04d" % index,
                "path": "valid/v%04d.pair" % index,
                "expected_verdict": "accept",
                "expected_code": "-",
                "family": family,
                "text": text,
            }
        )

    per_family = n_invalid // len(INVALID_FAMILIES)
    remainder = n_invalid % len(INVALID_FAMILIES)
    counter = 0
    for family_index, (code, generator) in enumerate(INVALID_FAMILIES):
        want = per_family + (1 if family_index < remainder else 0)
        produced = generator(rng)
        for variant_index in range(want):
            if variant_index < len(produced):
                name, text = produced[variant_index]
                suffix = ""
            else:
                name, text = produced[variant_index % len(produced)]
                suffix = "_r%d" % (variant_index // len(produced))
            result = oracle(text)
            if result["verdict"] != "reject" or result["code"] != code:
                raise SystemExit(
                    "oracle disagreed with the by-construction expectation\n"
                    "family: %s_%02d%s\nexpected code: %s\n"
                    "oracle: %s/%s\ncodes: %s\n%s"
                    % (
                        code,
                        variant_index,
                        suffix,
                        code,
                        result["verdict"],
                        result["code"],
                        ",".join(result["codes"]),
                        text,
                    )
                )
            invalid_entries.append(
                {
                    "fixture_id": "i%04d" % counter,
                    "path": "invalid/i%04d.pair" % counter,
                    "expected_verdict": "reject",
                    "expected_code": code,
                    "family": "%s_%02d%s" % (code, variant_index, suffix),
                    "text": text,
                }
            )
            counter += 1
    return valid_entries, invalid_entries


def write_corpus(entries, out_dir):
    """Write the fixtures and the manifest; returns the manifest rows."""
    os.makedirs(os.path.join(out_dir, "valid"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "invalid"), exist_ok=True)
    rows = []
    for entry in entries:
        full = os.path.join(out_dir, entry["path"])
        with open(full, "w", encoding="ascii", newline="\n") as handle:
            handle.write(entry["text"])
        rows.append(
            (
                entry["fixture_id"],
                entry["path"],
                entry["expected_verdict"],
                entry["expected_code"],
                entry["family"],
            )
        )
    rows.sort(key=lambda row: row[0])
    with open(
        os.path.join(out_dir, "manifest.tsv"), "w", encoding="ascii", newline="\n"
    ) as handle:
        handle.write("fixture_id\tpath\texpected_verdict\texpected_code\tfamily\n")
        for row in rows:
            handle.write("\t".join(row) + "\n")
    return rows


def tree_digest(root):
    """sha256 over sorted lines 'sha256(file)  relative/path'."""
    lines = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            with open(full, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            lines.append("%s  %s\n" % (digest, rel))
    lines.sort()
    return hashlib.sha256("".join(lines).encode("ascii")).hexdigest()


def run_verifier(verifier, out_dir, rows):
    """Cross-check every fixture against the Rust verifier."""
    expected = {row[1]: (row[2], row[3]) for row in rows}
    paths = [os.path.join(out_dir, row[1]) for row in rows]
    results = {
        "checked": 0,
        "false_accepts": 0,
        "false_rejects": 0,
        "code_mismatches": 0,
        "digest_mismatches": 0,
        "secondary_code_differences": 0,
        "disagreements": [],
    }
    chunk = 100
    for start in range(0, len(paths), chunk):
        batch = paths[start : start + chunk]
        proc = subprocess.run(
            [verifier] + batch, capture_output=True, text=True
        )
        for line in proc.stdout.splitlines():
            parts = line.split(" ")
            if len(parts) < 3:
                continue
            action, path, payload = parts[0], parts[1], " ".join(parts[2:])
            rel = os.path.relpath(path, out_dir)
            if rel not in expected:
                results["disagreements"].append(
                    {"file": rel, "issue": "unexpected_output"}
                )
                continue
            exp_verdict, exp_code = expected[rel]
            results["checked"] += 1
            if action == "accept":
                if exp_verdict == "reject":
                    results["false_accepts"] += 1
                    results["disagreements"].append(
                        {"file": rel, "issue": "false_accept", "expected": exp_code}
                    )
                    continue
                # The digest of an accepted fixture must equal the digest the
                # Python oracle recomputed over the same prefix.
                with open(os.path.join(out_dir, rel), "r", encoding="ascii") as fh:
                    body = fh.read()
                prefix = body[: body.rindex("\n", 0, len(body) - 1) + 1]
                mine = hashlib.sha256(prefix.encode("ascii")).hexdigest()
                if payload != mine:
                    results["digest_mismatches"] += 1
                    results["disagreements"].append(
                        {
                            "file": rel,
                            "issue": "digest_mismatch",
                            "rust": payload,
                            "python": mine,
                        }
                    )
            else:
                if exp_verdict == "accept":
                    results["false_rejects"] += 1
                    results["disagreements"].append(
                        {"file": rel, "issue": "false_reject", "codes": payload}
                    )
                    continue
                primary = payload.split(",")[0]
                if primary != exp_code:
                    results["code_mismatches"] += 1
                    results["disagreements"].append(
                        {
                            "file": rel,
                            "issue": "code_mismatch",
                            "expected": exp_code,
                            "actual": primary,
                            "codes": payload,
                        }
                    )
                    continue
                oracle_codes = oracle(
                    open(os.path.join(out_dir, rel), "r", encoding="ascii").read()
                )["codes"]
                if sorted(oracle_codes) != sorted(payload.split(",")):
                    results["secondary_code_differences"] += 1
                    results["disagreements"].append(
                        {
                            "file": rel,
                            "issue": "secondary_code_difference",
                            "oracle": ",".join(oracle_codes),
                            "rust": payload,
                        }
                    )
    return results


def determinism_check(seed, n_valid, n_invalid):
    """Three runs with the same seed must give identical tree digests.

    The three runs are written into three separate temporary directories (one
    per run) so that the check exercises the real write path; the directories
    are removed afterwards with shutil.rmtree (never a shell `rm`).
    """
    import shutil
    import tempfile

    digests = []
    workdir = tempfile.mkdtemp(prefix="camel-p2-determinism-")
    try:
        for run in range(3):
            target = os.path.join(workdir, "run%d" % run)
            os.makedirs(target, exist_ok=True)
            valid_entries, invalid_entries = build_corpus(seed, n_valid, n_invalid)
            write_corpus(valid_entries + invalid_entries, target)
            digests.append(tree_digest(target))
        other_seed = seed + 1
        target = os.path.join(workdir, "other")
        os.makedirs(target, exist_ok=True)
        valid_entries, invalid_entries = build_corpus(other_seed, n_valid, n_invalid)
        write_corpus(valid_entries + invalid_entries, target)
        other_digest = tree_digest(target)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return {
        "tree_digest": digests[0],
        "runs": len(digests),
        "identical": len(set(digests)) == 1,
        "digests": digests,
        "seed_effect": {
            "other_seed": other_seed,
            "other_seed_digest": other_digest,
            "other_seed_digest_differs": other_digest != digests[0],
        },
    }


def heldout_check(seed, n_valid, n_invalid):
    """The held-out seed must produce a same-layout corpus."""
    valid_entries, invalid_entries = build_corpus(seed, n_valid, n_invalid)
    return {
        "seed": seed,
        "valid": len(valid_entries),
        "invalid": len(invalid_entries),
        "layout": ["valid/<id>.pair", "invalid/<id>.pair", "manifest.tsv"],
    }


def family_stats(entries):
    counts = {}
    for entry in entries:
        counts[entry["family"]] = counts.get(entry["family"], 0) + 1
    return dict(sorted(counts.items()))


def code_stats(invalid_entries):
    counts = {}
    for entry in invalid_entries:
        counts[entry["expected_code"]] = counts.get(entry["expected_code"], 0) + 1
    return dict(sorted(counts.items()))


def richness(valid_entries):
    holes = forbidden = triggers = 0
    hundred = 0
    for entry in valid_entries:
        text = entry["text"]
        body = text.split("moves ")[1]
        move_count = int(body.split("\n")[0])
        if "\nhole\n" in text:
            holes += 1
        if "\nforbidden\n" in text:
            forbidden += 1
        if int(text.split("triggers ")[1].split("\n")[0]) > 0:
            triggers += 1
        if move_count == 100:
            hundred += 1
    total = len(valid_entries)
    return {
        "total": total,
        "with_hole": holes,
        "with_forbidden": forbidden,
        "with_trigger": triggers,
        "with_exactly_100_moves": hundred,
        "fraction_with_hole": round(holes / total, 4) if total else 0.0,
        "fraction_with_forbidden": round(forbidden / total, 4) if total else 0.0,
        "fraction_with_trigger": round(triggers / total, 4) if total else 0.0,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Deterministic camel/cam-pair@0 generator with an independent "
        "Python oracle and a Rust cross-check."
    )
    parser.add_argument("--seed", type=int, default=42)
    # Default output root is camel/fixtures/p2, NOT camel/fixtures: the D1
    # fixture set already occupies camel/fixtures/{valid,invalid,manifest.tsv}
    # and P2 must not disturb it.  Deviation from AGENT-PROMPTS.md section 5
    # P2 is recorded in camel/RESULTS-P2.md.
    parser.add_argument("--out", default="camel/fixtures/p2")
    parser.add_argument("--valid", type=int, default=120)
    parser.add_argument("--invalid", type=int, default=120)
    parser.add_argument("--check", action="store_true", default=True)
    parser.add_argument("--no-check", dest="check", action="store_false")
    parser.add_argument("--verifier", default="camel/target/release/camel-verify")
    parser.add_argument("--report", default="camel/results/p2-results.json")
    parser.add_argument("--heldout-seed", type=int, default=20261229)
    parser.add_argument("--no-determinism", dest="determinism", action="store_false")
    parser.set_defaults(determinism=True)
    args = parser.parse_args()

    started = time.time()
    valid_entries, invalid_entries = build_corpus(args.seed, args.valid, args.invalid)
    entries = valid_entries + invalid_entries

    # Oracle vs by-construction labels: asserted during the build above; re-run
    # here over the whole corpus to record the checked count.
    oracle_checked = 0
    oracle_disagreements = []
    for entry in entries:
        result = oracle(entry["text"])
        oracle_checked += 1
        if result["verdict"] != entry["expected_verdict"] or (
            result["code"] != entry["expected_code"]
        ):
            oracle_disagreements.append(
                {
                    "file": entry["path"],
                    "expected": entry["expected_code"],
                    "oracle": result["code"],
                }
            )

    rows = write_corpus(entries, args.out)
    digest = tree_digest(args.out)

    report = {
        "seed": args.seed,
        "out": args.out,
        "valid": len(valid_entries),
        "invalid": len(invalid_entries),
        "families": code_stats(invalid_entries),
        "valid_families": family_stats(valid_entries),
        "oracle_vs_manifest": {
            "checked": oracle_checked,
            "disagreements": oracle_disagreements,
        },
        "richness": richness(valid_entries),
        "tree_digest": digest,
    }

    if args.determinism:
        report["determinism"] = determinism_check(
            args.seed, args.valid, args.invalid
        )
    else:
        report["determinism"] = {"runs": 0, "identical": None, "skipped": True}

    report["heldout"] = heldout_check(args.heldout_seed, args.valid, args.invalid)
    # Top-level seed_effect (P2 report schema): the tree digest must change
    # when the seed changes.
    report["seed_effect"] = {
        "seed_43_digest_differs": bool(
            report["determinism"]
            .get("seed_effect", {})
            .get("other_seed_digest_differs", False)
        ),
        "other_seed": report["determinism"].get("seed_effect", {}).get(
            "other_seed", args.seed + 1
        ),
        "other_seed_digest": report["determinism"].get("seed_effect", {}).get(
            "other_seed_digest", None
        ),
    }

    if args.check:
        if not os.path.exists(args.verifier):
            print(
                "verifier not found: %s (build it first)" % args.verifier,
                file=sys.stderr,
            )
            return 2
        report["rust_vs_manifest"] = run_verifier(args.verifier, args.out, rows)
    else:
        report["rust_vs_manifest"] = {"checked": 0, "skipped": True}

    report["runtime_s"] = round(time.time() - started, 3)
    report["python"] = sys.version.split()[0]
    report["commands"] = [
        "python3 camel/tools/gen_pairs.py --seed %d --out %s --valid %d --invalid %d"
        % (args.seed, args.out, args.valid, args.invalid),
        "cargo build --release --manifest-path camel/Cargo.toml",
        "%s %s/valid/v0000.pair %s/invalid/i0000.pair"
        % (args.verifier, args.out, args.out),
    ]
    report["thresholds"] = {
        "min_valid": 100,
        "min_invalid": 100,
        "min_per_code": 8,
        "min_rust_disagreements": 0,
        "min_oracle_disagreements": 0,
        "max_runtime_s": 120,
        "min_fraction_with_hole": 0.8,
        "min_fraction_with_forbidden": 0.5,
        "min_fraction_with_trigger": 0.5,
        "min_pairs_with_100_moves": 10,
    }

    checks = []
    checks.append(("valid_count", report["valid"] >= 100))
    checks.append(("invalid_count", report["invalid"] >= 100))
    checks.append(
        ("per_code_min_8", all(v >= 8 for v in report["families"].values()))
    )
    checks.append(("codes_covered", len(report["families"]) == 15))
    checks.append(
        ("oracle_agreement", len(oracle_disagreements) == 0)
    )
    if args.check:
        rust = report["rust_vs_manifest"]
        checks.append(
            (
                "rust_agreement",
                rust["false_accepts"] == 0
                and rust["false_rejects"] == 0
                and rust["code_mismatches"] == 0
                and rust["digest_mismatches"] == 0
                and rust["secondary_code_differences"] == 0,
            )
        )
    if args.determinism:
        det = report["determinism"]
        checks.append(("determinism_identical", det["identical"] is True))
        checks.append(
            ("seed_changes_digest", det["seed_effect"]["other_seed_digest_differs"])
        )
    checks.append(("runtime_under_120s", report["runtime_s"] <= 120))
    rich = report["richness"]
    checks.append(("rich_holes", rich["fraction_with_hole"] >= 0.8))
    checks.append(
        ("rich_forbidden", rich["fraction_with_forbidden"] >= 0.5)
    )
    checks.append(("rich_triggers", rich["fraction_with_trigger"] >= 0.5))
    checks.append(
        ("rich_100_moves", rich["with_exactly_100_moves"] >= 10)
    )

    report["checks"] = {name: bool(value) for name, value in checks}
    report["verdict"] = "pass" if all(value for _, value in checks) else "fail"

    report_dir = os.path.dirname(args.report)
    if report_dir:
        os.makedirs(report_dir, exist_ok=True)
    with open(args.report, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")

    print(
        json.dumps(
            {
                "verdict": report["verdict"],
                "valid": report["valid"],
                "invalid": report["invalid"],
                "oracle_disagreements": len(oracle_disagreements),
                "rust": {
                    k: v
                    for k, v in report["rust_vs_manifest"].items()
                    if k != "disagreements"
                },
                "tree_digest": report["tree_digest"],
                "runtime_s": report["runtime_s"],
            },
            indent=2,
        )
    )
    if args.check:
        for item in report["rust_vs_manifest"]["disagreements"][:20]:
            print("DISAGREEMENT:", json.dumps(item))
    return 0 if report["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
