"""Project state, current proofs and workbench persistence (V1 readable, V2 written)."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile

from .imposition import Stock, find_fold_pair, plan, reading_order, spread_issues, trim_fits
from .manuscript import identifier, read_pages, substitute
from .proofs import Approval, current_approval, fingerprint
from .spread import SpreadArtwork


def atomic_write(path, payload):
    path = Path(path)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class Job:
    def __init__(self, name, pages, stock, capacity, history=(), active=()):
        self.name = identifier(name, "job name")
        self.pages, self.stock, self.capacity = pages, stock, capacity
        self.layout = plan(pages, stock, capacity)
        self.history = tuple(history)
        self.active = frozenset(active)
        evidence = {approval.digest for approval in self.history}
        available = {fingerprint(signature) for signature in self.layout}
        if not self.active <= evidence & available:
            raise ValueError("Active approvals must match the current layout and its history")

    @classmethod
    def read(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if type(data["format"]) is not int or data["format"] not in (1, 2):
            raise ValueError("Unsupported FolioImpose project format")
        return cls(
            data["name"], read_pages(data["pages"]), Stock.read(data["stock"]),
            data["capacity"], (Approval.read(item) for item in data["history"]), data["active"],
        )

    def record(self):
        return {
            "format": 2, "name": self.name, "pages": [page.record() for page in self.pages],
            "stock": asdict(self.stock), "capacity": self.capacity,
            "history": [approval.record() for approval in self.history], "active": sorted(self.active),
        }

    def save(self, path):
        atomic_write(path, (json.dumps(self.record(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def replan(self, pages, stock, capacity):
        layout = plan(pages, stock, capacity)
        active = self.active & {fingerprint(signature) for signature in layout}
        self.pages, self.stock, self.capacity, self.layout, self.active = pages, stock, capacity, layout, active

    def replace_page(self, target, replacement):
        self.replan(substitute(self.pages, target, replacement), self.stock, self.capacity)

    def bind_spread(self, first_page_id, second_page_id, master):
        """Bind two fold-adjacent pages as halves of one full-width master."""
        master = master if isinstance(master, SpreadArtwork) else SpreadArtwork.read(master)
        ids = [page.id for page in self.pages]
        if first_page_id not in ids:
            raise ValueError(f"No logical page {first_page_id}")
        if second_page_id not in ids:
            raise ValueError(f"No logical page {second_page_id}")
        signature = next(
            (candidate for candidate in self.layout
             if any(slot.number and slot.page and slot.page.id in (first_page_id, second_page_id)
                    for slot in candidate.slots)),
            None,
        )
        if signature is None:
            raise ValueError("Selected pages are not imposed on any sheet")
        _, _, placements, _, _ = find_fold_pair(signature, first_page_id, second_page_id)
        ordered = reading_order(placements)
        half_for = {
            placement.slot.page.id: ("left" if rank == 0 else "right")
            for rank, placement in enumerate(ordered)
        }
        if 2 * master.half_width > self.stock.width - 2 * self.stock.margin:
            raise ValueError("Spread master does not fit the printable panels across the fold")
        pages = list(self.pages)
        for index, page in enumerate(pages):
            if page.id in half_for:
                pages[index] = master.derive_page(page.id, half_for[page.id])
        pages = tuple(pages)
        self.replan(pages, self.stock, self.capacity)
        rebound = next(candidate for candidate in self.layout if candidate.number == signature.number)
        if any(not trim_fits(placement, rebound.stock)
               for sheet in rebound.sheets for side in ("front", "back")
               for placement in getattr(sheet, side)):
            raise ValueError("Spread master trim exceeds the printable panel")
        return rebound

    def configure(self, stock, capacity):
        self.replan(self.pages, stock, capacity)

    def sign(self, number, signer):
        if not 1 <= number <= len(self.layout):
            raise ValueError("Unknown signature number")
        signature = self.layout[number - 1]
        if spread_issues(signature):
            raise ValueError("Resolve spread source mismatches before signing")
        if any(not trim_fits(p, signature.stock) for sheet in signature.sheets for p in (*sheet.front, *sheet.back)):
            raise ValueError("Resolve trim violations before signing")
        approval = Approval.sign(signature, signer)
        self.history += (approval,)
        self.active |= {approval.digest}
        return approval

    def approval_for(self, signature):
        if fingerprint(signature) in self.active:
            return current_approval(signature, self.history)
        return None
