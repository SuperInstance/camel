#!/usr/bin/env python3
"""Deterministic D1 fixture generator + Rust cross-check (task cam-03).

NOTE: P2 owns camel/tools/gen_pairs.py (the full independent oracle). This script
is cam-03's own generator for the D1 MVP acceptance set (>=100 valid, >=100
invalid pairs + manifest) and does not replace P2's tool.

Pure Python 3 stdlib: fractions, hashlib, random, os, sys, subprocess,
argparse, json. Valid pairs are built by construction with conservative margins;
invalid pairs mutate one rule at a time and are re-sealed with a correct digest
(except DigestMismatch). Every fixture is cross-checked against the Rust
camel-verify binary; false accepts / false rejects / code mismatches are counted.

Usage:
    python3 camel/tools/gen_d1_fixtures.py --seed 42 --out camel/fixtures
    python3 camel/tools/gen_d1_fixtures.py --seed 42 --out camel/fixtures --no-check
"""
import argparse
import copy
import hashlib
import json
import os
import random
import subprocess
import sys
from fractions import Fraction as F

SCHEMA = "camel/cam-pair@0"
GOLDEN_DIGEST = "1bfe285084ddea5e1e03a8bcb095f28ffa9d8dcb67f6699376397e066aae0058"


def rat(n: int, d: int = 1) -> F:
    return F(n, d)


def fmt(x: F) -> str:
    return f"{x.numerator}/{x.denominator}"


# ------------------------------------------------------------- serialization


def serialize(pair: dict) -> str:
    """Canonical camel/cam-pair@0 text (lines 1-10 + correct digest line)."""
    lines = [SCHEMA, f"id {pair['pair_id']}", f"depth {fmt(pair['depth'])}"]
    lim = pair["limits"]
    lines.append(
        f"limits {fmt(lim[0])} {fmt(lim[1])} {fmt(lim[2])} {fmt(lim[3])} "
        f"{fmt(lim[4])} {lim[5]}"
    )
    for section in ("stock", "outline"):
        lines.append(section)
        for (x, y) in pair[section]:
            lines.append(f"{fmt(x)} {fmt(y)}")
        lines.append("end")
    for section, plural in (("hole", "holes"), ("forbidden", "forbidden")):
        for ring in pair[plural]:
            lines.append(section)
            for (x, y) in ring:
                lines.append(f"{fmt(x)} {fmt(y)}")
            lines.append("end")
    lines.append(f"moves {len(pair['moves'])}")
    for mv in pair["moves"]:
        feed = fmt(mv["feed"]) if mv["feed"] is not None else "-"
        lines.append(
            f"move {mv['kind']} {fmt(mv['from'][0])} {fmt(mv['from'][1])} "
            f"{fmt(mv['to'][0])} {fmt(mv['to'][1])} {fmt(mv['layer'])} {feed}"
        )
    lines.append(f"triggers {len(pair['triggers'])}")
    for t in pair["triggers"]:
        lines.append(f"trigger {t['at_move']} {t['action']} {t['lead_ticks']}")
    prefix = "".join(l + "\n" for l in lines)
    digest = hashlib.sha256(prefix.encode("ascii")).hexdigest()
    return prefix + f"digest {digest}\n"


def to_lines(text: str):
    return text.split("\n")[:-1]


def reseal(lines) -> str:
    prefix = "".join(l + "\n" for l in lines)
    digest = hashlib.sha256(prefix.encode("ascii", "replace")).hexdigest()
    return prefix + f"digest {digest}\n"


# ------------------------------------------------------------ valid builder


