"""Tests for multi-edge connected seam sides (chains of up to three edges)."""

from pathlib import Path
import tempfile
import unittest

from seamgrade import model, patterns, walking
from seamgrade.fit.operations import assembly_forecast, sewing_defaults


SAMPLE = Path(__file__).resolve().parents[1] / "seamgrade" / "samples" / "lantern.json"


def synthetic_project():
    """Two four-edge rings with straight mm geometry and corner notches.

    Piece A chain (e1, e2) turns at p1 after 100 mm and totals 150 mm.
    Piece B chain (f1, f2) turns at q1 after only 50 mm in authored order and
    totals 150 mm; with reverse=True its corner is 100 mm from its own start.
    """
    piece_a = model.Piece(
        id="a", name="Piece A",
        points={"p0": (0.0, 0.0), "p1": (100.0, 0.0),
                "p2": (100.0, 50.0), "p3": (0.0, 50.0)},
        edges=(model.Edge("e1", "p0", "p1"),
               model.Edge("e2", "p1", "p2"),
               model.Edge("e3", "p2", "p3"),
               model.Edge("e4", "p3", "p0")),
        notches=(model.Notch("Waist", "e1", 0.5),
                 # Two records of the same junction mark on the two edges
                 # meeting at p1: end of e1 (fraction 1) and start of e2 (0).
                 model.Notch("Join", "e1", 1.0),
                 model.Notch("Join", "e2", 0.0)),
        allowance=0.0)
    piece_b = model.Piece(
        id="b", name="Piece B",
        points={"q0": (0.0, 0.0), "q1": (0.0, 50.0),
                "q2": (100.0, 50.0), "q3": (100.0, 0.0)},
        edges=(model.Edge("f1", "q0", "q1"),
               model.Edge("f2", "q1", "q2"),
               model.Edge("f3", "q2", "q3"),
               model.Edge("f4", "q3", "q0")),
        notches=(model.Notch("Waist", "f2", 0.5),
                 model.Notch("Join", "f1", 1.0)),
        allowance=0.0)
    match = model.Match("chain", "Corner chain",
                        model.Side("a", ("e1", "e2")),
                        model.Side("b", ("f1", "f2")),
                        reverse=True, tolerance=0.01)
    return model.Project("chain sample", "M", ("M",),
                        {"a": piece_a, "b": piece_b}, {}, (match,))


class ChainModelTests(unittest.TestCase):
    def setUp(self):
        self.project = model.load(SAMPLE)

    def test_legacy_single_edge_side_and_json_still_work(self):
        row = self.project.matches[0]
        self.assertEqual(row.left, model.Side("front", "side"))
        self.assertEqual(row.left.edges, ("side",))
        self.assertEqual(row.left.edge, "side")
        self.assertEqual(row.right.edges, ("side",))
        # The on-disk sample keeps the legacy compact side shape.
        import json
        raw = json.loads(SAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(raw["matches"][0]["left"], ["front", "side"])

    def test_chain_is_canonicalized_in_ring_direction_including_wrap(self):
        # Back ring order is top, center, hem, side; top and side meet at the
        # shoulder through the wrap, so the directed arc is (side, top).
        entry = model.Match("wrap-chain", "Wrap",
                            model.Side("front", ("top", "side")),
                            model.Side("back", ("top", "side")),
                            reverse=True, tolerance=1.0)
        revised = self.project.edit_match(entry)
        stored = next(row for row in revised.matches if row.id == "wrap-chain")
        self.assertEqual(stored.left.edges, ("top", "side"))
        self.assertEqual(stored.right.edges, ("side", "top"))
        # Original project object is untouched by the failed/success path.
        self.assertEqual(len(self.project.matches), 2)

    def test_disconnected_selection_is_rejected_and_original_pair_kept(self):
        original = self.project.matches[0]
        before = self.project.matches
        bad = model.Match("bad-chain", "Bad",
                          model.Side("front", ("top", "hem")),
                          model.Side("back", ("side", "top")),
                          reverse=True, tolerance=1.0)
        with self.assertRaisesRegex(ValueError, "not one connected chain"):
            self.project.edit_match(bad)
        # The project was not replaced: same tuple, same pairing object.
        self.assertIs(self.project.matches, before)
        self.assertEqual(self.project.matches[0], original)
        self.assertEqual(self.project.matches[0].left.edges, ("side",))

    def test_selection_over_three_edges_is_rejected(self):
        bad = model.Match("too-many", "Too many",
                          model.Side("front", ("top", "side", "hem", "opening")),
                          model.Side("back", ("side",)),
                          reverse=False, tolerance=1.0)
        with self.assertRaisesRegex(ValueError, "at most 3"):
            self.project.edit_match(bad)
        self.assertEqual([row.id for row in self.project.matches],
                         ["body-side", "collar"])

    def test_unknown_edge_and_same_piece_pair_are_rejected(self):
        bad = model.Match("unknown", "Unknown",
                          model.Side("front", ("nope",)),
                          model.Side("back", ("side",)),
                          reverse=False, tolerance=1.0)
        with self.assertRaisesRegex(ValueError, "Unknown match side"):
            self.project.edit_match(bad)
        same_piece = model.Match("same", "Same",
                                 model.Side("front", ("side",)),
                                 model.Side("front", ("top",)),
                                 reverse=False, tolerance=1.0)
        with self.assertRaisesRegex(ValueError, "different pieces"):
            self.project.edit_match(same_piece)

    def test_chain_project_round_trips_through_versioned_json(self):
        import json
        project = synthetic_project()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chain.json"
            model.save(project, path)
            stored = model.load(path)
            raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored, project)
        # Encoded chain rows use an edge-id list; endpoint junction fractions
        # are accepted by the reader.
        self.assertEqual(raw["matches"][0]["left"], ["a", ["e1", "e2"]])
        self.assertEqual(raw["pieces"][0]["notches"][1]["fraction"], 1.0)


