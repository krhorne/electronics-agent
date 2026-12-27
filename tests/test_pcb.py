"""Phase 2B Stage 1 regressions and negative cases; actual bundled pcbnew/CLI."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.kicad_cli import KiCad,OperationError
from tools.kicad_cli.runner import command,fingerprint,audit
from tools.pcb.generator import generate,prepare,worker
from tools.pcb.verify import verify_board
from tools.schematic.generator import load_spec
from tools.schematic.sexpr import parse,children,child,dumps,n


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION")=="1","Set KICAD_INTEGRATION=1: real KiCad and its own Python")
class PCBStage1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log=Path("logs/phase2b-tests.jsonl")
        cls.tool=KiCad(log=cls.log)
        cls.spec_path=Path("projects/led_test/circuit_pcb_stage1.json").resolve()
        cls.source=Path("projects/led_test/revisions/led_test_r2.kicad_sch").resolve()
        cls.source_fingerprint=fingerprint(cls.source)
        cls.baseline=Path("projects/led_test/revisions/validation_r2/netlist.xml").resolve()
        cls.originals={str(p):fingerprint(p) for p in Path("projects/led_test").rglob("*.kicad_sch")}
        Path("build").mkdir(exist_ok=True)
        cls.root=Path(tempfile.mkdtemp(prefix="pcb-stage1-tests-",dir="build")).resolve()
        cls.output=cls.root/"valid"
        cls.result=generate(cls.spec_path,cls.output,log=cls.log)
        cls.plan_path=cls.output/"plan.json"
        cls.plan=json.loads(cls.plan_path.read_text())
        cls.board=cls.output/"led_test.kicad_pcb"

    @classmethod
    def tearDownClass(cls):
        for path,before in cls.originals.items():
            if fingerprint(Path(path))!=before:
                raise AssertionError(f"Original schematic changed: {path}")

    def independent(self,path):
        return verify_board(path,self.output/"netlist.xml",self.plan,self.baseline)

    def tampered(self,name,modify):
        tree=parse(self.board.read_text(encoding="utf-8"))
        modify(tree)
        target=self.root/(name+".kicad_pcb")
        target.write_text(dumps(tree)+"\n",encoding="utf-8")
        return target

    def write_bad_spec(self,name,modify):
        spec=load_spec(self.spec_path)
        spec["pcb"]["schematic_source"]=str(self.source)
        spec["pcb"]["phase2a_netlist"]=str(self.baseline)
        modify(spec)
        path=self.root/(name+".json")
        path.write_text(json.dumps(spec),encoding="utf-8")
        return path

    def test_real_two_layer_outline_endpoints_and_linkage(self):
        result=self.independent(self.board)
        self.assertEqual(result["component_count"],3)
        self.assertEqual(result["pad_count"],6)
        self.assertEqual(result["outline_segment_count"],4)
        self.assertEqual(result["net_endpoints"]["/LED_A"],[["D1","2"],["R1","2"]])
        self.assertTrue(result["phase2a_netlist_matches"])
        self.assertTrue(all(v["native_lookup_matches_uuid"] for v in self.result["native"]["native_association"].values()))

    def test_drc_expected_unconnected_classification(self):
        report=json.loads((self.output/"drc.json").read_text())
        self.assertEqual(self.result["drc"]["drc_exit_code"],5)
        self.assertFalse(self.result["drc"]["drc_passed"])
        self.assertEqual(self.result["drc"]["severity_counts"],{"error":3,"warning":0,"exclusion":0})
        self.assertEqual(len(report["unconnected_items"]),3)
        self.assertEqual(report["violations"],[])
        self.assertEqual(report["schematic_parity"],[])
        self.assertFalse(self.result["manufacturing_ready"])

    def test_repeat_placement_geometry_and_nets_are_deterministic(self):
        first=self.root/"repeat-a.kicad_pcb"
        second=self.root/"repeat-b.kicad_pcb"
        worker("create",self.plan_path,first,self.root/"repeat-a.json",self.tool)
        worker("create",self.plan_path,second,self.root/"repeat-b.json",self.tool)
        def semantic(path):
            tree=parse(path.read_text())
            def visit(item):
                if item and item[0]=="point":
                    # Non-electrical PCB_POINT has no usable SWIG setter in this
                    # build. Ignore only its UUID, never coordinates/geometry/nets.
                    for identifier in children(item,"uuid"):
                        identifier[1]="NATIVE_POINT_UUID"
                for sub in item:
                    if isinstance(sub,list):
                        visit(sub)
            visit(tree)
            return tree
        self.assertEqual(semantic(first),semantic(second))

    def test_originals_preserved_and_output_overwrite_refused(self):
        with self.assertRaisesRegex(ValueError,"must be new"):
            generate(self.spec_path,self.output,log=self.log)
        self.assertEqual(fingerprint(self.source),self.source_fingerprint)

    def test_invalid_footprint_and_pad_numbering(self):
        def unknown(s):
            s["pcb"]["footprints"]["R1"]["library_id"]="Resistor_THT:NOT_A_FOOTPRINT"
        def wrong_count(s):
            s["pcb"]["footprints"]["J1"]["library_id"]="Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
        for name,change in (("unknown-footprint",unknown),("wrong-pad-count",wrong_count)):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,"footprint|numbering"):
                prepare(self.write_bad_spec(name,change),self.tool)

    def test_wrong_pad_map_and_explicit_nets_rejected(self):
        def swap(s):
            s["pcb"]["footprints"]["D1"]["pad_to_pin"]={"1":"2","2":"1"}
        def bad_net(s):
            s["pcb"]["footprints"]["D1"]["pad_nets"]["1"]="VCC_5V"
        for name,change in (("swapped-map",swap),("wrong-explicit-net",bad_net)):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,"synchronization|pad-net"):
                prepare(self.write_bad_spec(name,change),self.tool)

    def test_bad_dimensions_layers_and_placement(self):
        cases=[("size_mm",[0,25]),("size_mm",[40,float("nan")]),("copper_layers",4),
               ("edge_clearance_mm",-.1),("thickness_mm",True)]
        for index,(key,value) in enumerate(cases):
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                prepare(self.write_bad_spec("bad-setting-"+str(index),lambda s,k=key,v=value:s["pcb"].update({k:v})),self.tool)
        path=self.write_bad_spec("bad-angle",lambda s:s["pcb"]["footprints"]["D1"].update({"placement_mm":[80,62,45]}))
        with self.assertRaisesRegex(ValueError,"placement"):
            prepare(path,self.tool)

    def test_overlap_and_board_edge_rejected_before_save(self):
        for name,placement in (("overlap",self.plan["components"][0]["placement"]),("edge",[50,50,0])):
            plan=deepcopy(self.plan)
            plan["components"][1]["placement"]=placement
            path=self.root/(name+"-plan.json")
            path.write_text(json.dumps(plan))
            pcb=self.root/(name+".kicad_pcb")
            with self.subTest(name=name),self.assertRaisesRegex(OperationError,"overlap|clearance"):
                worker("create",path,pcb,self.root/(name+"-result.json"),self.tool)
            self.assertFalse(pcb.exists())

    def test_missing_outline_segment_rejected(self):
        def remove(tree):
            tree.remove(next(line for line in children(tree,"gr_line") if child(line,"layer")[1]=="Edge.Cuts"))
        with self.assertRaisesRegex(ValueError,"closed rectangle"):
            self.independent(self.tampered("open-outline",remove))

    def test_wrong_pad_net_number_and_copper_rejected(self):
        def wrong_net(tree):
            child(children(children(tree,"footprint")[0],"pad")[0],"net")[1]="/WRONG"
        def wrong_number(tree):
            children(children(tree,"footprint")[0],"pad")[0][1]="999"
        def copper(tree):
            tree.append(n("segment"))
        for name,change in (("net",wrong_net),("number",wrong_number),("copper",copper)):
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.independent(self.tampered(name,change))

    def test_native_uuid_lookup_rejects_bad_path_despite_matching_refs_nets(self):
        def wrong_path(tree):
            root_uuid=child(parse(self.source.read_text()),"uuid")[1]
            fp=children(tree,"footprint")[0]
            child(fp,"path")[1]="/"+root_uuid+child(fp,"path")[1]
        board=self.tampered("bad-symbol-path",wrong_path)
        with self.assertRaisesRegex(ValueError,"UUID association"):
            self.independent(board)
        with self.assertRaisesRegex(OperationError,"Native schematic symbol path lookup failed"):
            worker("inspect",self.plan_path,board,self.root/"bad-path-native.json",self.tool)

    def test_native_parity_alone_does_not_prove_uuid_linkage(self):
        # KiCad 10.0.8 parity provider searches by reference; expose this limitation.
        directory=self.root/"parity-with-bad-path"
        directory.mkdir()
        tree=parse(self.board.read_text())
        child(children(tree,"footprint")[0],"path")[1]="/00000000-0000-0000-0000-000000000001"
        pcb=directory/"led_test.kicad_pcb"
        pcb.write_text(dumps(tree),encoding="utf-8")
        shutil.copy2(self.output/"led_test.kicad_sch",directory/"led_test.kicad_sch")
        shutil.copy2(self.output/"fp-lib-table",directory/"fp-lib-table")
        result=command([self.tool.executable,"pcb","drc","--schematic-parity","--severity-all","--exit-code-violations",
                        "--format","json","--output",directory/"drc.json",pcb],self.log)
        self.assertEqual(result.returncode,5)
        report=json.loads((directory/"drc.json").read_text())
        self.assertEqual(report["schematic_parity"],[])
        with self.assertRaisesRegex(ValueError,"UUID association"):
            self.independent(pcb)
        audit(self.log,{"type":"test_validation","test":self.id(),"passed":True,
                        "finding":"Native parity passes reference matching despite bad UUID path; separate association check rejects it"})

    def test_staged_schematic_keeps_original_symbol_ids(self):
        before=parse(self.source.read_text())
        after=parse((self.output/"led_test.kicad_sch").read_text())
        self.assertEqual(child(before,"uuid"),child(after,"uuid"))
        self.assertEqual(sorted(child(s,"uuid")[1] for s in children(before,"symbol")),
                         sorted(child(s,"uuid")[1] for s in children(after,"symbol")))
        self.assertEqual(self.result["gui_compatibility"],"pending_manual_open_confirmation")


if __name__=="__main__":
    unittest.main()
