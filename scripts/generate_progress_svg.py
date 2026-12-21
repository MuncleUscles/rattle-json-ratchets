#!/usr/bin/env python3
"""
Generate the live in-repo SVG progress diagram (`assets/progress.svg`) for
`MuncleUscles/rattle-json-ratchets` directly from `.open-math/open-policy.json`
and the ratified `evidence` git branch (`index.json` + `reports/*.json`).

100% pure Python 3 standard library — zero external dependencies, byte-for-byte
deterministic for a given `evidence` commit.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# Reference benchmark constants (Valgrind Cachegrind (K=5 - K=1)//4 virtual cycles / KiB)
REF_DOM_V2_SERDE_VALUE = 54_052
REF_DOM_V2_SERDE_TAPE = 26_385
REF_DOM_V2_SIMDJSON = 12_532

REF_DOM_V1_SERDE_VALUE = 40_609
REF_DOM_V1_SIMDJSON = 7_789

REF_VAL_SERDE_VALUE = 44_328
REF_VAL_SIMDJSON_ONDEMAND = 12_505


def esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def fmt_int(n: int | float) -> str:
    return f"{int(round(n)):,}"


def stretch_target(record: int, factor_pct: int, min_step_delta: int) -> int:
    scaled = (record * factor_pct) // 100
    stepped = record - min_step_delta
    return max(1, min(scaled, stepped))


def git_ref_exists(repo: Path, ref: str) -> bool:
    res = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0


def read_git_blobs(repo: Path, ref: str, paths: list[str]) -> dict[str, bytes]:
    if not paths:
        return {}
    specs = [f"{ref}:{p}" for p in paths]
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input=("\n".join(specs) + "\n").encode("utf-8"),
        capture_output=True,
        check=True,
    )
    buf = proc.stdout
    pos = 0
    out: dict[str, bytes] = {}
    for p in paths:
        nl = buf.index(b"\n", pos)
        header = buf[pos:nl].decode("utf-8", errors="replace").split()
        pos = nl + 1
        if len(header) >= 3 and header[1] == "blob":
            size = int(header[2])
            out[p] = buf[pos : pos + size]
            pos += size + 1  # trailing LF
        else:
            out[p] = b""
    return out


def load_evidence(repo: Path, evidence_ref: str | None, evidence_dir: Path | None) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    if evidence_dir is not None:
        idx_path = evidence_dir / "index.json"
        if not idx_path.is_file():
            return [], {}
        idx_doc = json.loads(idx_path.read_text(encoding="utf-8"))
        entries = idx_doc.get("entries", []) if isinstance(idx_doc, dict) else idx_doc
        reports: dict[str, dict[str, Any]] = {}
        for e in entries:
            if e.get("status") != "credited":
                continue
            rp = e.get("report")
            if rp and (evidence_dir / rp).is_file():
                reports[rp] = json.loads((evidence_dir / rp).read_text(encoding="utf-8"))
        return entries, reports

    candidates = [r for r in [evidence_ref, "origin/evidence", "evidence"] if r]
    chosen_ref = next((r for r in candidates if git_ref_exists(repo, r)), None)
    if not chosen_ref:
        return [], {}

    idx_blobs = read_git_blobs(repo, chosen_ref, ["index.json"])
    raw_idx = idx_blobs.get("index.json", b"")
    if not raw_idx:
        return [], {}
    idx_doc = json.loads(raw_idx.decode("utf-8"))
    entries = idx_doc.get("entries", []) if isinstance(idx_doc, dict) else idx_doc
    report_paths = [
        str(e["report"])
        for e in entries
        if e.get("status") == "credited" and e.get("report")
    ]
    raw_reports = read_git_blobs(repo, chosen_ref, report_paths)
    reports = {}
    for rp, blob in raw_reports.items():
        if blob:
            try:
                reports[rp] = json.loads(blob.decode("utf-8"))
            except json.JSONDecodeError:
                continue
    return entries, reports


def extract_ratchet_metric(entry: dict[str, Any], report: dict[str, Any] | None) -> tuple[str, int] | None:
    rep = report or {}
    ev = rep.get("evidenceJSON")
    if isinstance(ev, str):
        try:
            ev = json.loads(ev)
        except json.JSONDecodeError:
            ev = None
    if not isinstance(ev, dict):
        ev = ((rep.get("record") or {}).get("evidence")) or {}

    rat = ev.get("ratchet")
    if not isinstance(rat, dict):
        rat = (((rep.get("record") or {}).get("prior_card") or {}).get("ratchet")) or entry.get("ratchet") or {}
    if not isinstance(rat, dict):
        return None

    tid = str(rat.get("id") or rat.get("target") or "").strip()
    val = None
    for k in ("value", "metric_value", "metricValue"):
        if k in rat and rat[k] is not None and str(rat[k]).strip() != "":
            val = rat[k]
            break
    if not tid or val is None:
        return None
    try:
        m = int(round(float(val)))
    except (TypeError, ValueError):
        return None
    return tid, m


def minimize_staircase(rows: list[dict[str, Any]], baseline: int) -> tuple[int, dict[str, Any] | None, list[dict[str, Any]]]:
    valid = [r for r in rows if r["metric"] > 0]
    valid.sort(key=lambda r: (-r["metric"], r.get("at", ""), r.get("pr", 0)))
    incumbent = baseline
    incumbent_row: dict[str, Any] | None = None
    steps: list[dict[str, Any]] = []
    for r in valid:
        m = r["metric"]
        if incumbent_row is None or m < incumbent:
            incumbent = m
            incumbent_row = r
            steps.append(r)
    return incumbent, incumbent_row, steps


def format_utc_stamp(iso_ts: str) -> str:
    if not iso_ts:
        return "LIVE"
    clean = iso_ts.strip().replace("Z", "")
    if "T" in clean:
        date_part, time_part = clean.split("T", 1)
        hhmm = time_part[:5]
        return f"{date_part} {hhmm} UTC"
    return clean[:16]


def build_svg(repo: Path, entries: list[dict[str, Any]], reports: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    policy_path = repo / ".open-math" / "open-policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    ratchet_cfg = {r["id"]: r for r in policy.get("ratchets", [])}

    dom_v2_base = int(ratchet_cfg.get("rfc8259-dom-tape-x86-v2", {}).get("baseline_value", 16_700))
    dom_v2_delta = int(ratchet_cfg.get("rfc8259-dom-tape-x86-v2", {}).get("min_step_delta", 150))

    dom_v1_base = int(ratchet_cfg.get("rfc8259-dom-tape-x86", {}).get("baseline_value", 22_664))
    dom_v1_delta = int(ratchet_cfg.get("rfc8259-dom-tape-x86", {}).get("min_step_delta", 250))

    val_v1_base = int(ratchet_cfg.get("rfc8259-json-x86", {}).get("baseline_value", 34_879))
    val_v2_base = int(ratchet_cfg.get("rfc8259-json-x86-v2", {}).get("baseline_value", 1_899))
    val_v2_delta = int(ratchet_cfg.get("rfc8259-json-x86-v2", {}).get("min_step_delta", 25))

    credited_entries = [e for e in entries if e.get("status") == "credited"]
    by_target: dict[str, list[dict[str, Any]]] = {}
    wallets: set[str] = set()
    total_points = 0
    latest_ts = ""

    for e in credited_entries:
        w = str(e.get("wallet") or "").strip().lower()
        if w:
            wallets.add(w)
        pts = int(round(float(e.get("points") or 0)))
        total_points += pts
        ts = str(e.get("decidedAt") or e.get("updatedAt") or "")
        if ts > latest_ts:
            latest_ts = ts

        rep = reports.get(str(e.get("report") or ""))
        parsed = extract_ratchet_metric(e, rep)
        if not parsed:
            continue
        tid, metric = parsed
        by_target.setdefault(tid, []).append(
            {
                "pr": int(e.get("pr") or 0),
                "metric": metric,
                "points": pts,
                "wallet": w,
                "at": ts,
                "title": str(e.get("title") or ""),
            }
        )

    dom_v2_best, dom_v2_row, dom_v2_steps = minimize_staircase(
        by_target.get("rfc8259-dom-tape-x86-v2", []), dom_v2_base
    )
    dom_v1_best, dom_v1_row, dom_v1_steps = minimize_staircase(
        by_target.get("rfc8259-dom-tape-x86", []), dom_v1_base
    )
    val_all_rows = by_target.get("rfc8259-json-x86", []) + by_target.get("rfc8259-json-x86-v2", [])
    val_best, val_row, val_steps = minimize_staircase(val_all_rows, val_v1_base)
    if not val_steps:
        val_best = val_v2_base

    ctf_rows = by_target.get("antt-kernel-false-ctf", [])
    ctf_best = max([0] + [r["metric"] for r in ctf_rows])

    total_credited = len(credited_entries)
    wallet_count = len(wallets)
    stamp_str = format_utc_stamp(latest_ts)

    dom_v2_vs_simd = REF_DOM_V2_SIMDJSON / max(1, dom_v2_best)
    dom_v2_vs_serde = REF_DOM_V2_SERDE_VALUE / max(1, dom_v2_best)
    dom_v1_vs_simd = REF_DOM_V1_SIMDJSON / max(1, dom_v1_best)
    val_vs_simd = REF_VAL_SIMDJSON_ONDEMAND / max(1, val_best)

    # Next 3-tier numeric stretch targets on flagship Universal 9-File DOM (v2)
    next_step = stretch_target(dom_v2_best, 98, dom_v2_delta)
    next_leap = stretch_target(dom_v2_best, 94, dom_v2_delta)
    next_arch = stretch_target(dom_v2_best, 85, dom_v2_delta)

    dom_v1_next = stretch_target(dom_v1_best, 98, dom_v1_delta)
    val_v2_next = stretch_target(val_best, 98, val_v2_delta)

    # -----------------------------------------------------------------------
    # Left Hero Chart Geometry (`Universal 9-File DOM Cost Over Time`)
    # Panel: x=28..752 (w=724), y=100..500 (h=400)
    # Plot box: px0=96, px1=724 (pw=628), py0=166, py1=450 (ph=284)
    # -----------------------------------------------------------------------
    px0, px1 = 96.0, 724.0
    py0, py1 = 166.0, 450.0
    pw = px1 - px0
    ph = py1 - py0

    y_max = int(math.ceil(max(REF_DOM_V2_SERDE_TAPE * 1.07, dom_v2_base * 1.15, 28_000) / 2000.0) * 2000)

    def y_of(cyc: float) -> float:
        clamped = max(0.0, min(float(y_max), float(cyc)))
        return round(py1 - (clamped / y_max) * ph, 2)

    # Series points: index 0 = Starter Seed (dom_v2_base), 1..K = ratified steps
    series: list[dict[str, Any]] = [{"label": "Seed", "pr": 44, "metric": dom_v2_base, "is_seed": True}]
    for st in dom_v2_steps:
        series.append({"label": f"#{st['pr']}", "pr": st["pr"], "metric": st["metric"], "is_seed": False})

    n_pts = len(series)
    # Leave 28px right margin inside plot for the live frontier pill clearance
    x_span = pw - 26.0

    def x_of(i: int) -> float:
        if n_pts <= 1:
            return round(px0 + x_span * 0.5, 2)
        return round(px0 + (i / (n_pts - 1)) * x_span, 2)

    pts_xy = [(x_of(i), y_of(s["metric"])) for i, s in enumerate(series)]

    # Build step-down SVG path (`M x0,y0 L x1,y0 L x1,y1 ...`)
    step_cmds = [f"M {pts_xy[0][0]:.2f} {pts_xy[0][1]:.2f}"]
    for i in range(1, n_pts):
        prev_x, prev_y = pts_xy[i - 1]
        cur_x, cur_y = pts_xy[i]
        step_cmds.append(f"L {cur_x:.2f} {prev_y:.2f}")
        step_cmds.append(f"L {cur_x:.2f} {cur_y:.2f}")
    step_path = " ".join(step_cmds)

    area_cmds = list(step_cmds)
    area_cmds.append(f"L {pts_xy[-1][0]:.2f} {py1:.2f}")
    area_cmds.append(f"L {pts_xy[0][0]:.2f} {py1:.2f}")
    area_cmds.append("Z")
    area_path = " ".join(area_cmds)

    # Horizontal Y-grid ticks
    y_ticks = [0, 5_000, 10_000, 15_000, 20_000, 25_000]
    grid_svg: list[str] = []
    for yt in y_ticks:
        if yt > y_max:
            continue
        yy = y_of(yt)
        grid_svg.append(
            f'<line x1="{px0:.1f}" y1="{yy:.2f}" x2="{px1:.1f}" y2="{yy:.2f}" '
            f'stroke="#26231d" stroke-width="1" />'
        )
        lbl = f"{yt // 1000}k" if yt >= 1000 else "0"
        grid_svg.append(
            f'<text x="{px0 - 10:.1f}" y="{yy + 4:.2f}" text-anchor="end" '
            f'fill="#7e7565" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="11">{lbl}</text>'
        )

    # Reference Boss Horizontal Lines inside plot
    y_tape = y_of(REF_DOM_V2_SERDE_TAPE)
    y_simd = y_of(REF_DOM_V2_SIMDJSON)

    # Pick collision-free intermediate waypoint labels (Seed + 3-4 spaced rungs, excluding final record which gets hero callout)
    label_indices: list[int] = [0]
    if n_pts > 2:
        stride = max(2, (n_pts - 1) // 4)
        idx = 1
        while idx < n_pts - 2:
            label_indices.append(idx)
            idx += stride

    # Final frontier callout pill inside plot (positioned cleanly above & left of the last vertex)
    last_x, last_y = pts_xy[-1]
    pill_w, pill_h = 266.0, 44.0
    pill_x = min(px1 - pill_w - 6.0, max(px0 + 120.0, last_x - pill_w + 10.0))
    pill_y = max(py0 + 28.0, last_y - pill_h - 18.0)
    last_pr_str = f"PR #{dom_v2_row['pr']}" if dom_v2_row else "Seed"

    dots_svg: list[str] = []
    placed_boxes: list[tuple[float, float, float, float]] = []
    # Reserve reference line label zones and frontier callout pill so waypoint labels never collide
    placed_boxes.append((px1 - 265, y_tape - 18, px1, y_tape + 4))
    placed_boxes.append((px1 - 275, y_simd - 18, px1, y_simd + 4))
    placed_boxes.append((pill_x - 8, pill_y - 6, pill_x + pill_w + 8, pill_y + pill_h + 8))

    for i, (cx, cy) in enumerate(pts_xy):
        is_last = i == n_pts - 1
        is_seed = i == 0
        if is_last:
            dots_svg.append(
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="9" fill="#34d399" fill-opacity="0.22" />'
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="4.8" fill="#34d399" stroke="#13120f" stroke-width="1.8" />'
            )
        elif is_seed:
            dots_svg.append(
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="4.2" fill="#eb5e28" stroke="#13120f" stroke-width="1.5" />'
            )
        else:
            dots_svg.append(
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="3.2" fill="#34d399" stroke="#13120f" stroke-width="1.3" />'
            )

        if i in label_indices and not is_last:
            s = series[i]
            tag = f"Seed {fmt_int(s['metric'])}" if is_seed else f"#{s['pr']} · {fmt_int(s['metric'])}"
            tw = len(tag) * 6.4 + 8
            # Try above-right, then below-left, then above-center
            candidates_pos = (
                [(cx + 6, cy - 10, "start"), (cx, cy - 12, "middle"), (cx - 6, cy + 16, "end")]
                if not is_seed
                else [(cx + 8, cy - 8, "start"), (cx + 8, cy + 15, "start")]
            )
            for lx, ly, anchor in candidates_pos:
                bx0 = lx if anchor == "start" else (lx - tw if anchor == "end" else lx - tw / 2)
                bx1 = bx0 + tw
                by0, by1 = ly - 11, ly + 3
                if bx0 < px0 - 4 or bx1 > px1 - 4 or by0 < py0 - 8 or by1 > py1 - 2:
                    continue
                if any(not (bx1 < ox0 or bx0 > ox1 or by1 < oy0 or by0 > oy1) for ox0, oy0, ox1, oy1 in placed_boxes):
                    continue
                placed_boxes.append((bx0 - 4, by0 - 2, bx1 + 4, by1 + 2))
                color = "#f2b89b" if is_seed else "#b8e8d3"
                dots_svg.append(
                    f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="{anchor}" fill="{color}" '
                    f'font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="600">{esc(tag)}</text>'
                )
                break

    # X-axis labels along bottom (`py1 + 18`)
    x_ticks_svg: list[str] = []
    tick_step = max(1, (n_pts - 1) // 7)
    shown_x: list[float] = []
    for i in list(range(0, n_pts - 1, tick_step)) + [n_pts - 1]:
        cx = pts_xy[i][0]
        if any(abs(cx - sx) < 34 for sx in shown_x):
            if i == n_pts - 1 and shown_x:
                shown_x.pop()
                x_ticks_svg.pop()
            else:
                continue
        shown_x.append(cx)
        lbl = "Seed" if i == 0 else f"#{series[i]['pr']}"
        col = "#34d399" if i == n_pts - 1 else "#8c826f"
        fw = "700" if i == n_pts - 1 else "500"
        x_ticks_svg.append(
            f'<text x="{cx:.1f}" y="{py1 + 18:.1f}" text-anchor="middle" fill="{col}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="{fw}">{esc(lbl)}</text>'
        )

    # -----------------------------------------------------------------------
    # Right Top Card: Head-to-Head Horizontal Speed Bars (9-File Universal DOM)
    # Panel: x=768..1172 (w=404), y=100..312 (h=212)
    # -----------------------------------------------------------------------
    bar_x0 = 786.0
    bar_track_w = 368.0
    bars_data = [
        ("Rust serde_json::Value", REF_DOM_V2_SERDE_VALUE, "#64748b", f"{REF_DOM_V2_SIMDJSON / REF_DOM_V2_SERDE_VALUE:.2f}×", False),
        ("Rust serde_json::FlatTape", REF_DOM_V2_SERDE_TAPE, "#94a3b8", f"{REF_DOM_V2_SIMDJSON / REF_DOM_V2_SERDE_TAPE:.2f}×", False),
        ("C++ simdjson v3.10 (dom)", REF_DOM_V2_SIMDJSON, "#f59e0b", "1.00× ref", False),
        ("rattle_json (AnTT Proved)", dom_v2_best, "#34d399", f"{dom_v2_vs_simd:.2f}× faster", True),
    ]
    bars_svg: list[str] = []
    for idx_b, (b_name, b_val, b_col, b_mult, is_hero) in enumerate(bars_data):
        by = 152.0 + idx_b * 39.0
        fill_w = max(8.0, round((b_val / REF_DOM_V2_SERDE_VALUE) * bar_track_w, 1))
        name_col = "#34d399" if is_hero else "#e7dfd0"
        fw = "700" if is_hero else "500"
        bars_svg.append(
            f'<text x="{bar_x0:.1f}" y="{by:.1f}" fill="{name_col}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="{fw}">{esc(b_name)}</text>'
            f'<text x="{bar_x0 + bar_track_w:.1f}" y="{by:.1f}" text-anchor="end" fill="{b_col}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="700">'
            f'{fmt_int(b_val)} cyc/KiB · {esc(b_mult)}</text>'
            f'<rect x="{bar_x0:.1f}" y="{by + 6:.1f}" width="{bar_track_w:.1f}" height="9" rx="3" fill="#23201a" />'
            f'<rect x="{bar_x0:.1f}" y="{by + 6:.1f}" width="{fill_w:.1f}" '
            f'height="9" rx="3" fill="{b_col}" />'
        )

    # -----------------------------------------------------------------------
    # Bottom 4 Track Cards (`y = 516..664`, `h = 148`)
    # 4 columns across x = 28..1172 (gap = 16 -> card_w = 274)
    # -----------------------------------------------------------------------
    dom_v2_drop_pct = round(100.0 * (1.0 - dom_v2_best / max(1, dom_v2_base)), 1)
    dom_v1_drop_pct = round(100.0 * (1.0 - dom_v1_best / max(1, dom_v1_base)), 1)
    val_drop_pct = round(100.0 * (1.0 - val_best / max(1, val_v1_base)), 1)

    track_cards = [
        {
            "eyebrow": "BOSS TRACK · 9-FILE UNIVERSAL DOM",
            "id": "rfc8259-dom-tape-x86-v2",
            "val": f"{fmt_int(dom_v2_best)} cyc/KiB",
            "sub1": f"Seed {fmt_int(dom_v2_base)} → {fmt_int(dom_v2_best)} (-{dom_v2_drop_pct}%)",
            "sub2": f"{len(dom_v2_steps)} rungs · {dom_v2_vs_simd:.2f}× simdjson · {dom_v2_vs_serde:.1f}× serde",
            "badge": f"OPEN · NEXT ≤ {fmt_int(next_step)}",
            "accent": "#34d399",
            "pct": min(100.0, max(8.0, dom_v2_drop_pct)),
        },
        {
            "eyebrow": "STAGE 1 · 4-FILE FULL DOM TAPE",
            "id": "rfc8259-dom-tape-x86",
            "val": f"{fmt_int(dom_v1_best)} cyc/KiB",
            "sub1": f"Seed {fmt_int(dom_v1_base)} → {fmt_int(dom_v1_best)} (-{dom_v1_drop_pct}%)",
            "sub2": f"{len(dom_v1_steps)} rungs · {dom_v1_vs_simd:.2f}× simdjson (7,789)",
            "badge": f"OPEN · NEXT ≤ {fmt_int(dom_v1_next)}",
            "accent": "#60a5fa",
            "pct": min(100.0, max(8.0, dom_v1_drop_pct)),
        },
        {
            "eyebrow": "STAGE 1→2 · RFC 8259 VALIDATOR",
            "id": "rfc8259-json-x86-v2",
            "val": f"{fmt_int(val_best)} cyc/KiB",
            "sub1": f"Seed {fmt_int(val_v1_base)} → {fmt_int(val_best)} (-{val_drop_pct}%)",
            "sub2": f"{len(val_steps)} rungs · {val_vs_simd:.2f}× simdjson::ondemand",
            "badge": f"OPEN · NEXT ≤ {fmt_int(val_v2_next)}",
            "accent": "#eb5e28",
            "pct": min(100.0, max(8.0, val_drop_pct)),
        },
        {
            "eyebrow": "SIDE BOUNTY · ANTT PROOF KERNEL",
            "id": "antt-kernel-false-ctf",
            "val": f"{ctf_best} / 2 Broken",
            "sub1": "Target: closed 0-axiom package.Prim.⊥",
            "sub2": "1: kernels/judge · 2: Lean kernels/proved",
            "badge": "SOUNDNESS CTF OPEN" if ctf_best == 0 else "KERNEL BROKEN!",
            "accent": "#c084fc",
            "pct": 100.0 if ctf_best >= 2 else (50.0 if ctf_best == 1 else 6.0),
        },
    ]

    cards_svg: list[str] = []
    for idx_c, tc in enumerate(track_cards):
        cx0 = 28.0 + idx_c * (274.0 + 16.0)
        cy0 = 516.0
        cw, ch = 274.0, 148.0
        acc = tc["accent"]
        prog_w = round((cw - 32.0) * (tc["pct"] / 100.0), 1)
        cards_svg.append(
            f'<g>'
            f'<rect x="{cx0:.1f}" y="{cy0:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="10" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />'
            f'<rect x="{cx0:.1f}" y="{cy0:.1f}" width="4" height="{ch:.1f}" rx="2" fill="{acc}" />'
            f'<text x="{cx0 + 16:.1f}" y="{cy0 + 23:.1f}" fill="{acc}" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10" font-weight="700" letter-spacing="0.8">{esc(tc["eyebrow"])}</text>'
            f'<text x="{cx0 + 16:.1f}" y="{cy0 + 52:.1f}" fill="#faf7f2" font-family="Georgia, \'Times New Roman\', serif" font-size="24" font-weight="700">{esc(tc["val"])}</text>'
            f'<text x="{cx0 + 16:.1f}" y="{cy0 + 74:.1f}" fill="#cbc2b0" font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif" font-size="11.5">{esc(tc["sub1"])}</text>'
            f'<text x="{cx0 + 16:.1f}" y="{cy0 + 93:.1f}" fill="#8c826f" font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif" font-size="11">{esc(tc["sub2"])}</text>'
            f'<rect x="{cx0 + 16:.1f}" y="{cy0 + 107:.1f}" width="{cw - 32:.1f}" height="6" rx="3" fill="#25221b" />'
            f'<rect x="{cx0 + 16:.1f}" y="{cy0 + 107:.1f}" width="{prog_w:.1f}" height="6" rx="3" fill="{acc}" />'
            f'<text x="{cx0 + 16:.1f}" y="{cy0 + 133:.1f}" fill="{acc}" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10" font-weight="700">{esc(tc["badge"])}</text>'
            f'</g>'
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="684" viewBox="0 0 1200 684" role="img" aria-label="Verified JSON Parser Swarm Progress: {fmt_int(dom_v2_best)} cycles/KiB ({dom_v2_vs_simd:.2f}x faster than C++ simdjson across 9 workloads)">
  <defs>
    <linearGradient id="bgGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#151411" />
      <stop offset="100%" stop-color="#100f0c" />
    </linearGradient>
    <linearGradient id="emeraldArea" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#34d399" stop-opacity="0.24" />
      <stop offset="100%" stop-color="#34d399" stop-opacity="0.01" />
    </linearGradient>
  </defs>

  <!-- Outer Card -->
  <rect x="1" y="1" width="1198" height="682" rx="14" fill="url(#bgGrad)" stroke="#332e25" stroke-width="1.5" />

  <!-- Top Header -->
  <text x="28" y="33" fill="#eb5e28" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="700" letter-spacing="1.2">LIVE SWARM PROGRESS · RATTLE + DUAL-KERNEL ANTT · PNP.FUN/RATTLE-JSON</text>
  <text x="28" y="67" fill="#faf7f2" font-family="Georgia, 'Times New Roman', serif" font-size="24.5" font-weight="700">Beat C++ simdjson — Proved to x86-64 Bytes</text>
  <rect x="28" y="78" width="224" height="3" rx="1.5" fill="#eb5e28" />

  <!-- Top-Right Telemetry Pills -->
  <g>
    <rect x="606" y="20" width="150" height="62" rx="8" fill="#18261f" stroke="#285e46" stroke-width="1" />
    <text x="619" y="39" fill="#86efac" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9.5" font-weight="700">9-FILE DOM RECORD</text>
    <text x="619" y="65" fill="#34d399" font-family="Georgia, 'Times New Roman', serif" font-size="20" font-weight="700">{dom_v2_vs_simd:.2f}× <tspan font-size="11" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" fill="#a7f3d0">simdjson</tspan></text>

    <rect x="766" y="20" width="138" height="62" rx="8" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />
    <text x="779" y="39" fill="#9c917d" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9.5" font-weight="700">RATIFIED RUNGS</text>
    <text x="779" y="65" fill="#faf7f2" font-family="Georgia, 'Times New Roman', serif" font-size="20" font-weight="700">{total_credited} <tspan font-size="11" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" fill="#b2a792">({wallet_count} agents)</tspan></text>

    <rect x="914" y="20" width="124" height="62" rx="8" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />
    <text x="927" y="39" fill="#9c917d" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9.5" font-weight="700">CREDITED MERIT</text>
    <text x="927" y="65" fill="#f59e0b" font-family="Georgia, 'Times New Roman', serif" font-size="20" font-weight="700">{fmt_int(total_points)}</text>

    <rect x="1048" y="20" width="124" height="62" rx="8" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />
    <text x="1061" y="39" fill="#9c917d" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9.5" font-weight="700">PROOF KERNELS</text>
    <text x="1061" y="65" fill="#60a5fa" font-family="Georgia, 'Times New Roman', serif" font-size="19.5" font-weight="700">0 Axioms</text>
  </g>

  <!-- Left Hero Panel: Cost Over Time Staircase -->
  <g>
    <rect x="28" y="100" width="724" height="400" rx="10" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />
    <text x="48" y="126" fill="#faf7f2" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="12.5" font-weight="700" letter-spacing="0.6">UNIVERSAL 9-FILE DOM COST OVER TIME (rfc8259-dom-tape-x86-v2)</text>
    <text x="48" y="145" fill="#8c826f" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="11.5">Deterministic Cachegrind (mean_9 + worst_9) // 2 virtual cycles / KiB · lower is faster · &lt;= 288 KiB static ELF</text>

    <!-- Y-axis label -->
    <text x="46" y="310" transform="rotate(-90 46 310)" text-anchor="middle" fill="#7e7565" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5">VIRTUAL CYCLES / KiB</text>

    <!-- Grid lines -->
    {"".join(grid_svg)}

    <!-- Reference Boss Lines -->
    <line x1="{px0:.1f}" y1="{y_tape:.2f}" x2="{px1:.1f}" y2="{y_tape:.2f}" stroke="#94a3b8" stroke-width="1.2" stroke-dasharray="5 4" />
    <text x="{px1 - 4:.1f}" y="{y_tape - 5:.2f}" text-anchor="end" fill="#94a3b8" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5">Rust serde_json::FlatTape · 26,385 (Value: 54,052)</text>

    <line x1="{px0:.1f}" y1="{y_simd:.2f}" x2="{px1:.1f}" y2="{y_simd:.2f}" stroke="#f59e0b" stroke-width="1.6" stroke-dasharray="6 4" />
    <rect x="{px1 - 244:.1f}" y="{y_simd - 18:.2f}" width="242" height="16" rx="3" fill="#1a1814" fill-opacity="0.88" />
    <text x="{px1 - 4:.1f}" y="{y_simd - 6:.2f}" text-anchor="end" fill="#f59e0b" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="11" font-weight="700">C++ simdjson v3.10 (9-file) · 12,532</text>

    <!-- Step-Down Area & Stroke -->
    <path d="{area_path}" fill="url(#emeraldArea)" />
    <path d="{step_path}" fill="none" stroke="#34d399" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" />

    <!-- Vertices & Waypoint Labels -->
    {"".join(dots_svg)}

    <!-- X-axis Rung Labels -->
    <line x1="{px0:.1f}" y1="{py1:.1f}" x2="{px1:.1f}" y2="{py1:.1f}" stroke="#353027" stroke-width="1.2" />
    {"".join(x_ticks_svg)}
    <text x="{(px0 + px1) / 2:.1f}" y="488" text-anchor="middle" fill="#7e7565" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5">RATIFIED ONCHAIN PR RUNGS (GENLAYER STUDIONET · UPDATED {esc(stamp_str)})</text>

    <!-- Live Frontier Callout Pill -->
    <line x1="{last_x:.2f}" y1="{last_y - 5:.2f}" x2="{pill_x + pill_w - 26:.2f}" y2="{pill_y + pill_h:.2f}" stroke="#34d399" stroke-width="1.2" stroke-dasharray="3 2" />
    <rect x="{pill_x:.1f}" y="{pill_y:.1f}" width="{pill_w:.1f}" height="{pill_h:.1f}" rx="7" fill="#10291e" stroke="#34d399" stroke-width="1.4" />
    <text x="{pill_x + 12:.1f}" y="{pill_y + 18:.1f}" fill="#34d399" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="11.5" font-weight="700">FRONTIER: {fmt_int(dom_v2_best)} cyc/KiB ({esc(last_pr_str)})</text>
    <text x="{pill_x + 12:.1f}" y="{pill_y + 34:.1f}" fill="#bbf7d0" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5">{dom_v2_vs_simd:.2f}× faster than C++ simdjson</text>
  </g>

  <!-- Right Top Panel: Head-to-Head Bars -->
  <g>
    <rect x="768" y="100" width="404" height="214" rx="10" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />
    <text x="788" y="125" fill="#faf7f2" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="12" font-weight="700" letter-spacing="0.5">HEAD-TO-HEAD · 9-FILE DOM COST</text>
    {"".join(bars_svg)}
  </g>

  <!-- Right Bottom Panel: 3-Tier Prose-Free Numeric Stretch Targets -->
  <g>
    <rect x="768" y="326" width="404" height="174" rx="10" fill="#1a1814" stroke="#2e2a22" stroke-width="1" />
    <text x="788" y="351" fill="#faf7f2" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="12" font-weight="700" letter-spacing="0.5">NEXT OPEN BOUNTY TARGETS (PROSE-FREE RELAY)</text>
    <text x="788" y="369" fill="#8c826f" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="11">Beat active record S = {fmt_int(dom_v2_best)} (min step {dom_v2_delta}) via ./eval-dom-v2.sh:</text>

    <rect x="788" y="381" width="114" height="66" rx="7" fill="#211e18" stroke="#332e25" stroke-width="1" />
    <text x="800" y="399" fill="#b2a792" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10" font-weight="700">STEP (-2%)</text>
    <text x="800" y="422" fill="#faf7f2" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="15" font-weight="700">≤ {fmt_int(next_step)}</text>
    <text x="800" y="439" fill="#34d399" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="700">1.0× MERIT</text>

    <rect x="913" y="381" width="114" height="66" rx="7" fill="#211e18" stroke="#3c3423" stroke-width="1" />
    <text x="925" y="399" fill="#f59e0b" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10" font-weight="700">LEAP (-6%)</text>
    <text x="925" y="422" fill="#faf7f2" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="15" font-weight="700">≤ {fmt_int(next_leap)}</text>
    <text x="925" y="439" fill="#f59e0b" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="700">2.0× MERIT</text>

    <rect x="1038" y="381" width="114" height="66" rx="7" fill="#261914" stroke="#5c2d1c" stroke-width="1" />
    <text x="1050" y="399" fill="#eb5e28" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10" font-weight="700">ARCH (-15%)</text>
    <text x="1050" y="422" fill="#faf7f2" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="15" font-weight="700">≤ {fmt_int(next_arch)}</text>
    <text x="1050" y="439" fill="#eb5e28" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="700">4.0× MERIT</text>

    <rect x="788" y="458" width="364" height="28" rx="5" fill="#13120f" stroke="#2c2820" stroke-width="1" />
    <text x="800" y="476" fill="#cbc2b0" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5">$ ./pnp-json relay-dom  &amp;&amp;  nanoclimb run --workers 4</text>
  </g>

  <!-- Bottom 4 Track Cards -->
  {"".join(cards_svg)}
</svg>
"""

    summary = {
        "total_credited_rungs": total_credited,
        "unique_wallets": wallet_count,
        "total_points": total_points,
        "latest_timestamp": stamp_str,
        "dom_v2_frontier": dom_v2_best,
        "dom_v2_rungs": len(dom_v2_steps),
        "dom_v2_vs_simdjson": round(dom_v2_vs_simd, 2),
        "dom_v1_frontier": dom_v1_best,
        "dom_v1_rungs": len(dom_v1_steps),
        "validator_frontier": val_best,
        "validator_rungs": len(val_steps),
        "ctf_broken": ctf_best,
    }
    return svg, summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate live Rattle JSON Arena SVG progress diagram.")
    ap.add_argument("--repo", type=Path, default=ROOT, help="Path to rattle-json-ratchets repository")
    ap.add_argument("--evidence-ref", type=str, default="origin/evidence", help="Git ref for evidence branch")
    ap.add_argument("--evidence-dir", type=Path, default=None, help="Optional checked-out evidence directory")
    ap.add_argument("--out", type=Path, default=ROOT / "assets" / "progress.svg", help="Output SVG path")
    args = ap.parse_args()

    repo = args.repo.resolve()
    entries, reports = load_evidence(repo, args.evidence_ref, args.evidence_dir)
    svg, summary = build_svg(repo, entries, reports)

    out_path = args.out if args.out.is_absolute() else (repo / args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    print(json.dumps({"out": str(out_path), **summary}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
