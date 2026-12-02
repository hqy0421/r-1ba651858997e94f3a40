# FolioImpose

A desktop workbench for imposing an approved manuscript into nested single-fold booklets. The bundled job and artwork are synthetic. The app uses Python 3.11 and the standard library. Install Tk with your Python distribution if it is packaged separately (for example, `python3-tk` on Debian). Run from the repository root.

```text
python -B -m folioimpose
python -B -m unittest discover -s tests -v
```

A graphical desktop is required for the app. The tests run without a display or network.

## Review and release the sample

1. Select **Tide Window** in the approved manuscript. It belongs to signature 1, sheet 2, front right. Switch to **Back** and **Folded** to inspect the reverse and the binding order.
2. Use **Sign signature** for signature 1 and signature 2. The latter contains logical pages 9–11 followed by five padding slots.
3. Select logical page 3 and use **Replace selected page** with `samples/tide-window-r2.json`. Page 3 remains in front right on the second sheet. Signature 1 requires a new proof. Signature 2 keeps its approval. **Proof history** opens the original signed artwork and paper geometry. **Current layout** returns to the live project.
4. Sign signature 1 again, review **Preflight**, then choose **Export press package**. The resulting ZIP contains artwork in `imposed.ps` and the associated signed geometry in `manifest.json`. Save the working state with **Save as** and reopen the JSON project later.
5. The alternate material `samples/wide-tide-map-r3.json` exceeds its printable panel and causes preflight to block approval and export. **Paper & fold** lets you change dimensions, edge allowance, device turnover and signature capacity.

## Bind a cross-fold spread

Some artwork is one full-width inking original laid across the fold.

1. Select logical page 3 (front right of signature 1, sheet 2) and use **Bind spread** with `samples/tide-salt-spread-r1.json`. Its fold partner is page 6 on the same front side; only panels that meet across the physical fold edge can be bound. Each logical page keeps its own ID and gains spread provenance (`spread_id`, revision, reading-order half), while the reverse side stays independent artwork.
2. The two half trims are anchored on the fold so the reconstructed master joins continuously; the canvas marks the seam and the press package emits that side as one image with a fold-seam check line. With short turnover the reverse side still turns as a whole 180-degree unit, and the manifest's reading order swaps panels for the check.
3. Replacing one half with independent artwork (or with a different master) makes preflight report a spread source mismatch: signing and export are blocked, and an existing export target is never overwritten. Rebind both halves from one master revision, or replace the full master with `tide-salt-spread-r2.json`, to clear it.
4. The signed snapshot embeds both halves, so proof history and a saved project can always reconstruct the complete spread master, including the superseded revision. `samples/marsh-skyline-spread-r2.json` is a different master used to exercise the mismatch path.

## Project and press conventions

- V1 JSON projects embed the logical pages, current stock, signed history and the active approval digests. `samples/field-notes-v1-proof-history.json` is a V1 fixture with an active signature 2 proof and a superseded signature 1 proof after changing p03 to r2. Projects are still read in V1; saving writes format 2, whose only addition is the optional per-page `spread` provenance and the signed-snapshot `spreads` evidence. Snapshots without spreads are byte-identical to V1, so old fingerprints stay valid.
- A spread master JSON declares `"kind": "spread"` with one full-width size and exactly two halves of equal width. Binding derives both logical pages from that single master; a half whose provenance no longer matches the other panel blocks the proof. The manifest adds a `front_spread`/`back_spread` block per bound side carrying the master identity, rotation, fold coordinate and reading-order panels.
- The device convention starts with the laid-flat front face, origin at top left. Long turnover uses a vertical flip axis. Short turnover uses the horizontal flip axis, so viewing the reverse uses swapped slots and 180° artwork rotation relative to long turnover.
- Printed artwork is synthetic printable ASCII. The PostScript emits each sheet's front then back at media size. Feed orientation follows the manifest's turnover setting. Review duplex and media setup with the press operator.
- The sheet's fold bisects the stock. Trim is centered in the printable half after accounting for the outside allowance. The manifest uses top-left millimetres. PostScript converts them to bottom-left coordinates in printer points.
- Each binding slot appears once on a physical side. Unused end slots are padding. An edit invalidates each changed signature until it is signed again. The last approved artwork remains available in proof history, including after saving and reopening.
