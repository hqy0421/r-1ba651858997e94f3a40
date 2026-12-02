"""Planning for nested, single-fold signatures with millimetre trim geometry."""

from dataclasses import asdict, dataclass

from .manuscript import Page, dimension, identifier

SIDES = ("front", "back")
SEAM_TOLERANCE = 1e-9


@dataclass(frozen=True)
class Stock:
    name: str
    width: int
    height: int
    margin: int
    turn: str

    @classmethod
    def read(cls, record):
        stock = cls(
            identifier(record["name"], "stock name"),
            dimension(record["width"], "Stock width"),
            dimension(record["height"], "Stock height"),
            dimension(record["margin"], "Stock edge allowance"),
            record["turn"],
        )
        if stock.turn not in ("long", "short"):
            raise ValueError("Sheet turnover must be long or short")
        if 2 * stock.margin >= min(stock.width, stock.height):
            raise ValueError("Allowance leaves no printable area")
        return stock


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: int
    height: int


@dataclass(frozen=True)
class Slot:
    binding: int
    number: int
    page: Page | None


@dataclass(frozen=True)
class Placement:
    panel: str
    slot: Slot
    trim: Rect | None
    rotation: int


@dataclass(frozen=True)
class Sheet:
    number: int
    front: tuple[Placement, ...]
    back: tuple[Placement, ...]


@dataclass(frozen=True)
class Signature:
    number: int
    first: int
    capacity: int
    stock: Stock
    slots: tuple[Slot, ...]
    sheets: tuple[Sheet, ...]

    def snapshot(self):
        record = {
            "number": self.number, "first": self.first, "capacity": self.capacity,
            "stock": asdict(self.stock),
            "pages": [slot.page.record() for slot in self.slots if slot.page is not None],
            "sheets": [
                {"number": sheet.number, "front": [placement_record(p) for p in sheet.front],
                 "back": [placement_record(p) for p in sheet.back]}
                for sheet in self.sheets
            ],
        }
        spreads = spread_snapshot(self)
        if spreads:
            record["spreads"] = spreads
        return record


def placement_record(placement):
    slot = placement.slot
    return {
        "panel": placement.panel, "binding": slot.binding,
        "logical_page": slot.number if slot.page is not None else None,
        "page_id": slot.page.id if slot.page is not None else None,
        "revision": slot.page.revision if slot.page is not None else None,
        "trim": asdict(placement.trim) if placement.trim is not None else None,
        "rotation": placement.rotation,
    }


def validate_capacity(capacity):
    if type(capacity) is not int or capacity not in (4, 8, 12, 16):
        raise ValueError("Signature capacity must be 4, 8, 12 or 16")
    return capacity


