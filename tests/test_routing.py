"""Real routing, native DRC, saved-copper negatives and transaction rollback."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from uuid import uuid4

from tools.kicad_cli import KiCad,OperationError
from tools.kicad_cli.runner import command,fingerprint,audit
from tools.routing.engine import route,RoutingError
from tools.routing.pipeline import route_board
from tools.routing.verify import verify,rect_distance
from tools.schematic.sexpr import parse,children,child,dumps,n
from tests.native_copy import native_copy


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION")=="1","Set KICAD_INTEGRATION=1: real KiCad and its own Python")
class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original=Path("projects/led_test/pcb_stage1/led_test.kicad_pcb").resolve()
        cls.config_path=Path("projects/led_test/routing.json").resolve()
        cls.log=Path("logs/phase2c-tests.jsonl")
        cls.tool=KiCad(log=cls.log)
        Path("build").mkdir(exist_ok=True)
        cls.root=Path(tempfile.mkdtemp(prefix="routing-tests-",dir="build")).resolve()
        cls.source=native_copy(cls.original.parent,cls.root/"source",cls.tool.executable)/cls.original.name
        cls.original_hash,cls.source_hash=fingerprint(cls.original),fingerprint(cls.source)
        cls.output=cls.root/"valid"
        cls.summary=route_board(cls.source,cls.output,cls.config_path,cls.log)
        cls.board=cls.output/cls.source.name
        cls.native=json.loads((cls.output/"native-routing.json").read_text())
        cls.model=cls.native["source_model"]
        cls.config=cls.native["effective_config"]

    @classmethod
    def tearDownClass(cls):
        if fingerprint(cls.source)!=cls.source_hash or fingerprint(cls.original)!=cls.original_hash:
            raise AssertionError("GUI-confirmed unrouted board changed")

    def check(self,path):
        return verify(path,self.output/"netlist.xml",self.source,self.config)

    def fixture(self,name,edit):
        tree=parse(self.board.read_text(encoding="utf-8"))
        edit(tree)
        path=self.root/(name+".kicad_pcb")
        path.write_text(dumps(tree)+"\n",encoding="utf-8")
        return path

    def config_file(self,name,change):
        value=deepcopy(self.config)
        value.update(change)
        path=self.root/(name+".json")
        path.write_text(json.dumps(value),encoding="utf-8")
        return path

    def test_valid_routing_drc_and_physical_connectivity(self):
        self.assertTrue(self.summary["passed"])
        self.assertEqual(self.summary["source_unconnected"],3)
        self.assertEqual(self.summary["drc_exit"],0)
        self.assertEqual(self.native["native_unconnected_count"],0)
        report=json.loads((self.output/"drc-published.json").read_text())
        self.assertEqual(report["violations"]+report["unconnected_items"]+report["schematic_parity"],[])
        self.assertEqual(self.summary["physical_connectivity"]["physical_net_components"],
                         {"/GND":["D1.1","J1.2"],"/LED_A":["D1.2","R1.2"],"/VCC_5V":["J1.1","R1.1"]})
        self.assertEqual(self.summary["vias_added"],0)
        self.assertEqual(self.summary["zones_added"],0)
        self.assertEqual(self.summary["segments_added"],9)
        self.assertTrue(self.check(self.board)["schematic_uuid_paths_verified"])

    def test_native_identity_and_original_delivery_preserved(self):
        self.assertEqual(self.native["source_model"]["identities"],self.native["saved_model"]["identities"])
        for path,saved in self.summary["source_hashes"].items():
            self.assertEqual(fingerprint(Path(path)),saved)
        self.assertEqual(self.source_hash,fingerprint(self.source))

    def test_deterministic_routes_from_actual_pad_geometry(self):
        first=route(self.model,self.config)
        second=route(self.model,self.config)
        self.assertEqual(first,second)
        measured={pad["key"]:pad["center"] for pad in self.model["pads"]}
        for connection in first["routes"]:
            self.assertEqual(list(connection["points"][0]),measured[connection["from"]])
            self.assertEqual(list(connection["points"][-1]),measured[connection["to"]])

    def test_real_route_detours_around_keepout(self):
        longest=max(self.native["segments"],key=lambda s:math.dist(s["start"],s["end"]))
        mid=[(a+b)/2 for a,b in zip(longest["start"],longest["end"])]
        obstacle=[mid[0]-1,mid[1]-.7,mid[0]+1,mid[1]+.7]
        config=self.config_file("obstacle",{"extra_keepouts_mm":[obstacle]})
        result=route_board(self.source,self.root/"obstacle-route",config,self.log)
        self.assertEqual(result["drc_exit"],0)
        report=json.loads((self.root/"obstacle-route/native-routing.json").read_text())
        self.assertNotEqual(report["segments"],self.native["segments"])
        for segment in report["segments"]:
            self.assertGreaterEqual(rect_distance(segment["start"],segment["end"],obstacle)+1e-7,
                                    self.config["clearance_mm"]+segment["width"]/2)

    def test_insufficient_native_clearance_and_width_rejected(self):
        for index,settings in enumerate(({"clearance_mm":.1},{"trace_width_mm":.1},{"edge_clearance_mm":.1})):
            cfg=self.config_file("insufficient-"+str(index),settings)
            out=self.root/("insufficient-"+str(index))
            with self.subTest(settings=settings),self.assertRaisesRegex(OperationError,"below native minimum"):
                route_board(self.source,out,cfg,self.log)
            self.assertFalse((out/self.source.name).exists())
            self.assertTrue(json.loads((out/"failure.json").read_text())["source_unchanged"])

    def test_impossible_route_rolls_back_without_published_pcb(self):
        x0,y0,x1,y1=self.model["outline"]
        wall=[(x0+x1)/2-.5,y0,(x0+x1)/2+.5,y1]
        cfg=self.config_file("impossible",{"extra_keepouts_mm":[wall]})
        out=self.root/"impossible"
        with self.assertRaisesRegex(OperationError,"No F.Cu path|No legal pad escape"):
            route_board(self.source,out,cfg,self.log)
        self.assertFalse((out/self.source.name).exists())
        self.assertFalse(any(out.glob("routing-work-*")))
        failure=json.loads((out/"failure.json").read_text())
        self.assertFalse(failure["passed"])
        self.assertTrue(failure["source_unchanged"])
        self.assertEqual(self.source_hash,fingerprint(self.source))

    def test_existing_output_refused_without_writing_failure_into_it(self):
        before={str(p):fingerprint(p) for p in self.output.rglob("*") if p.is_file()}
        with self.assertRaisesRegex(ValueError,"must be new"):
            route_board(self.source,self.output,self.config_path,self.log)
        after={str(p):fingerprint(p) for p in self.output.rglob("*") if p.is_file()}
        self.assertEqual(before,after)

    def test_deleted_segment_is_physically_disconnected_despite_matching_names(self):
        def edit(tree):
            segments=children(tree,"segment")
            selected=max(segments,key=lambda s:math.dist([float(v) for v in child(s,"start")[1:]],[float(v) for v in child(s,"end")[1:]]))
            tree.remove(selected)
        path=self.fixture("disconnected",edit)
        with self.assertRaisesRegex(ValueError,"Disconnected physical copper"):
            self.check(path)

    def test_wrong_net_physical_short_rejected_by_checker_and_kicad(self):
        def edit(tree):
            tree.append(n("segment",n("start",62,57.5),n("end",69.62,57.5),n("width",.3),
                          n("layer","F.Cu"),n("net","/VCC_5V"),n("uuid",str(uuid4()))))
        # Coordinates here create a deliberate short fixture between measured R1 pads,
        # never a successful route. The router itself never assumes these coordinates.
        path=self.fixture("incorrect-short",edit)
        with self.assertRaisesRegex(ValueError,"physical short|physical copper clearance"):
            self.check(path)
        result=command([self.tool.executable,"pcb","drc","--severity-all","--exit-code-violations","--format","json",
                        "--output",self.root/"short-drc.json",path],self.log)
        self.assertEqual(result.returncode,5)
        self.assertTrue(json.loads((self.root/"short-drc.json").read_text())["violations"])

    def test_track_island_inside_drill_is_not_copper_contact(self):
        pad=next(p for p in self.model["pads"] if p["key"]=="R1.1")
        x,y=pad["center"]
        def edit(tree):
            tree.append(n("segment",n("start",x-.01,y),n("end",x+.01,y),n("width",.02),n("layer","F.Cu"),
                          n("net",pad["net"]),n("uuid",str(uuid4()))))
        with self.assertRaisesRegex(ValueError,"Disconnected physical copper"):
            self.check(self.fixture("drill-island",edit))

    def test_invalid_settings_and_unsupported_geometry_fail_closed(self):
        for cfg in ({"clearance_mm":float("nan")},{"trace_width_mm":-1},{"extra_keepouts_mm":[[1,1,0,0]]},{"unknown":1}):
            with self.subTest(cfg=cfg),self.assertRaises(RoutingError):
                route(self.model,cfg)
        def edit(tree):tree.append(n("via"))
        with self.assertRaisesRegex(ValueError,"Unsupported via"):
            self.check(self.fixture("unsupported-via",edit))
        def back_pad(tree):
            child(children(children(tree,"footprint")[0],"pad")[0],"layers")[1:]=["B.Cu","B.Mask"]
        with self.assertRaisesRegex(ValueError,"front-layer copper"):
            self.check(self.fixture("back-only-pad",back_pad))

    def test_existing_foreign_tracks_are_obstacles(self):
        model=deepcopy(self.model)
        x0,y0,x1,y1=model["outline"]
        # A full-height foreign-net copper wall is actual routing input geometry.
        model["tracks"].append({"start":[(x0+x1)/2,y0],"end":[(x0+x1)/2,y1],
                                "net":"OBSTACLE_NET","width":.4,"layer":"F.Cu"})
        with self.assertRaisesRegex(RoutingError,"No F.Cu path|No legal pad escape"):
            route(model,self.config)


if __name__=="__main__":
    unittest.main()
