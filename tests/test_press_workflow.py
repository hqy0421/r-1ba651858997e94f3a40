import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from folioimpose.imposition import Stock, reading_order, spread_issues, spread_sides
from folioimpose.job import Job
from folioimpose.manuscript import Page, substitute
from folioimpose.output import export_job, manifest, postscript, preflight
from folioimpose.proofs import fingerprint
from folioimpose.spread import SpreadArtwork, master_from_pages

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def page_material(name):
    return Page.read(json.loads((SAMPLES / name).read_text(encoding="utf-8")))


def spread_material(name):
    return SpreadArtwork.read(json.loads((SAMPLES / name).read_text(encoding="utf-8")))


def sheet_pages(sheet, side):
    return tuple(p.slot.number if p.slot.page else None for p in getattr(sheet, side))


class PressWorkflow(unittest.TestCase):
    def setUp(self):
        self.job = Job.read(SAMPLES / "field-notes.json")

    def sign_all(self):
        return [self.job.sign(n, f"Proofreader {n}") for n in (1, 2)]

    def test_booklet_side_assignments_and_tail_padding(self):
        outer, inner = self.job.layout[0].sheets
        expected = ((8, 1), (2, 7), (6, 3), (4, 5))
        actual = tuple(sheet_pages(sheet, side) for sheet in (outer, inner) for side in ("front", "back"))
        self.assertEqual(actual, expected)
        tail_outer, tail_inner = self.job.layout[1].sheets
        self.assertEqual(sheet_pages(tail_outer, "front"), (None, 9))
        self.assertEqual(sheet_pages(tail_outer, "back"), (10, None))
        self.assertEqual(sheet_pages(tail_inner, "front"), (None, 11))
        self.assertEqual(sheet_pages(tail_inner, "back"), (None, None))
        self.assertEqual([s.binding for s in self.job.layout[1].slots], list(range(1, 9)))

    def test_alternate_device_turn_rotates_only_back_side(self):
        self.sign_all()
        self.job.configure(Stock("Mill B", 425, 301, 12, "short"), 8)
        outer = self.job.layout[0].sheets[0]
        self.assertEqual(sheet_pages(outer, "front"), (8, 1))
        self.assertEqual(sheet_pages(outer, "back"), (7, 2))
        self.assertEqual([p.rotation for p in (*outer.front, *outer.back)], [0, 0, 180, 180])
        self.assertEqual(len(preflight(self.job)), 2)

    def test_substitution_preserves_placement_and_requires_fresh_signature(self):
        prior = self.sign_all()
        replacement = page_material("tide-window-r2.json")
        original = self.job.pages[2]
        self.job.replace_page("p03", replacement)
        inner_right = self.job.layout[0].sheets[1].front[1]
        self.assertEqual((inner_right.slot.number, inner_right.slot.page), (3, replacement))
        self.assertIsNone(self.job.approval_for(self.job.layout[0]))
        self.assertEqual(self.job.approval_for(self.job.layout[1]), prior[1])
        self.assertEqual(prior[0].signature.slots[2].page, original)
        self.job.replace_page("p03", original)
        self.assertEqual(fingerprint(self.job.layout[0]), prior[0].digest)
        self.assertIsNone(self.job.approval_for(self.job.layout[0]))
        self.assertEqual([finding.signature for finding in preflight(self.job)], [1])

    def test_oversize_page_blocks_sign_and_export_without_overwriting(self):
        self.sign_all()
        self.job.replace_page("p03", page_material("wide-tide-map-r3.json"))
        self.assertTrue(any("Sheet 2 front right" in issue.message for issue in preflight(self.job)))
        with self.assertRaisesRegex(ValueError, "trim"):
            self.job.sign(1, "Proofreader")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "press.zip"
            target.write_bytes(b"previous package")
            with self.assertRaisesRegex(ValueError, "page 3"):
                export_job(self.job, target)
            self.assertEqual(target.read_bytes(), b"previous package")

    def test_release_contains_signed_sides_with_artwork_and_dimensions(self):
        self.sign_all()
        with tempfile.TemporaryDirectory() as folder:
            target = export_job(self.job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                self.assertEqual(archive.namelist(), ["imposed.ps", "manifest.json"])
                layout = json.loads(archive.read("manifest.json"))
                ps = archive.read("imposed.ps").decode("ascii")
        rows = layout["signatures"]
        self.assertEqual([s["signed_by"] for s in rows], ["Proofreader 1", "Proofreader 2"])
        page = rows[0]["sheets"][1]["front"][1]
        self.assertEqual(page["trim"], {"x": 245.25, "y": 50.5, "width": 135, "height": 200})
        self.assertIn("%%Pages: 8", ps)
        self.assertIn("%%Page: S1-2-front 3\n", ps)
        self.assertIn("245.25 50.5 translate", ps)
        self.assertIn("(Tide Window) show", ps)

    def test_existing_v1_history_has_active_and_superseded_proofs(self):
        job = Job.read(SAMPLES / "field-notes-v1-proof-history.json")
        self.assertEqual(job.pages[2].revision, "r2")
        self.assertEqual(job.history[0].signature.slots[2].page.revision, "r1")
        self.assertIsNone(job.approval_for(job.layout[0]))
        self.assertEqual(job.approval_for(job.layout[1]).signer, "Ivo Proof")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "saved.json"
            job.save(target)
            self.assertEqual(Job.read(target).record(), job.record())


class CrossFoldSpread(unittest.TestCase):
    def setUp(self):
        self.job = Job.read(SAMPLES / "field-notes.json")
        self.master = spread_material("tide-salt-spread-r1.json")

    def bind(self, job=None):
        job = self.job if job is None else job
        # Logical pages 3 and 6 meet across the fold on signature 1, sheet 2 front.
        return job.bind_spread("p03", "p06", self.master)

    def test_only_fold_adjacent_pages_can_be_bound(self):
        with self.assertRaisesRegex(ValueError, "fold edge"):
            self.job.bind_spread("p01", "p02", self.master)
        with self.assertRaisesRegex(ValueError, "No logical page"):
            self.job.bind_spread("p03", "p99", self.master)

    def test_binding_derives_two_identity_keeping_halves_anchored_at_the_fold(self):
        signature = self.bind()
        left, right = signature.sheets[1].front
        self.assertEqual((left.panel, right.panel), ("left", "right"))
        self.assertEqual((left.slot.number, right.slot.number), (6, 3))
        self.assertEqual(left.slot.page.id, "p06")
        self.assertEqual(right.slot.page.id, "p03")
        self.assertEqual(
            (left.slot.page.spread.half, right.slot.page.spread.half), ("left", "right")
        )
        self.assertEqual(left.slot.page.spread.spread_id, "tide-salt-spread")
        fold = signature.stock.width / 2
        self.assertEqual(left.trim.x + left.trim.width, fold)
        self.assertEqual(right.trim.x, fold)
        self.assertEqual(left.trim.y, right.trim.y)
        self.assertEqual(left.trim.height, right.trim.height)
        self.assertEqual(spread_issues(signature), ())
        # The reverse side keeps independent pages with no spread provenance.
        for placement in signature.sheets[1].back:
            self.assertIsNone(placement.slot.page.spread)

    def test_press_output_reconstructs_the_master_and_aligns_the_seam(self):
        signature = self.bind()
        approval = self.job.sign(1, "Spread Reader")
        self.job.sign(2, "Spread Reader")
        restored = master_from_pages(
            [slot.page for slot in approval.signature.slots if slot.page is not None],
            "tide-salt-spread",
        )
        self.assertEqual(restored, self.master)
        with tempfile.TemporaryDirectory() as folder:
            target = export_job(self.job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                layout = json.loads(archive.read("manifest.json"))
                ps = archive.read("imposed.ps").decode("ascii")
        spread = layout["signatures"][0]["sheets"][1]["front_spread"]
        self.assertEqual(spread["spread_id"], "tide-salt-spread")
        self.assertEqual(spread["master_width"], 400)
        self.assertEqual(spread["fold_mm"], 212.5)
        self.assertEqual(
            [(item["panel"], item["half"]) for item in spread["reading_order"]],
            [("left", "left"), ("right", "right")],
        )
        self.assertIn("fold seam tide-salt-spread r1", ps)
        self.assertIn("212.5 46.5 moveto 212.5 254.5 lineto stroke", ps)

    def test_short_turnover_keeps_spread_checkable_with_rotated_reading_order(self):
        self.job.configure(Stock("Mill B", 425, 301, 12, "short"), 8)
        signature = self.bind()
        placements = signature.sheets[1].front
        self.assertEqual([p.rotation for p in placements], [0, 0])
        ordered = reading_order(placements)
        self.assertEqual(
            [p.slot.page.spread.half for p in ordered], ["left", "right"]
        )
        self.assertEqual(spread_issues(signature), ())
        self.job.sign(1, "Turn Checker")
        self.job.sign(2, "Turn Checker")
        ps = postscript(self.job.layout).decode("ascii")
        page_block = ps.split("%%Page: S1-2-front")[1].split("showpage")[0]
        self.assertNotIn("180 rotate", page_block)
        back_block = ps.split("%%Page: S1-1-back")[1].split("showpage")[0]
        self.assertIn("180 rotate", back_block)
        spread = manifest(self.job)["signatures"][0]["sheets"][1]["front_spread"]
        self.assertEqual(spread["rotation"], 0)

    def test_replacing_one_half_blocks_signing_and_export_but_keeps_old_proof(self):
        self.bind()
        first = self.job.sign(1, "First Reader")
        self.job.replace_page("p03", page_material("tide-window-r2.json"))
        signature = self.job.layout[0]
        self.assertIsNone(self.job.approval_for(signature))
        messages = spread_issues(signature)
        self.assertEqual(len(messages), 1)
        self.assertIn("lost its spread source", messages[0])
        with self.assertRaisesRegex(ValueError, "spread"):
            self.job.sign(1, "Second Reader")
        self.assertTrue(any("spread" in issue.message for issue in preflight(self.job)))
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "press.zip"
            target.write_bytes(b"previous package")
            with self.assertRaises(ValueError):
                export_job(self.job, target)
            self.assertEqual(target.read_bytes(), b"previous package")
        # The superseded signed proof still restores the complete master.
        old_master = master_from_pages(
            [slot.page for slot in first.signature.slots if slot.page is not None],
            "tide-salt-spread",
        )
        self.assertEqual(old_master.revision, "r1")
        self.job.bind_spread("p03", "p06", spread_material("tide-salt-spread-r2.json"))
        self.assertEqual(spread_issues(self.job.layout[0]), ())
        self.job.sign(1, "Second Reader")
        self.job.sign(2, "Second Reader")
        self.assertEqual(preflight(self.job), ())

    def test_foreign_master_on_one_half_is_a_source_mismatch(self):
        self.bind()
        foreign = spread_material("marsh-skyline-spread-r2.json").derive_page("p03", "left")
        pages = substitute(self.job.pages, "p03", foreign)
        self.job.replan(pages, self.job.stock, self.job.capacity)
        messages = spread_issues(self.job.layout[0])
        self.assertTrue(any("mismatched spread sources" in message for message in messages))
        with self.assertRaisesRegex(ValueError, "spread"):
            self.job.sign(1, "Reader")

    def test_signed_spread_round_trips_through_project_and_history_files(self):
        self.bind()
        approval = self.job.sign(1, "Spread Reader")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "saved.json"
            self.job.save(target)
            reopened = Job.read(target)
            self.assertEqual(reopened.record(), self.job.record())
            self.assertEqual(reopened.record()["format"], 2)
            stored = next(item for item in reopened.history if item.digest == approval.digest)
            self.assertIn("spreads", stored.signature.snapshot())
            master = master_from_pages(
                [slot.page for slot in stored.signature.slots if slot.page is not None],
                "tide-salt-spread",
            )
            self.assertEqual(master, self.master)

    def test_v1_projects_without_spreads_keep_their_fingerprints(self):
        job = Job.read(SAMPLES / "field-notes-v1-proof-history.json")
        self.assertEqual(spread_sides(job.layout[0]), ())
        self.assertNotIn("spreads", job.layout[0].snapshot())
        self.assertEqual(job.approval_for(job.layout[1]).signer, "Ivo Proof")