def plan(pages, stock, capacity):
    validate_capacity(capacity)
    return tuple(
        impose_signature(index // capacity + 1, index + 1, pages[index:index + capacity], stock, capacity)
        for index in range(0, len(pages), capacity)
    )


def impose_signature(number, first, pages, stock, capacity):
    slots = tuple(
        Slot(index + 1, first + index, pages[index] if index < len(pages) else None)
        for index in range(capacity)
    )
    sheets = []
    for layer in range(capacity // 4):
        low, high = 2 * layer, capacity - 1 - 2 * layer
        front = build_side((slots[high], slots[low]), stock, rotation=0)
        back_slots = (slots[low + 1], slots[high - 1])
        rotation = 0
        if stock.turn == "short":
            back_slots = back_slots[::-1]
            rotation = 180
        sheets.append(Sheet(layer + 1, front, build_side(back_slots, stock, rotation)))
    return Signature(number, first, capacity, stock, slots, tuple(sheets))


def build_side(slots, stock, rotation):
    return tuple(
        Placement(panel, slot, trim_rect(panel, slot.page, stock), rotation)
        for panel, slot in zip(("left", "right"), slots)
    )


def trim_rect(panel, page, stock):
    if page is None:
        return None
    fold = stock.width / 2
    if page.spread is not None:
        # A spread half is anchored to the physical fold so the master joins
        # continuously across it; the two inner trim edges land on the fold.
        width = page.width
        x = fold - width if panel == "left" else fold
        return Rect(x, (stock.height - page.height) / 2, width, page.height)
    if panel == "left":
        center = (stock.margin + fold) / 2
    else:
        center = (fold + stock.width - stock.margin) / 2
    return Rect(center - page.width / 2, (stock.height - page.height) / 2, page.width, page.height)


def trim_fits(placement, stock):
    rect = placement.trim
    if rect is None:
        return True
    fold = stock.width / 2
    left, right = (stock.margin, fold) if placement.panel == "left" else (fold, stock.width - stock.margin)
    return (
        left <= rect.x and rect.x + rect.width <= right
        and stock.margin <= rect.y and rect.y + rect.height <= stock.height - stock.margin
    )


def iter_sides(signature):
    """Yield every printable side as (sheet, side_name, placements)."""
    for sheet in signature.sheets:
        for side in SIDES:
            yield sheet, side, getattr(sheet, side)


def spread_sides(signature):
    """Sides carrying spread provenance on at least one panel.

    A side where only one half still references a master is a broken binding
    (typically one half was replaced by independent artwork), so it is kept
    here and rejected by :func:`spread_issues` rather than silently ignored.
    """
    found = []
    for sheet, side, placements in iter_sides(signature):
        pages = [placement.slot.page for placement in placements]
        if len(pages) == 2 and any(page is not None and page.spread is not None for page in pages):
            found.append((sheet, side, placements))
    return tuple(found)


def reading_order(placements):
    """Panel positions in laid-flat reading order.

    Short turnover rotates the whole reverse side 180 degrees, so reading
    order swaps the physical panels relative to long turnover.
    """
    rotation = placements[0].rotation
    if rotation == 180:
        return tuple(reversed(placements))
    return tuple(placements)


def _seam_ok(placements, stock):
    fold = stock.width / 2
    left, right = placements
    left_rect, right_rect = left.trim, right.trim
    if left_rect is None or right_rect is None:
        return False
    return (
        abs((left_rect.x + left_rect.width) - fold) <= SEAM_TOLERANCE
        and abs(right_rect.x - fold) <= SEAM_TOLERANCE
        and abs(left_rect.y - right_rect.y) <= SEAM_TOLERANCE
        and left_rect.height == right_rect.height
    )


def spread_issues(signature):
    """Human-readable proof blockers for every spread-bearing side."""
    issues = []
    seen = {}
    for sheet, side, placements in spread_sides(signature):
        refs = [
            placement.slot.page.spread if placement.slot.page is not None else None
            for placement in placements
        ]
        label = f"Sheet {sheet.number} {side} spread"
        if any(ref is None for ref in refs):
            issues.append(f"{label}: one half lost its spread source, rebind the full master")
            continue
        if refs[0].spread_id != refs[1].spread_id or refs[0].revision != refs[1].revision:
            issues.append(f"{label}: halves come from mismatched spread sources")
            continue
        if refs[0].half == refs[1].half:
            issues.append(f"{label}: the same master half appears on both panels")
            continue
        if refs[0].spread_id in seen:
            issues.append(f"{label}: master {refs[0].spread_id} is already bound on another side")
            continue
        seen[refs[0].spread_id] = (sheet.number, side)
        ordered = reading_order(placements)
        expected = (ordered[0].slot.page.spread, ordered[1].slot.page.spread)
        if (expected[0].half, expected[1].half) != ("left", "right"):
            issues.append(f"{label}: master halves are reversed for {placements[0].rotation}-degree rotation")
            continue
        if not _seam_ok(placements, signature.stock):
            issues.append(f"{label}: fold seam does not align continuously")
    return tuple(issues)


def is_complete_spread(placements):
    refs = [
        placement.slot.page.spread if placement.slot.page is not None else None
        for placement in placements
    ]
    return all(ref is not None for ref in refs)


def find_fold_pair(signature, first_page_id, second_page_id=None):
    """Locate the side where the given pages meet across one physical fold.

    Only two non-padding panels of the same sheet side qualify, which is
    exactly the folded-adjacent, shared-fold-edge relationship a spread needs.
    """
    if first_page_id == second_page_id:
        raise ValueError("A spread binds two different logical pages")
    for sheet, side, placements in iter_sides(signature):
        ids = [placement.slot.page.id if placement.slot.page is not None else None
               for placement in placements]
        if first_page_id not in ids:
            continue
        if second_page_id is None:
            partner = next(page_id for page_id in ids if page_id != first_page_id)
            if partner is None:
                raise ValueError("The fold partner is a padding slot and cannot be bound")
            return sheet, side, placements, ids.index(first_page_id), ids.index(partner)
        if second_page_id in ids:
            return sheet, side, placements, ids.index(first_page_id), ids.index(second_page_id)
    raise ValueError("Selected pages are not adjacent across the same fold edge")


def spread_snapshot(signature):
    """Deterministic spread evidence embedded in a signed snapshot."""
    records = []
    for sheet, side, placements in spread_sides(signature):
        if not is_complete_spread(placements):
            continue
        ordered = reading_order(placements)
        records.append({
            "sheet": sheet.number, "side": side,
            "rotation": placements[0].rotation,
            "fold_mm": signature.stock.width / 2,
            "reading_order": [
                {"panel": placement.panel, "logical_page": placement.slot.number,
                 "spread": placement.slot.page.spread.record()}
                for placement in ordered
            ],
        })
    return records
