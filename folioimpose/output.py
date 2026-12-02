"""Preflight and deterministic two-sided PostScript production packages."""

from dataclasses import asdict, dataclass
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .imposition import (
    is_complete_spread, placement_record, reading_order, spread_issues, spread_sides, trim_fits,
)
from .job import atomic_write
from .proofs import fingerprint
from .spread import master_from_pages


@dataclass(frozen=True)
class Finding:
    signature: int
    message: str


def preflight(job):
    issues = []
    for signature in job.layout:
        if job.approval_for(signature) is None:
            issues.append(Finding(signature.number, "Current layout needs a signed proof"))
        for message in spread_issues(signature):
            issues.append(Finding(signature.number, message))
        for sheet in signature.sheets:
            for side in ("front", "back"):
                for placement in getattr(sheet, side):
                    if not trim_fits(placement, signature.stock):
                        page = placement.slot.number
                        issues.append(Finding(signature.number, f"Sheet {sheet.number} {side} {placement.panel}: page {page} trim exceeds the printable panel"))
    return tuple(issues)


def ps_string(value):
    escaped = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"({escaped})"


def render_panel(placement, sheet_height):
    rect = placement.trim
    if rect is None:
        return []
    page = placement.slot.page
    bottom = sheet_height - rect.y - rect.height
    w, h = rect.width, rect.height
    inset = min(w, h) * 0.08
    return [
        "gsave", f"{rect.x:g} {bottom:g} translate",
        *([f"{w:g} {h:g} translate 180 rotate"] if placement.rotation else []),
        f"0 0 {w} {h} rectclip",
        "0.96 setgray", f"0 0 {w} {h} rectfill",
        "0.22 0.38 0.32 setrgbcolor", f"0 {h * 0.82:g} {w} {h * 0.18:g} rectfill",
        "1 setgray", f"/Helvetica-Bold findfont {min(w, h) * 0.065:g} scalefont setfont",
        f"{inset:g} {h * 0.89:g} moveto {ps_string(page.title)} show",
        "0 setgray", f"/Helvetica findfont {min(w, h) * 0.041:g} scalefont setfont",
        *[f"{inset:g} {h * (0.73 - idx * 0.063):g} moveto {ps_string(line)} show"
          for idx, line in enumerate(page.lines)],
        f"{inset:g} {inset:g} moveto {ps_string(str(placement.slot.number))} show",
        "grestore",
        f"0 setgray 0.18 setlinewidth {rect.x:g} {bottom:g} {w} {h} rectstroke",
    ]


def _rect_path(x, y, width, height):
    return [
        f"{x:g} {y:g} moveto", f"{x + width:g} {y:g} lineto",
        f"{x + width:g} {y + height:g} lineto", f"{x:g} {y + height:g} lineto",
        "closepath",
    ]


def _draw_artwork(x, y, width, height, title, lines, page_number):
    inset = min(width, height) * 0.08
    return [
        "gsave", *_rect_path(x, y, width, height), "clip",
        "0.96 setgray", f"{x:g} {y:g} {width:g} {height:g} rectfill",
        "0.22 0.38 0.32 setrgbcolor",
        f"{x:g} {y + height * 0.82:g} {width:g} {height * 0.18:g} rectfill",
        "1 setgray", f"/Helvetica-Bold findfont {min(width, height) * 0.065:g} scalefont setfont",
        f"{x + inset:g} {y + height * 0.89:g} moveto {ps_string(title)} show",
        "0 setgray", f"/Helvetica findfont {min(width, height) * 0.041:g} scalefont setfont",
        *[f"{x + inset:g} {y + height * (0.73 - idx * 0.063):g} moveto {ps_string(line)} show"
          for idx, line in enumerate(lines)],
        f"{x + inset:g} {y + inset:g} moveto {ps_string(str(page_number))} show",
        "grestore",
        f"0 setgray 0.18 setlinewidth {x:g} {y:g} {width:g} {height:g} rectstroke",
    ]