def build_valid(rng: random.Random, idx: int, opts=None) -> dict:
    """Build a pair valid by construction (mirrors the Rust in-test generator).

    Layout: stock rectangle (0,0)-(w,h); outline rectangle inset by m with each
    edge subdivided into `seg` exact-rational segments; holes (0-3) as 6x6 squares
    along the bottom strip; forbidden (0-2) as 6x6 squares along the top strip;
    optionally a closed cut tour along the outline; optional trailing rapid;
    optional repeated interior rectangle tours (free middle band, clear of
    holes/forbidden by margin >= 4); 0-6 sorted unique triggers.
    """
    opts = opts or {}
    m = rng.randint(5, 15)
    n_h = opts.get("n_h", rng.randint(0, 3))
    n_f = opts.get("n_f", rng.randint(0, 2))
    k_max = max(n_h, n_f)
    span = 14 * (k_max - 1) if k_max >= 1 else 0
    w = 2 * m + 20 + span + rng.randint(0, 30)
    h_base = opts.get("h_min")
    h = (h_base if h_base is not None else 2 * m + 30) + rng.randint(0, 20)
    # Interior-tour pairs need a taller middle band (clearance >= 8 above the ring).
    if opts.get("interior_tours", 0) > 0 and h < 2 * m + 44:
        h = 2 * m + 44

    stock = [(rat(0), rat(0)), (rat(w), rat(0)), (rat(w), rat(h)), (rat(0), rat(h))]

    seg = opts.get("seg", rng.choice([1, 2, 5, 25]))
    x0, x1, y0, y1 = m, w - m, m, h - m
    outline = []
    for i in range(seg):
        outline.append((rat(x0 * seg + i * (x1 - x0), seg), rat(y0)))
    for i in range(seg):
        outline.append((rat(x1), rat(y0 * seg + i * (y1 - y0), seg)))
    for i in range(seg):
        outline.append((rat(x1 * seg - i * (x1 - x0), seg), rat(y1)))
    for i in range(seg):
        outline.append((rat(x0), rat(y1 * seg - i * (y1 - y0), seg)))

    holes = []
    for k in range(n_h):
        hx = m + 6 + 14 * k
        holes.append(
            [(rat(hx), rat(m + 6)), (rat(hx + 6), rat(m + 6)),
             (rat(hx + 6), rat(m + 12)), (rat(hx), rat(m + 12))]
        )
    forbidden = []
    for k in range(n_f):
        fx = m + 6 + 14 * k
        forbidden.append(
            [(rat(fx), rat(h - m - 12)), (rat(fx + 6), rat(h - m - 12)),
             (rat(fx + 6), rat(h - m - 6)), (rat(fx), rat(h - m - 6))]
        )

    depth = rng.randint(2, 50)
    max_feed = rng.randint(100, 5000)
    max_lead = rng.randint(1, 128)

    moves = []
    if opts.get("outline_tour", True):
        n = len(outline)
        for i in range(n):
            layer_choice = rng.randint(0, 2)
            layer = (rat(0) if layer_choice == 0
                     else (rat(depth, 2) if layer_choice == 1 else rat(depth)))
            moves.append({
                "kind": "cut",
                "from": outline[i],
                "to": outline[(i + 1) % n],
                "layer": layer,
                "feed": rat(rng.randint(1, max_feed)),
            })
    if opts.get("no_rapid") is not True and rng.randint(0, 1) == 0:
        moves.append({
            "kind": "rapid",
            "from": outline[0],
            "to": (rat(m + 1), rat(m + 1)),
            "layer": rat(0),
            "feed": None,
        })

    # Interior contour tours: identical closed rectangles in the free middle band
    # (y in [m+16, m+24]), clear of holes (y <= m+12) and forbidden (y >= h-m-12
    # with h >= 2m+44 for this family).
    for _ in range(opts.get("interior_tours", 0)):
        cx0, cy0 = m + 8, m + 16
        cx1, cy1 = m + 16, m + 24
        ring = [(rat(cx0), rat(cy0)), (rat(cx1), rat(cy0)),
                (rat(cx1), rat(cy1)), (rat(cx0), rat(cy1))]
        for i in range(4):
            moves.append({
                "kind": "cut",
                "from": ring[i],
                "to": ring[(i + 1) % 4],
                "layer": rat(depth),
                "feed": rat(rng.randint(1, max_feed)),
            })

    m_count = len(moves)
    n_t = opts.get("n_triggers", rng.randint(0, 6))
    n_t = min(n_t, m_count)
    used = set()
    rows = []
    for _ in range(n_t):
        while True:
            at = rng.randint(0, m_count - 1)
            if at not in used:
                used.add(at)
                break
        rows.append({"at_move": at, "action": f"act_{len(rows)}",
                     "lead_ticks": -rng.randint(0, max(max_lead - 1, 0))})
    rows.sort(key=lambda t: (t["at_move"], t["action"], t["lead_ticks"]))

    return {
        "pair_id": f"v{idx:04d}",
        "depth": rat(depth),
        "limits": (rat(0), rat(w), rat(0), rat(h), rat(max_feed), max_lead),
        "stock": stock,
        "outline": outline,
        "holes": holes,
        "forbidden": forbidden,
        "moves": moves,
        "triggers": rows,
        "_meta": {"m": m, "w": w, "h": h, "seg": seg, "n_h": n_h, "n_f": n_f,
                  "depth": depth, "max_feed": max_feed, "max_lead": max_lead},
    }


# ------------------------------------------------------------ invalid bases


def base_for(code: str, rng: random.Random, idx: int) -> dict:
    """A valid base pair suited to the mutation family `code`."""
    if code in ("Schema_unsorted", "TriggerDuplicate"):
        return build_valid(rng, idx, opts={"n_triggers": 2, "seg": 1, "no_rapid": True})
    if code in ("TriggerIndex", "TriggerLead"):
        return build_valid(rng, idx, opts={"n_triggers": 1, "seg": 1, "no_rapid": True})
    if code == "CutOutsideStock":
        p = build_valid(rng, idx, opts={"seg": 1, "no_rapid": True})
        lim = p["limits"]
        p["limits"] = (rat(-20), rat(int(lim[1]) + 20), rat(-20), rat(int(lim[3]) + 20),
                       lim[4], lim[5])
        return p
    if code == "CutInForbidden":
        return build_valid(rng, idx, opts={"n_f": 2, "n_h": 2, "seg": 1, "no_rapid": True})
    if code == "HoleOutside":
        return build_valid(rng, idx, opts={"n_h": 2, "seg": 1, "no_rapid": True})
    return build_valid(rng, idx, opts={"seg": 1, "no_rapid": True})


