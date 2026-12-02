"""Canonical identities and durable evidence for signature approval."""

from dataclasses import dataclass
from hashlib import sha256
import json

from .imposition import (
    Signature, Stock, impose_signature, is_complete_spread, reading_order,
    spread_sides, validate_capacity,
)
from .manuscript import identifier, read_pages
from .spread import master_from_pages


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def fingerprint(signature):
    return sha256(canonical(signature.snapshot())).hexdigest()


@dataclass(frozen=True)
class Approval:
    signature: Signature
    signer: str
    digest: str

    @classmethod
    def sign(cls, signature, signer):
        return cls(signature, identifier(signer, "signer"), fingerprint(signature))

    @classmethod
    def read(cls, record):
        snapshot = record["snapshot"]
        pages = read_pages(snapshot["pages"])
        stock = Stock.read(snapshot["stock"])
        capacity = validate_capacity(snapshot["capacity"])
        number, first = snapshot["number"], snapshot["first"]
        if type(number) is not int or number < 1 or first != (number - 1) * capacity + 1:
            raise ValueError("Invalid approved signature position")
        if len(pages) > capacity:
            raise ValueError("Approved signature exceeds capacity")
        signature = impose_signature(number, first, pages, stock, capacity)
        approval = cls.sign(signature, record["signer"])
        if canonical(signature.snapshot()) != canonical(snapshot) or approval.digest != record["digest"]:
            raise ValueError("Invalid approved layout or fingerprint")
        verify_snapshot_spreads(signature, snapshot.get("spreads", []))
        return approval

    def record(self):
        return {"signer": self.signer, "digest": self.digest, "snapshot": self.signature.snapshot()}


def verify_snapshot_spreads(signature, embedded):
    """Every signed spread must carry two halves restorable to one master."""
    live = signature.snapshot().get("spreads", [])
    if canonical(embedded) != canonical(live):
        raise ValueError("Invalid approved spread evidence")
    spread_ids = {
        placement.slot.page.spread.spread_id
        for _, _, placements in spread_sides(signature)
        if is_complete_spread(placements)
        for placement in placements
    }
    bound_pages = [slot.page for slot in signature.slots if slot.page is not None]
    for spread_id in sorted(spread_ids):
        master = master_from_pages(bound_pages, spread_id)
        for _, _, placements in spread_sides(signature):
            if not is_complete_spread(placements):
                continue
            refs = {placement.slot.page.spread.spread_id for placement in placements}
            if spread_id not in refs:
                continue
            ordered = reading_order(placements)
            halves = (ordered[0].slot.page.spread.half, ordered[1].slot.page.spread.half)
            if halves != ("left", "right"):
                raise ValueError(f"Approved spread {spread_id} halves are reversed")
            if (ordered[0].trim.width, ordered[1].trim.width) != (master.half_width, master.half_width):
                raise ValueError(f"Approved spread {spread_id} lost its fold alignment")


def current_approval(signature, history):
    digest = fingerprint(signature)
    return next((approval for approval in reversed(history) if approval.digest == digest), None)