class ChainWalkingTests(unittest.TestCase):
    def test_accumulated_lengths_cross_corners(self):
        project = self._sample_chain_project()
        proof = patterns.prepare(project, "M")
        walk = proof.walks["chain-demo"]
        front_side = proof.pieces["front"].traces["side"].length
        back_side = proof.pieces["back"].traces["side"].length
        self.assertAlmostEqual(walk.left_length, 120.0 + front_side)
        self.assertAlmostEqual(walk.right_length, back_side + 100.0)
        self.assertAlmostEqual(walk.difference, -20.0)

    def test_cursor_starts_at_each_own_start_and_crosses_corners(self):
        project = self._sample_chain_project()
        proof = patterns.prepare(project, "M")
        match = project.matches[-1]
        # Left chain (top, side) starts at front neck (0, 0).
        # Right chain canonical (side, top), reversed, starts at back neck
        # which is the authored end of the last edge: (100, 0).
        self.assertEqual(walking.walk_positions(match, proof.pieces, 0),
                         ((0.0, 0.0), (100.0, 0.0)))
        # At 120 mm the left side reaches its shoulder corner exactly.
        left_at_corner, _ = walking.walk_positions(match, proof.pieces, 120.0)
        self.assertAlmostEqual(left_at_corner[0], 120.0, places=9)
        self.assertAlmostEqual(left_at_corner[1], 0.0, places=9)
        # The reversed right side traverses back top first; at 100 mm it is at
        # the shared shoulder corner (0, 0).
        _, right_at_corner = walking.walk_positions(match, proof.pieces, 100.0)
        self.assertAlmostEqual(right_at_corner[0], 0.0, places=9)
        self.assertAlmostEqual(right_at_corner[1], 0.0, places=9)

    def test_reverse_side_finds_same_named_marks_in_sewing_order(self):
        project = self._sample_chain_project()
        proof = patterns.prepare(project, "M")
        walk = proof.walks["chain-demo"]
        by_name = {station.name: station for station in walk.stations}
        ls = proof.pieces["front"].traces["side"].length
        # Front Waist: 120 mm of top + 0.28 of the curved side.
        self.assertAlmostEqual(by_name["Waist"].left, 120 + 0.28 * ls)
        # Back Waist on the first authored edge of canonical (side, top),
        # read from the reversed chain end: (Ls + 100) - 0.72 Ls.
        self.assertAlmostEqual(by_name["Waist"].right, 100 + 0.28 * ls)
        # Back Collar stay sits on top at 0.42 authored from shoulder;
        # from the reversed start (neck) it is 100 - 0.42*100 = 58 mm.
        self.assertAlmostEqual(by_name["Collar stay"].right, 58.0)
        self.assertIsNone(by_name["Collar stay"].left)

    def test_junction_mark_counts_once_and_reverse_order_matches(self):
        project = synthetic_project()
        proof = patterns.prepare(project, "M")
        walk = proof.walks["chain"]
        self.assertTrue(walk.fits, msg=[(s.name, s.left, s.right, s.difference)
                                        for s in walk.stations])
        names = [station.name for station in walk.stations]
        self.assertEqual(names.count("Join"), 1)
        join = next(station for station in walk.stations if station.name == "Join")
        self.assertEqual((join.left, join.right), (100.0, 100.0))
        waist = next(station for station in walk.stations if station.name == "Waist")
        self.assertEqual((waist.left, waist.right), (50.0, 50.0))
        marks_a = walking.chain_marks(proof.pieces["a"], project.matches[0].left)
        join_marks = [mark for mark in marks_a if mark.name == "Join"]
        self.assertEqual(len(join_marks), 1)
        self.assertTrue(join_marks[0].junction)
        # Cursor at the common sewing distance 100 lands on both corners.
        left_point, right_point = walking.walk_positions(
            project.matches[0], proof.pieces, 100.0)
        self.assertEqual(left_point, (100.0, 0.0))
        self.assertEqual(right_point, (0.0, 50.0))

    def test_workroom_pair_estimate_uses_chain_length(self):
        project = synthetic_project()
        config = sewing_defaults(project, "2026-12-07")
        forecast = assembly_forecast(project, config, "M")
        job = next(row for row in forecast["rows"] if row["ref"] == "chain")
        self.assertAlmostEqual(job["mm"], 150.0 * job["passes"])
        self.assertTrue(job["ready"])

    def _sample_chain_project(self):
        project = model.load(SAMPLE)
        match = model.Match(
            "chain-demo", "Shoulder + side chain",
            model.Side("front", ("top", "side")),
            model.Side("back", ("top", "side")),
            reverse=True, tolerance=1.0)
        return project.edit_match(match)


if __name__ == "__main__":
    unittest.main()