def find_line(lines, prefix):
    for i, l in enumerate(lines):
        if l.startswith(prefix):
            return i
    raise KeyError(prefix)


def outline_point_indices(lines):
    start = find_line(lines, "outline") + 1
    idx = []
    while lines[start + len(idx)] != "end":
        idx.append(start + len(idx))
    return idx


def move_line_indices(lines):
    start = find_line(lines, "moves ") + 1
    idx = []
    while lines[start + len(idx)].startswith("move "):
        idx.append(start + len(idx))
    return idx


def trigger_line_indices(lines):
    start = find_line(lines, "triggers ") + 1
    idx = []
    while lines[start + len(idx)].startswith("trigger "):
        idx.append(start + len(idx))
    return idx


def set_move_line(lines, mi, frm=None, to=None, layer=None, feed=None):
    toks = lines[mi].split(" ")
    if frm is not None:
        toks[2], toks[3] = fmt(frm[0]), fmt(frm[1])
    if to is not None:
        toks[4], toks[5] = fmt(to[0]), fmt(to[1])
    if layer is not None:
        toks[6] = fmt(layer)
    if feed is not None or ("feed" in toks and feed == "-"):
        pass
    lines[mi] = " ".join(toks)


def struct_mutate(pair: dict, fn) -> str:
    p = copy.deepcopy(pair)
    fn(p)
    p.pop("_meta", None)
    return serialize(p)


# ------------------------------------------------------------- invalid sets


