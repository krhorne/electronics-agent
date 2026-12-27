"""tools/routing/negotiate.cpp on boards of a few millimetres: copper drawn by hand counts as connected, and lines without a pad are joined."""
import json, shutil, subprocess, tempfile, unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "tools/routing/negotiate.cpp"
COMPILER = shutil.which("clang++") or shutil.which("g++")
HEAD = ["board 0 0 20 10 0.1", "iters 10", "kind 0.2 0.2 1 8", "net none 0 0 1 1 1 1 0 0.2", "net A 0 0 1 1 1 1 0 0.2", "net B 0 0 1 1 1 1 0 0.2"]


def pad(name, net, x, y, r=.5): return f"pad {name} {net} 0 0 4 {x-r} {y-r} {x+r} {y-r} {x+r} {y+r} {x-r} {y+r}"


@unittest.skipUnless(COMPILER, "needs a C++17 compiler")
class Negotiate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(); cls.exe = Path(cls.folder.name) / "negotiate"
        subprocess.run([COMPILER, "-O1", "-std=c++17", "-o", str(cls.exe), str(SOURCE)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls): cls.folder.cleanup()

    def route(self, *lines):
        job, out = Path(self.folder.name) / "job.txt", Path(self.folder.name) / "out.json"; job.write_text("\n".join([*HEAD, *lines]) + "\n")
        subprocess.run([str(self.exe), str(job), str(out)], capture_output=True, timeout=60); return json.loads(out.read_text())

    def test_two_pads_are_joined(self):
        r = self.route(pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5)); self.assertEqual((r["conflicts"], r["fails"], len(r["paths"])), (0, [], 1))

    def test_a_line_of_several_pieces_drawn_by_hand_is_one_connection(self):
        r = self.route(pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5), "seg 1 0 0.2 3 5 8 5", "seg 1 0 0.2 8 5 10 7", "seg 1 0 0.2 10 7 15 7", "seg 1 0 0.2 15 7 15 5")
        self.assertEqual((r["conflicts"], r["fails"], r["paths"]), (0, [], []))

    def test_hand_copper_close_to_other_hand_copper_is_no_conflict(self):          # both given; the KiCad check judges them, not the router
        r = self.route(pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5), pad("P3.1", 2, 3, 3), pad("P4.1", 2, 15, 3), "seg 1 0 0.2 3 5 9 5", "seg 1 0 0.2 9 5 15 5", "seg 2 0 0.2 3 4.65 9 4.65",
                       "seg 2 0 0.2 9 4.65 15 4.65", "seg 2 0 0.2 3 4.65 3 3", "seg 2 0 0.2 15 4.65 15 3")
        self.assertEqual((r["conflicts"], r["fails"], r["paths"]), (0, [], []))

    def test_a_via_joins_hand_copper_on_two_layers(self):
        r = self.route(pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5), "seg 1 0 0.2 3 5 6 5", "fvia 1 6 5", "seg 1 2 0.2 6 5 12 5", "fvia 1 12 5", "seg 1 0 0.2 12 5 15 5")
        self.assertEqual((r["conflicts"], r["fails"], r["paths"]), (0, [], []))

    # "hole": P1 and P2 can only be reached on another layer, so the line needs a via at each end; a hole of the other net is beside one end
    def test_holes_keep_the_distance_the_job_asks_for(self):
        def nearest(*rule):
            r = self.route(*rule, pad("P1.1", 1, 3, 5, .3), pad("P2.1", 1, 15, 5, .3), "seg 2 0 0.2 9 0.5 9 9.5", "fvia 2 3.75 5"); self.assertEqual((r["conflicts"], r["fails"]), (0, []))
            vias = [(a[1], a[2]) for q in r["paths"] if q["net"] == "A" for a, b in zip(q["nodes"], q["nodes"][1:]) if a[0] != b[0]]; self.assertGreaterEqual(len(vias), 2); return min(((x - 3.75) ** 2 + (y - 5) ** 2) ** .5 for x, y in vias)
        self.assertGreaterEqual(nearest("hole 0.9"), 1.2 - 1e-6); self.assertLess(nearest(), 1.2)

    def test_a_net_that_is_left_alone_gets_no_track_but_stays_in_the_way(self):
        job = (pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5), pad("P3.1", 2, 9, 4), pad("P4.1", 2, 9, 6)); r = self.route("leave 2", *job); both = self.route(*job)
        self.assertEqual((r["conflicts"], r["fails"], {p["net"] for p in r["paths"]}), (0, [], {"A"})); self.assertEqual({p["net"] for p in both["paths"]}, {"A", "B"})
        self.assertTrue(all(max(abs(n[1] - 9), abs(n[2] - y)) > .75 for p in r["paths"] for n in p["nodes"] if n[0] == "F.Cu" for y in (4, 6)))          # 0.5 of pad, 0.1 of track, 0.2 of gap

    def test_a_run_can_start_from_the_paths_of_an_earlier_one(self):              # kept as it is without a conflict; routed again when the other net is in its way
        job = (pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5)); nodes = [(x / 10, 5) for x in range(30, 151)] ; nodes = [(3, 5 - i / 10) for i in range(21)] + [(x / 10, 3) for x in range(31, 150)] + [(15, 3 + i / 10) for i in range(21)]
        path = f"path 1 0 0 0 0 {len(nodes)} " + " ".join(f"0 {x} {y}" for x, y in nodes); r = self.route(*job, path); self.assertEqual((r["conflicts"], r["fails"], len(r["paths"])), (0, [], 1))
        self.assertEqual([tuple(n[1:]) for n in r["paths"][0]["nodes"]], [(round(x, 1), round(y, 1)) for x, y in nodes])
        other = "path 2 0 0 0 0 101 " + " ".join(f"0 {5 + i / 10} 3" for i in range(101)); r = self.route(*job, pad("P3.1", 2, 5, 3), pad("P4.1", 2, 15, 1), path, other); self.assertEqual((r["conflicts"], r["fails"]), (0, []))

    # The straight way of A leads through a gap that B uses, although B could take the other gap
    def test_a_given_path_that_fixed_copper_blocks_is_routed_again(self):          # the copper may be new since the earlier run
        job = (pad("P1.1", 1, 3, 5), pad("P2.1", 1, 15, 5)); path = "path 1 0 0 0 0 121 " + " ".join(f"0 {3 + i / 10} 5" for i in range(121))
        for copper in ("fvia 2 9 5", "seg 2 0 0.2 9 4 9 6"):
            r = self.route(*job, copper, path); self.assertEqual((r["conflicts"], r["fails"]), (0, []))
            self.assertTrue(r["paths"]); self.assertFalse(any(n[0] == "F.Cu" and abs(n[1] - 9) < .2 and abs(n[2] - 5) < .3 for p in r["paths"] for n in p["nodes"]), copper)
        swap = "path 1 0 0 0 0 123 " + " ".join([f"0 {3 + i / 10} 5" for i in range(61)] + [f"2 {9 + i / 10} 5" for i in range(61)] + ["0 15 5"]); r = self.route(*job, "novia 8 4 10 6", swap)
        vias = [(a[1], a[2]) for p in r["paths"] for a, b in zip(p["nodes"], p["nodes"][1:]) if a[0] != b[0]]; self.assertFalse(any(8 < x < 10 for x, _ in vias), vias)

    def test_a_given_path_makes_room_for_a_net_that_has_none(self):
        line = " ".join(f"0 {7 + i / 10} 5" for i in range(61)); job = ["iters 60", pad("P1.1", 1, 3, 5), pad("P2.1", 1, 17, 5), pad("P3.1", 2, 7, 5, .3), pad("P4.1", 2, 13, 5, .3), "keep 9.5 0 10.5 4.6", "keep 9.5 5.4 10.5 8.6"]
        r = self.route(*job, f"path 2 0 0 0 0 61 {line}"); self.assertEqual((r["conflicts"], r["fails"], {p["net"] for p in r["paths"]}), (0, [], {"A", "B"}))

    # Two nets, one gap for one line on each layer, and the layers' other gaps shut: no answer exists. The price goes up and down several times; the best result stays
    def test_a_job_without_an_answer_keeps_its_best_result(self):
        job = [pad("P1.1", 1, 3, 4), pad("P2.1", 1, 17, 4), pad("P3.1", 2, 3, 6), pad("P4.1", 2, 17, 6), pad("P5.1", 0, 10, 1), "keep 9.8 0 10.2 4.65", "keep 9.8 5.35 10.2 10", "novia 0 0 20 10"]
        short, long = self.route("iters 20", *job), self.route("iters 90", *job); self.assertEqual(short["fails"], []); self.assertGreater(short["conflicts"], 0); self.assertLessEqual(long["conflicts"], short["conflicts"]); self.assertGreater(long["conflicts"], 0)

    def test_a_supply_line_without_a_pad_is_joined_to_its_net(self):
        r = self.route(pad("P1.1", 1, 3, 3), pad("P2.1", 1, 15, 3), "seg 1 1 1.2 9 1.5 9 8.5")
        self.assertEqual((r["conflicts"], r["fails"]), (0, [])); self.assertTrue(any(n[0] == "In2.Cu" and abs(n[1] - 9) < .7 for p in r["paths"] for n in p["nodes"]))


    # "apart": P1 - P2 is a straight line at y 5 with hand copper of net B beside it at y 5.6; there is free space above it
    PAIR = (pad("P1.1", 1, 3, 5), pad("P2.1", 1, 17, 5), pad("P3.1", 2, 5, 9), pad("P4.1", 2, 15, 9))

    def beside(self, r, layer="F.Cu", y=5.6, near=1.0):
        return sum(n[0] == layer and 6 < n[1] < 14 and abs(n[2] - y) < near for q in r["paths"] if q["net"] == "A" for n in q["nodes"])

    def test_groups_that_shall_stay_apart_take_the_longer_way(self):
        copper = ("seg 2 0 0.2 5 5.6 15 5.6", "seg 2 0 0.2 5 5.6 5 9", "seg 2 0 0.2 15 5.6 15 9"); plain = self.route(*self.PAIR, *copper); apart = self.route("apart 1.0 3 1 1 1 2", *self.PAIR, *copper)
        self.assertEqual((plain["conflicts"], plain["fails"], apart["conflicts"], apart["fails"]), (0, [], 0, [])); self.assertGreater(self.beside(plain), 60); self.assertEqual(self.beside(apart), 0)

    def test_the_rule_works_in_both_directions(self):
        copper = ("seg 1 0 0.2 3 5 17 5",); job = (*self.PAIR[:2], pad("P3.1", 2, 5, 6), pad("P4.1", 2, 15, 6)); count = lambda r: sum(6 < n[1] < 14 and abs(n[2] - 5) < 1.5 for q in r["paths"] for n in q["nodes"])
        self.assertGreater(count(self.route(*job, *copper)), 60); self.assertLess(count(self.route("apart 1.5 3 1 1 1 2", *job, *copper)), 5)

    def test_the_rule_counts_the_two_facing_layers_but_not_the_ones_with_a_plane_between(self):
        far = (pad("P1.1", 1, 3, 5), pad("P2.1", 1, 17, 5))
        for layer, name, expected in ((1, "In2.Cu", False), (2, "B.Cu", True)):                      # net B on F.Cu or on In2.Cu right under the line; net A may only use one other layer
            other = 0 if layer == 1 else 1; r = self.route("apart 1.0 3 1 1 1 2", *[p.replace(" 1 0 0 4", " 1 1 0 4") for p in far], pad("P3.1", 2, 5, 9), pad("P4.1", 2, 15, 9), f"seg 2 {other} 0.2 5 5 15 5", f"conn 1 P1.1 P2.1 0 {1 << layer} 0")
            on = sum(n[0] == name and 6 < n[1] < 14 and abs(n[2] - 5) < 1 for q in r["paths"] if q["net"] == "A" for n in q["nodes"])
            self.assertEqual(on == 0, expected, name)


if __name__ == "__main__": unittest.main()
