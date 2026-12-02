"""Full-width artwork masters split across a physical fold into two logical pages.

A spread master is one inking artwork laid across a sheet's fold. The two
halves stay separate logical pages (each keeps its own ID), but carry a
:class:`SpreadRef` proving that they derive from the same master revision, so
a proof whose halves come from mismatched sources can be blocked.
"""

from dataclasses import dataclass

from .manuscript import Page, SpreadRef, dimension, identifier, printable


@dataclass(frozen=True)
class HalfArtwork:
    title: str
    lines: tuple[str, ...]

    @classmethod
    def read(cls, data):
        lines = data["lines"]
        if not isinstance(lines, list) or len(lines) > 8:
            raise ValueError("Spread half artwork must have up to eight text lines")
        return cls(
            printable(data["title"], "Spread half title"),
            tuple(printable(line, "Spread artwork line") for line in lines),
        )

    def record(self):
        return {"title": self.title, "lines": list(self.lines)}


@dataclass(frozen=True)
class SpreadArtwork:
    """The single full-width original a press side is reconstructed from."""

    id: str
    revision: str
    width: int
    height: int
    halves: tuple[HalfArtwork, HalfArtwork]

    @property
    def half_width(self):
        return self.width // 2

    @classmethod
    def read(cls, data):
        kind = data.get("kind")
        if kind != "spread":
            raise ValueError("Spread artwork must declare kind=spread")
        width = dimension(data["width"], "Spread width")
        if width % 2:
            raise ValueError("Spread width must split evenly at the fold")
        dimension(data["height"], "Spread height")
        halves = data["halves"]
        if not isinstance(halves, list) or len(halves) != 2:
            raise ValueError("A spread master needs exactly two halves")
        return cls(
            identifier(data["id"], "spread ID"),
            identifier(data["revision"], "spread revision"),
            width, data["height"], tuple(HalfArtwork.read(item) for item in halves),
        )

    def derive_page(self, page_id, half):
        artwork = self.halves[0] if half == "left" else self.halves[1]
        return Page(
            page_id, self.revision, artwork.title, artwork.lines, self.half_width, self.height,
            spread=SpreadRef(self.id, self.revision, half),
        )

    def record(self):
        return {
            "kind": "spread", "id": self.id, "revision": self.revision,
            "width": self.width, "height": self.height,
            "halves": [half.record() for half in self.halves],
        }


def master_from_pages(pages, spread_id):
    """Reconstruct the full-width master from its two derived logical pages.

    Used both for current bindings and for old signed snapshots, so a
    superseded proof still restores the complete spread artwork.
    """
    members = [page for page in pages if page.spread is not None and page.spread.spread_id == spread_id]
    by_half = {}
    for page in members:
        half = page.spread.half
        if half in by_half:
            raise ValueError(f"Spread {spread_id} has more than one {half} half")
        if page.spread.revision != members[0].spread.revision:
            raise ValueError(f"Spread {spread_id} halves come from mismatched revisions")
        by_half[half] = page
    if set(by_half) != {"left", "right"}:
        raise ValueError(f"Spread {spread_id} needs both halves to restore the master")
    left, right = by_half["left"], by_half["right"]
    if left.height != right.height or left.width != right.width:
        raise ValueError(f"Spread {spread_id} halves must share trim geometry")
    return SpreadArtwork(
        spread_id, left.spread.revision, left.width + right.width, left.height,
        (
            HalfArtwork(left.title, left.lines),
            HalfArtwork(right.title, right.lines),
        ),
    )