def gen_invalid(rng: random.Random):
    """Yield (family, expected_code, text): >= 8 variants of each of the 15
    codes. Lower-priority codes may co-occur; the manifest pins the PRIMARY code."""
    out = []

    def emit(code, family, text):
        out.append((family, code, text))

    # 1. Schema (text-level mutations).
    for k in range(10):
        p = base_for("Schema_unsorted" if k == 5 else "Schema", rng, k)
        lines = to_lines(serialize(p))
        if k == 0:
            lines[0] = "camel/cam-pair@1"
        elif k == 1:
            lines[2] = "depth 4/2"
        elif k == 2:
            oi = outline_point_indices(lines)
            toks = lines[oi[0]].split(" ")
            toks[0] = "+1/1"
            lines[oi[0]] = " ".join(toks)
        elif k == 3:
            si = find_line(lines, "stock")
            ei = si + 1
            while lines[ei] != "end":
                ei += 1
            del lines[ei]
        elif k == 4:
            mi = find_line(lines, "moves ")
            lines[mi] = "moves 99"
        elif k == 5:
            tidx = trigger_line_indices(lines)
            assert len(tidx) >= 2
            lines[tidx[0]], lines[tidx[1]] = lines[tidx[1]], lines[tidx[0]]
        elif k == 6:
            lines.insert(5, "")
        elif k == 7:
            lines[1] = " " + lines[1]
        elif k == 8:
            toks = lines[3].split(" ")
            toks[1] = "200/1"  # min_x > max_x
            lines[3] = " ".join(toks)
        else:
            di = find_line(lines, "digest ")
            lines[di] = lines[di].upper()
            emit("Schema", f"Schema_{k:02d}", "".join(l + "\n" for l in lines))
            continue
        emit("Schema", f"Schema_{k:02d}", reseal(lines))

    # 2. ArithmeticOverflow (RAT_LIMIT = 2^31).
    overflow_vals = [
        ("depth", rat(5000000000)),
        ("depth", rat(1, 10000000000)),
        ("stock_pt", rat(3000000000)),
        ("move_xy", rat(2500000000)),
        ("layer", rat(2147483649)),
        ("feed", rat(3000000000)),
        ("max_feed", rat(2147483649)),
        ("hole_pt", rat(-2147483649)),
    ]
    for k, (where, val) in enumerate(overflow_vals):
        p = base_for("ArithmeticOverflow", rng, k)

        def mut(pp, where=where, val=val):
            if where == "depth":
                pp["depth"] = val
            elif where == "stock_pt":
                pp["stock"][1] = (val, pp["stock"][1][1])
            elif where == "move_xy":
                pp["moves"][0]["to"] = (val, pp["moves"][0]["to"][1])
                if len(pp["moves"]) > 1:
                    pp["moves"][1]["from"] = pp["moves"][0]["to"]
            elif where == "layer":
                pp["moves"][0]["layer"] = val
            elif where == "feed":
                for mv in pp["moves"]:
                    if mv["feed"] is not None:
                        mv["feed"] = val
                        break
            elif where == "max_feed":
                lim = pp["limits"]
                pp["limits"] = (lim[0], lim[1], lim[2], lim[3], val, lim[5])
            elif where == "hole_pt":
                if not pp["holes"]:
                    m0 = pp["_meta"]["m"]
                    pp["holes"] = [[(rat(m0 + 6), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6)),
                                     (rat(m0 + 12), rat(m0 + 12)), (rat(m0 + 6), rat(m0 + 12))]]
                pp["holes"][0][0] = (val, pp["holes"][0][0][1])
        emit("ArithmeticOverflow", f"ArithmeticOverflow_{k:02d}", struct_mutate(p, mut))

    # 3. DigestMismatch: canonical prefix, wrong recorded digest (no re-seal).
    for k in range(8):
        p = base_for("DigestMismatch", rng, k)
        lines = to_lines(serialize(p))
        if k < 4:
            di = find_line(lines, "digest ")
            d = lines[di]
            pos = len("digest ") + k
            flip = "0" if d[pos] != "0" else "1"
            lines[di] = d[:pos] + flip + d[pos + 1:]
        else:
            mli = move_line_indices(lines)
            mi = mli[k % len(mli)]
            toks = lines[mi].split(" ")
            num, den = toks[4].split("/")
            toks[4] = f"{int(num) + 1}/{den}"
            lines[mi] = " ".join(toks)
        emit("DigestMismatch", f"DigestMismatch_{k:02d}", "".join(l + "\n" for l in lines))

    # 4. EmptyGeometry.
    for k in range(8):
        p = base_for("EmptyGeometry", rng, k)

        def mut(pp, k=k):
            m0 = pp["_meta"]["m"]
            if k == 0:
                pp["outline"] = pp["outline"][:2]
            elif k == 1:
                pp["moves"] = []
            elif k == 2:
                pp["holes"] = [[(rat(m0 + 6), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6)),
                                 (rat(m0 + 18), rat(m0 + 6))]]  # collinear, zero area
            elif k == 3:
                pp["holes"] = [[(rat(m0 + 6), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6))]]
            elif k == 4:
                pp["forbidden"] = [[(rat(m0 + 6), rat(m0 + 8)), (rat(m0 + 12), rat(m0 + 8))]]
            elif k == 5:
                pp["forbidden"] = [[(rat(m0 + 6), rat(m0 + 8)), (rat(m0 + 12), rat(m0 + 8)),
                                     (rat(m0 + 18), rat(m0 + 8))]]  # collinear
            elif k == 6:
                pp["outline"] = [(rat(m0), rat(m0)), (rat(m0 + 10), rat(m0)),
                                  (rat(m0 + 20), rat(m0))]  # zero-area outline
            else:
                pp["stock"] = [(rat(0), rat(0)), (rat(10), rat(0)), (rat(20), rat(0))]
        emit("EmptyGeometry", f"EmptyGeometry_{k:02d}", struct_mutate(p, mut))

    # 5. NonSimpleOutline.
    for k in range(8):
        p = base_for("NonSimpleOutline", rng, k)

        def mut(pp, k=k):
            m0 = pp["_meta"]["m"]
            w, h = pp["_meta"]["w"], pp["_meta"]["h"]
            if k == 0:  # crossed outline (non-zero signed area)
                pp["outline"] = [(rat(m0), rat(m0)), (rat(w - m0), rat(m0)),
                                  (rat(m0 + 15), rat(m0 + 25)), (rat(w - m0 - 15), rat(h - m0 - 15))]
            elif k == 1:  # repeated non-closing vertex (keeps non-zero signed area)
                pp["outline"][1] = pp["outline"][0]
            elif k == 2:  # outline fold-back
                pp["outline"] = [(rat(m0), rat(m0)), (rat(w - m0), rat(m0)),
                                  (rat(w - m0 - 10), rat(m0)), (rat(w - m0), rat(h - m0)),
                                  (rat(m0), rat(h - m0))]
            elif k == 3:  # hole fold-back
                hx, hy = m0 + 6, m0 + 6
                pp["holes"] = [[(rat(hx), rat(hy)), (rat(hx + 6), rat(hy)),
                                (rat(hx + 2), rat(hy)), (rat(hx + 6), rat(hy + 6))]]
            elif k == 4:  # hole crossed (asymmetric: crossing + non-zero area)
                hx, hy = m0 + 6, m0 + 6
                pp["holes"] = [[(rat(hx), rat(hy)), (rat(hx + 6), rat(hy)),
                                (rat(hx + 2), rat(hy + 4)), (rat(hx + 5), rat(hy + 6))]]
            elif k == 5:  # forbidden fold-back
                fx, fy = m0 + 6, h - m0 - 12
                pp["forbidden"] = [[(rat(fx), rat(fy)), (rat(fx + 6), rat(fy)),
                                    (rat(fx + 2), rat(fy)), (rat(fx + 6), rat(fy + 6))]]
            elif k == 6:  # crossed outline variant 2
                pp["outline"] = [(rat(m0), rat(m0)), (rat(w - m0), rat(h - m0)),
                                  (rat(w - m0), rat(m0)), (rat(m0 + 5), rat(h - m0 - 5))]
            else:  # hole repeated vertex (keeps non-zero signed area)
                pp["holes"] = [[(rat(m0 + 6), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6)),
                                (rat(m0 + 12), rat(m0 + 12)), (rat(m0 + 6), rat(m0 + 12))]]
                pp["holes"][0][0] = pp["holes"][0][3]
        emit("NonSimpleOutline", f"NonSimpleOutline_{k:02d}", struct_mutate(p, mut))

    # 6. MoveOutOfBounds (base has no rapids; all mutations target cuts).
    oob_cases = [
        ("to", (10000, 5)), ("to", (-5, 5)), ("to", (5, 10000)),
        ("from", (10000, 5)), ("to", (5, -5)), ("from", (-5, -5)),
        ("from", (10000, 10000)), ("to", (5, 10001)),
    ]
    for k, (end, pt) in enumerate(oob_cases):
        p = base_for("MoveOutOfBounds", rng, k)

        def mut(pp, end=end, pt=pt):
            for i, mv in enumerate(pp["moves"]):
                if mv["kind"] == "cut":
                    mv[end] = (rat(pt[0]), rat(pt[1]))
                    if end == "to" and i + 1 < len(pp["moves"]):
                        pp["moves"][i + 1]["from"] = mv[end]
                    break
        emit("MoveOutOfBounds", f"MoveOutOfBounds_{k:02d}", struct_mutate(p, mut))

    # 7. HoleOutside (base has 2 holes).
    for k in range(8):
        p = base_for("HoleOutside", rng, k)

        def mut(pp, k=k):
            m0 = pp["_meta"]["m"]
            h = pp["_meta"]["h"]
            w = pp["_meta"]["w"]
            if not pp["holes"]:
                pp["holes"] = [[(rat(m0 + 6), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6)),
                                (rat(m0 + 12), rat(m0 + 12)), (rat(m0 + 6), rat(m0 + 12))]]
            if k == 0:  # whole hole left of the outline (simple ring)
                pp["holes"][0] = [(rat(m0 - 3), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6)),
                                   (rat(m0 + 12), rat(m0 + 12)), (rat(m0 - 3), rat(m0 + 12))]
            elif k == 1:  # whole hole above the outline top (simple tall ring)
                pp["holes"][0] = [(rat(m0 + 6), rat(m0 + 6)), (rat(m0 + 12), rat(m0 + 6)),
                                   (rat(m0 + 12), rat(h - m0 + 5)), (rat(m0 + 6), rat(h - m0 + 5))]
            elif k == 2:  # hole edge lying on the outline bottom edge
                pp["holes"][0] = [(rat(m0 + 6), rat(m0)), (rat(m0 + 12), rat(m0)),
                                   (rat(m0 + 12), rat(m0 + 6)), (rat(m0 + 6), rat(m0 + 6))]
            elif k == 3:  # two holes overlapping (base has >= 2)
                if len(pp["holes"]) >= 2:
                    pp["holes"][1][0] = (rat(m0 + 10), rat(m0 + 8))
                    pp["holes"][1][1] = (rat(m0 + 16), rat(m0 + 8))
                    pp["holes"][1][2] = (rat(m0 + 16), rat(m0 + 14))
                    pp["holes"][1][3] = (rat(m0 + 10), rat(m0 + 14))
            elif k == 4:  # hole crossing the outline left edge
                pp["holes"][0] = [(rat(m0 - 2), rat(m0 + 6)), (rat(m0 + 4), rat(m0 + 6)),
                                   (rat(m0 + 4), rat(m0 + 12)), (rat(m0 - 2), rat(m0 + 12))]
            elif k == 5:  # whole hole right of the outline (simple ring)
                pp["holes"][0] = [(rat(m0 + 6), rat(m0 + 6)), (rat(w - m0 + 3), rat(m0 + 6)),
                                   (rat(w - m0 + 3), rat(m0 + 12)), (rat(m0 + 6), rat(m0 + 12))]
            elif k == 6:  # hole crossing the outline top edge
                pp["holes"][0] = [(rat(m0 + 6), rat(h - m0 - 3)), (rat(m0 + 12), rat(h - m0 - 3)),
                                   (rat(m0 + 12), rat(h - m0 + 3)), (rat(m0 + 6), rat(h - m0 + 3))]
            else:  # two holes touching edge-to-edge
                if len(pp["holes"]) >= 2:
                    pp["holes"][1][0] = (rat(m0 + 12), rat(m0 + 6))
                    pp["holes"][1][1] = (rat(m0 + 18), rat(m0 + 6))
                    pp["holes"][1][2] = (rat(m0 + 18), rat(m0 + 12))
                    pp["holes"][1][3] = (rat(m0 + 12), rat(m0 + 12))
        emit("HoleOutside", f"HoleOutside_{k:02d}", struct_mutate(p, mut))

    # 8. Discontinuity.
    for k in range(8):
        p = base_for("Discontinuity", rng, k)

        def mut(pp, k=k):
            i = 1 + (k % max(len(pp["moves"]) - 1, 1))
            fx, fy = pp["moves"][i]["from"]
            pp["moves"][i]["from"] = (fx + 1, fy)
        emit("Discontinuity", f"Discontinuity_{k:02d}", struct_mutate(p, mut))

    # 9. FeedInvalid.
    feed_cases = [rat(0), rat(-1), rat(999999), None, rat(0), rat(5001), rat(-1, 2), rat(100000)]
    for k, feed in enumerate(feed_cases):
        p = base_for("FeedInvalid", rng, k)

        def mut(pp, feed=feed):
            first = True
            for mv in pp["moves"]:
                if mv["kind"] == "cut" and first:
                    if feed is None:
                        mv["feed"] = None
                    else:
                        mv["feed"] = feed
                    first = False
        emit("FeedInvalid", f"FeedInvalid_{k:02d}", struct_mutate(p, mut))

    # 10. DepthInvalid.
    for k in range(8):
        p = base_for("DepthInvalid", rng, k)

        def mut(pp, k=k):
            d = pp["_meta"]["depth"]
            if k == 0:
                pp["moves"][0]["layer"] = rat(d + 1)  # layer > depth
            elif k == 1:
                pp["moves"][0]["layer"] = rat(-1)  # layer < 0
            elif k == 2:
                pp["depth"] = rat(0)  # depth 0
            elif k == 3:
                pp["depth"] = rat(-10)  # depth negative
            elif k == 4:
                pp["moves"][1]["layer"] = rat(d + 5)
            elif k == 5:
                pp["moves"][1]["layer"] = rat(-1, 2)
            elif k == 6:
                pp["moves"][2]["layer"] = rat(d + 7)
            else:
                pp["moves"][2]["layer"] = rat(d + 3)
        emit("DepthInvalid", f"DepthInvalid_{k:02d}", struct_mutate(p, mut))

    # 11. CutOutsideStock (base limits enlarged beyond the stock; all mutations
    # keep moves inside the limits rectangle and fix contiguity).
    for k in range(8):
        p = base_for("CutOutsideStock", rng, k)
        m0 = p["_meta"]["m"]
        w = p["_meta"]["w"]
        h = p["_meta"]["h"]

        def mut(pp, k=k, m0=m0, w=w, h=h):
            if k == 0:  # cut endpoint left of the stock
                pp["moves"][0]["to"] = (rat(-10), rat(m0))
                if len(pp["moves"]) > 1:
                    pp["moves"][1]["from"] = pp["moves"][0]["to"]
            elif k == 1:  # cut endpoint right of the stock
                pp["moves"][0]["to"] = (rat(w + 10), rat(m0))
                if len(pp["moves"]) > 1:
                    pp["moves"][1]["from"] = pp["moves"][0]["to"]
            elif k == 2:  # cut endpoint above the stock
                pp["moves"][1]["to"] = (rat(m0), rat(h + 10))
                if len(pp["moves"]) > 2:
                    pp["moves"][2]["from"] = pp["moves"][1]["to"]
            elif k == 3:  # cut endpoint below the stock
                pp["moves"][2]["to"] = (rat(m0 + 2), rat(-10))
                if len(pp["moves"]) > 3:
                    pp["moves"][3]["from"] = pp["moves"][2]["to"]
            elif k == 4:  # cut from-point left of the stock (chain fixed both ways)
                pp["moves"][0]["to"] = (rat(-10), rat(m0))
                pp["moves"][1]["from"] = (rat(-10), rat(m0))
            elif k == 5:  # long cut crossing the bottom boundary
                pp["moves"][0]["to"] = (rat(m0 + 2), rat(-10))
                if len(pp["moves"]) > 1:
                    pp["moves"][1]["from"] = pp["moves"][0]["to"]
            elif k == 6:  # cut endpoint beyond the top-right corner
                pp["moves"][1]["to"] = (rat(w - 2), rat(h + 10))
                if len(pp["moves"]) > 2:
                    pp["moves"][2]["from"] = pp["moves"][1]["to"]
            else:  # last move endpoint outside (no successor to fix)
                last = len(pp["moves"]) - 1
                pp["moves"][last]["to"] = (rat(w + 5), rat(h + 5))
        emit("CutOutsideStock", f"CutOutsideStock_{k:02d}", struct_mutate(p, mut))

    # 12. CutInForbidden (base has 2 forbidden top-strip and 2 holes bottom-strip).
    for k in range(8):
        p = base_for("CutInForbidden", rng, k)

        def mut(pp, k=k):
            m0 = pp["_meta"]["m"]
            h = pp["_meta"]["h"]
            # forbidden k: x in [m+6, m+12] / [m+20, m+26], y in [h-m-12, h-m-6]
            # holes k:      x in [m+6, m+12] / [m+20, m+26], y in [m+6, m+12]
            def set_cut(i, frm, to):
                pp["moves"][i]["from"] = frm
                pp["moves"][i]["to"] = to
                if i > 0:
                    pp["moves"][i - 1]["to"] = frm
                if i + 1 < len(pp["moves"]):
                    pp["moves"][i + 1]["from"] = to
            if k == 0:  # cut strictly inside forbidden 0
                set_cut(0, (rat(m0 + 7), rat(h - m0 - 11)), (rat(m0 + 11), rat(h - m0 - 7)))
            elif k == 1:  # cut endpoint at forbidden 1 centre
                set_cut(0, (rat(m0 + 2), rat(h - m0 - 9)), (rat(m0 + 23), rat(h - m0 - 9)))
            elif k == 2:  # cut crossing forbidden 0
                set_cut(0, (rat(m0 + 2), rat(h - m0 - 9)), (rat(m0 + 16), rat(h - m0 - 9)))
            elif k == 3:  # cut endpoint inside hole 0
                set_cut(0, (rat(m0 + 2), rat(m0 + 2)), (rat(m0 + 8), rat(m0 + 8)))
            elif k == 4:  # cut crossing hole 1
                set_cut(0, (rat(m0 + 18), rat(m0 + 8)), (rat(m0 + 30), rat(m0 + 8)))
            elif k == 5:  # cut from-point inside forbidden 0
                set_cut(1, (rat(m0 + 9), rat(h - m0 - 9)), (rat(m0 + 11), rat(h - m0 - 7)))
            elif k == 6:  # cut crossing both forbidden regions
                set_cut(0, (rat(m0 + 4), rat(h - m0 - 9)), (rat(m0 + 30), rat(h - m0 - 9)))
            else:  # cut endpoint on hole 0 boundary (touching counts)
                set_cut(0, (rat(m0 + 2), rat(m0 + 2)), (rat(m0 + 6), rat(m0 + 9)))
        emit("CutInForbidden", f"CutInForbidden_{k:02d}", struct_mutate(p, mut))

    # 13. TriggerIndex (base has exactly 1 trigger).
    for k in range(8):
        p = base_for("TriggerIndex", rng, k)

        def mut(pp, k=k):
            pp["triggers"][0]["at_move"] = len(pp["moves"]) + k
        emit("TriggerIndex", f"TriggerIndex_{k:02d}", struct_mutate(p, mut))

    # 14. TriggerLead.
    for k in range(8):
        p = base_for("TriggerLead", rng, k)

        def mut(pp, k=k):
            ml = pp["_meta"]["max_lead"]
            if k % 2 == 0:
                pp["triggers"][0]["lead_ticks"] = -(ml + k + 1)  # too negative
            else:
                pp["triggers"][0]["lead_ticks"] = k + 1  # positive
        emit("TriggerLead", f"TriggerLead_{k:02d}", struct_mutate(p, mut))

    # 15. TriggerDuplicate (base has 2 sorted triggers; duplicate keeps order).
    for k in range(8):
        p = base_for("TriggerDuplicate", rng, k)

        def mut(pp, k=k):
            t0 = copy.deepcopy(pp["triggers"][0])
            t1 = copy.deepcopy(pp["triggers"][1])
            if k % 2 == 0:
                pp["triggers"].insert(1, t0)  # [t0, t0, t1] sorted
            else:
                pp["triggers"].append(copy.deepcopy(t1))  # [t0, t1, t1] sorted
        emit("TriggerDuplicate", f"TriggerDuplicate_{k:02d}", struct_mutate(p, mut))

    return out