def render_spread_side(placements, stock):
    """Render one inking master continuously across the fold as a single image."""
    ordered = reading_order(placements)
    left_placement, right_placement = ordered
    left_rect, right_rect = left_placement.trim, right_placement.trim
    left_page, right_page = left_placement.slot.page, right_placement.slot.page
    rotation = placements[0].rotation
    fold = stock.width / 2
    master = master_from_pages((left_page, right_page), left_page.spread.spread_id)
    x0, y0 = left_rect.x, left_rect.y
    bottom = stock.height - y0 - left_rect.height
    lines = ["gsave"]
    if rotation == 180:
        # Short turnover: the whole reverse master turns together, keeping the
        # fold seam and both halves aligned for the press operator's check.
        lines.append(f"{stock.width / 2:g} {stock.height / 2:g} translate 180 rotate")
        lines.append(f"{-stock.width / 2:g} {-stock.height / 2:g} translate")
    lines.extend(_draw_artwork(
        x0, bottom, left_rect.width, left_rect.height,
        left_page.title, left_page.lines, left_placement.slot.number,
    ))
    right_bottom = stock.height - right_rect.y - right_rect.height
    lines.extend(_draw_artwork(
        right_rect.x, right_bottom, right_rect.width, right_rect.height,
        right_page.title, right_page.lines, right_placement.slot.number,
    ))
    fold_bottom = stock.height - (y0 + left_rect.height)
    lines.extend([
        "0 setgray 0.3 setlinewidth",
        f"{fold:g} {fold_bottom - 4:g} moveto {fold:g} {fold_bottom + left_rect.height + 4:g} lineto stroke",
        "0.6 setgray 0.4 setlinewidth",
        f"{fold - 3:g} {bottom + left_rect.height / 2:g} moveto "
        f"{fold + 3:g} {bottom + left_rect.height / 2:g} lineto stroke",
        f"/Helvetica findfont 7 scalefont setfont 0 setgray",
        f"{fold - 32:g} {fold_bottom - 10:g} moveto "
        f"{ps_string(f'fold seam {master.id} {master.revision}')} show",
        "grestore",
    ])
    return lines


def postscript(layout):
    sheet_count = sum(len(signature.sheets) for signature in layout)
    lines = ["%!PS-Adobe-3.0", "%%Creator: FolioImpose", f"%%Pages: {sheet_count * 2}", "%%EndComments"]
    ordinal = 0
    for signature in layout:
        stock = signature.stock
        bound = {
            (sheet.number, side): placements
            for sheet, side, placements in spread_sides(signature)
            if is_complete_spread(placements)
        }
        for sheet in signature.sheets:
            for side in ("front", "back"):
                ordinal += 1
                points = 72 / 25.4
                lines.extend([
                    f"%%Page: S{signature.number}-{sheet.number}-{side} {ordinal}",
                    f"<< /PageSize [{stock.width * points:.6f} {stock.height * points:.6f}] >> setpagedevice",
                    "gsave", f"{points:.12f} dup scale",
                ])
                placements = getattr(sheet, side)
                if (sheet.number, side) in bound:
                    lines.extend(render_spread_side(placements, stock))
                else:
                    for placement in placements:
                        lines.extend(render_panel(placement, stock.height))
                lines.extend(["grestore", "showpage"])
    return ("\n".join([*lines, "%%EOF"]) + "\n").encode("ascii")


def manifest(job):
    signatures = []
    for signature in job.layout:
        approval = job.approval_for(signature)
        bound = {
            (sheet.number, side): placements
            for sheet, side, placements in spread_sides(signature)
            if is_complete_spread(placements)
        }
        sheet_records = []
        for sheet in signature.sheets:
            record = {"number": sheet.number}
            for side in ("front", "back"):
                record[side] = [placement_record(p) for p in getattr(sheet, side)]
                placements = bound.get((sheet.number, side))
                if placements is not None:
                    ordered = reading_order(placements)
                    master = master_from_pages(
                        tuple(p.slot.page for p in ordered),
                        ordered[0].slot.page.spread.spread_id,
                    )
                    record[f"{side}_spread"] = {
                        "spread_id": master.id, "revision": master.revision,
                        "master_width": master.width, "height": master.height,
                        "rotation": placements[0].rotation,
                        "fold_mm": signature.stock.width / 2,
                        "reading_order": [
                            {"panel": placement.panel,
                             "logical_page": placement.slot.number,
                             "half": placement.slot.page.spread.half}
                            for placement in ordered
                        ],
                    }
            sheet_records.append(record)
        signatures.append({
            "number": signature.number, "first_logical_page": signature.first,
            "stock": asdict(signature.stock),
            "layout_sha256": fingerprint(signature), "signed_by": approval.signer,
            "sheets": sheet_records,
        })
    return {"format": 1, "job": job.name, "coordinates": "top-left millimetres", "signatures": signatures}


def export_job(job, target):
    findings = preflight(job)
    if findings:
        raise ValueError("\n".join(f"Signature {item.signature}: {item.message}" for item in findings))
    target = Path(target)
    package = io.BytesIO()
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in (
            ("imposed.ps", postscript(job.layout)),
            ("manifest.json", json.dumps(manifest(job), ensure_ascii=False, indent=2).encode("utf-8") + b"\n"),
        ):
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    atomic_write(target, package.getvalue())
    return target