# ---------------------------------------------------------------- valid set


def gen_valid(rng: random.Random, n_random: int = 90, n_hundred: int = 10):
    """Yield (pair_id, text, meta). n_hundred pairs have exactly 100 moves
    (25 interior rectangle tours of 4 cuts each; small outline for fast checks)."""
    out = []
    for idx in range(n_random):
        p = build_valid(rng, idx)
        out.append((p["pair_id"], serialize(p), p["_meta"]))
    for j in range(n_hundred):
        p = build_valid(rng, 1000 + j, opts={
            "seg": 1, "no_rapid": True, "outline_tour": False,
            "interior_tours": 25, "n_h": rng.randint(0, 2), "n_f": rng.randint(0, 1),
        })
        out.append((p["pair_id"], serialize(p), p["_meta"]))
    return out


# ---------------------------------------------------------------- checking


def check_fixtures(fix_dir: str, verifier: str, manifest_rows):
    """Run camel-verify over every fixture; compare with the manifest.
    Returns (results dict, disagreements list)."""
    paths = []
    expected = {}
    for row in manifest_rows:
        fid, rel, verdict, code, family = row
        paths.append(rel)
        expected[rel] = (verdict, code)
    proc = subprocess.run(
        [verifier] + [os.path.join(fix_dir, p) for p in paths],
        capture_output=True, text=True,
    )
    disagreements = []
    false_accepts = 0
    false_rejects = 0
    code_mismatches = 0
    digest_mismatches = 0
    checked = 0
    cli_payload = {}
    for line in proc.stdout.splitlines():
        parts = line.split(" ")
        if len(parts) < 3:
            continue
        action, path, payload = parts[0], parts[1], parts[2]
        rel = os.path.relpath(path, fix_dir)
        exp_verdict, exp_code = expected[rel]
        checked += 1
        cli_payload[rel] = payload
        if action == "accept":
            if exp_verdict == "reject":
                false_accepts += 1
                disagreements.append({"file": rel, "issue": "false_accept", "expected": exp_code})
            if rel == "golden.pair" and payload != GOLDEN_DIGEST:
                digest_mismatches += 1
                disagreements.append({"file": rel, "issue": "golden_digest_mismatch"})
        else:
            if exp_verdict == "accept":
                false_rejects += 1
                disagreements.append({"file": rel, "issue": "false_reject", "codes": payload})
            elif payload.split(",")[0] != exp_code:
                code_mismatches += 1
                disagreements.append({
                    "file": rel, "issue": "code_mismatch",
                    "expected": exp_code, "actual": payload.split(",")[0],
                })
    # Cross-language digest agreement: for every accepted fixture, Python
    # hashlib over the independently recomputed prefix must equal BOTH the
    # recorded digest line and the Rust CLI payload.
    digest_ok = 0
    digest_bad = 0
    for row in manifest_rows:
        fid, rel, verdict, code, family = row
        if verdict != "accept":
            continue
        full = os.path.join(fix_dir, rel)
        text = open(full, "r", encoding="ascii").read()
        lines = text.split("\n")[:-1]
        prefix = "".join(l + "\n" for l in lines[:-1])
        py_digest = hashlib.sha256(prefix.encode("ascii")).hexdigest()
        recorded = lines[-1].split(" ")[1]
        cli = cli_payload.get(rel)
        if py_digest == recorded and (cli is None or cli == py_digest):
            digest_ok += 1
        else:
            digest_bad += 1
            disagreements.append({"file": rel, "issue": "python_digest_mismatch"})
    results = {
        "checked": checked,
        "false_accepts": false_accepts,
        "false_rejects": false_rejects,
        "code_mismatches": code_mismatches,
        "digest_mismatches": digest_mismatches,
        "python_digest_ok": digest_ok,
        "python_digest_bad": digest_bad,
        "disagreements": disagreements,
        "verifier_exit": proc.returncode,
    }
    return results, disagreements


# --------------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="camel/fixtures")
    ap.add_argument("--valid", type=int, default=100)
    ap.add_argument("--invalid", type=int, default=120)
    ap.add_argument("--check", action="store_true", default=True)
    ap.add_argument("--no-check", dest="check", action="store_false")
    ap.add_argument("--verifier", default="camel/target/release/camel-verify")
    ap.add_argument("--report", default="camel/results/d1-fixtures-check.json")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    valid = gen_valid(rng, n_random=args.valid - 10, n_hundred=10)
    invalid = gen_invalid(rng)

    os.makedirs(os.path.join(args.out, "valid"), exist_ok=True)
    os.makedirs(os.path.join(args.out, "invalid"), exist_ok=True)

    manifest_rows = []
    # Golden pair first (normative fixture, already present).
    golden_path = os.path.join(args.out, "golden.pair")
    if os.path.exists(golden_path):
        manifest_rows.append(("golden", "golden.pair", "accept", "-", "golden"))
    for fid, text, meta in valid:
        rel = f"valid/{fid}.pair"
        with open(os.path.join(args.out, rel), "w", encoding="ascii") as fh:
            fh.write(text)
        manifest_rows.append((fid, rel, "accept", "-", "valid"))
    for i, (family, code, text) in enumerate(invalid):
        rel = f"invalid/i{i:04d}.pair"
        with open(os.path.join(args.out, rel), "w", encoding="ascii") as fh:
            fh.write(text)
        manifest_rows.append((f"i{i:04d}", rel, "reject", code, family))

    manifest_rows.sort(key=lambda r: r[0])
    with open(os.path.join(args.out, "manifest.tsv"), "w", encoding="ascii") as fh:
        fh.write("fixture_id\tpath\texpected_verdict\texpected_code\tfamily\n")
        for row in manifest_rows:
            fh.write("\t".join(row) + "\n")

    report = {
        "seed": args.seed,
        "valid": len(valid) + (1 if os.path.exists(golden_path) else 0),
        "invalid": len(invalid),
        "invalid_families": {},
        "golden_included": os.path.exists(golden_path),
    }
    for family, code, _text in invalid:
        report["invalid_families"][code] = report["invalid_families"].get(code, 0) + 1

    if args.check:
        if not os.path.exists(args.verifier):
            print(f"verifier not found: {args.verifier}; run cargo build --release first", file=sys.stderr)
            return 2
        results, disagreements = check_fixtures(args.out, args.verifier, manifest_rows)
        report["rust_vs_manifest"] = results
        report["verdict"] = "pass" if (
            results["false_accepts"] == 0 and results["false_rejects"] == 0
            and results["code_mismatches"] == 0 and results["digest_mismatches"] == 0
            and results["python_digest_bad"] == 0
        ) else "fail"
    else:
        report["verdict"] = "unchecked"

    os.makedirs(os.path.dirname(args.report) or ".", exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
        fh.write("\n")
    print(json.dumps({k: v for k, v in report.items() if k != "rust_vs_manifest"}, indent=2))
    if args.check:
        rr = report["rust_vs_manifest"]
        print(f"checked={rr['checked']} false_accepts={rr['false_accepts']} "
              f"false_rejects={rr['false_rejects']} code_mismatches={rr['code_mismatches']} "
              f"digest_mismatches={rr['digest_mismatches']} python_digest_bad={rr['python_digest_bad']}")
        for d in rr["disagreements"][:20]:
            print("DISAGREEMENT:", d)
    return 0 if report["verdict"] in ("pass", "unchecked") else 1


if __name__ == "__main__":
    sys.exit(main())
