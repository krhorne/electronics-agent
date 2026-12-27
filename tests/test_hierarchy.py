"""Whole-circuit hierarchy validation and real KiCad cross-sheet connectivity."""
from copy import deepcopy
import json,tempfile,unittest
from pathlib import Path
import xml.etree.ElementTree as ET
from tools.kicad_cli import KiCad, host
from tools.schematic.library import Library
from tools.schematic.sexpr import children,parse,child
from tools.synthesis.hierarchy import partition,generate,compare
from tools.synthesis.layout import route,mm


def fixture():
    def component(ref,symbol,pins,footprint):return {'reference':ref,'symbol':symbol,'value':ref,
        'pins':pins,'footprint':{'library_id':footprint,'pad_to_pin':{p:p for p in pins}}}
    circuit={'schema_version':2,'name':'hierarchy_fixture','nets':[{'name':net,'kind':'signal'} for net in ('A','B','M')],
        'power_sources':[],'components':[
        component('J1','Connector_Generic:Conn_01x02',{'1':'A','2':'B'},'Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical'),
        component('R1','Device:R',{'1':'A','2':'M'},'Resistor_SMD:R_0805_2012Metric'),
        component('R2','Device:R',{'1':'M','2':'B'},'Resistor_SMD:R_0805_2012Metric')]}
    sheets=[{'name':'Input','references':['J1','R1'],'notes':[]},{'name':'Return','references':['R2'],'notes':[]}]
    return circuit,sheets


class HierarchyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool=KiCad(log='logs/hierarchy-tests.jsonl')
        cls.base=host.share(cls.tool.executable);cls.lib=Library(cls.base/'symbols')
        Path('build').mkdir(exist_ok=True)
        cls.temp=tempfile.TemporaryDirectory(prefix='hierarchy-',dir='build');cls.path=Path(cls.temp.name)
        cls.circuit,cls.sheets=fixture()
        cls.model,cls.manifest=generate(cls.circuit,cls.sheets,cls.path/'native',cls.base/'symbols',cls.base/'footprints',project='fixture')
        cls.erc=cls.tool.erc(cls.path/'native/fixture.kicad_sch',cls.path/'erc.json')
        cls.tool.netlist(cls.path/'native/fixture.kicad_sch',cls.path/'netlist.xml')
        cls.result=compare(cls.circuit,cls.model,cls.path/'netlist.xml',cls.manifest)

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def test_real_cross_sheet_netlist(self):
        self.assertTrue(self.result['passed']);self.assertEqual(self.result['physical_pins'],6)
        self.assertEqual(self.erc['findings'],{'error':0,'warning':0,'exclusion':0})

    def test_cross_sheet_labels_are_explicit(self):
        tree=parse((self.path/'native/Input.kicad_sch').read_text())
        self.assertEqual({v[1] for v in children(tree,'global_label')},{'B','M'})
        self.assertTrue(children(tree,'wire'))

    def test_missing_allocation_rejected(self):
        c,s=fixture();s[0]['references'].remove('J1')
        with self.assertRaises(ValueError):partition(c,s,self.lib,self.base/'footprints')

    def test_duplicate_allocation_rejected(self):
        c,s=fixture();s[1]['references'].append('R1')
        with self.assertRaises(ValueError):partition(c,s,self.lib,self.base/'footprints')

    def test_duplicate_sheet_rejected(self):
        c,s=fixture();s[1]['name']=s[0]['name']
        with self.assertRaises(ValueError):partition(c,s,self.lib,self.base/'footprints')

    def test_capacity_kept_per_sheet(self):
        c,s=fixture();s[0]['references']=['R1']*41
        with self.assertRaisesRegex(ValueError,'40'):partition(c,s,self.lib,self.base/'footprints')

    def test_bad_pin_still_rejected(self):
        c,s=fixture();c['components'][1]['pins']['99']=c['components'][1]['pins'].pop('1')
        with self.assertRaises(ValueError):partition(c,s,self.lib,self.base/'footprints')

    def test_missing_endpoint_still_rejected(self):
        c,s=fixture();c['components'][2]['pins']['1']={'no_connect':'intentional'}
        with self.assertRaisesRegex(ValueError,'Missing connections'):partition(c,s,self.lib,self.base/'footprints')

    def test_export_corruption_rejected(self):
        tree=ET.parse(self.path/'netlist.xml');net=tree.find('nets/net');net.remove(net.find('node'))
        path=self.path/'broken.xml';tree.write(path)
        with self.assertRaises(ValueError):compare(self.circuit,self.model,path,self.manifest)

    def test_existing_output_preserved(self):
        with self.assertRaisesRegex(ValueError,'New output'):generate(self.circuit,self.sheets,self.path/'native',self.base/'symbols',self.base/'footprints')

    def test_no_implicit_physical_pin_remapping(self):
        c,s=fixture();c['components'][1]['footprint']['pad_to_pin']={'1':'2','2':'1'}
        with self.assertRaisesRegex(ValueError,'pad-to-symbol-pin'):partition(c,s,self.lib,self.base/'footprints')

    def test_every_pin_is_explicit_wire_endpoint(self):
        c,s=fixture();model,parts=partition(c,s,self.lib,self.base/'footprints')
        for sheet,sub in parts:
            layout=route(sub);ends={point for _,a,b in layout['wires'] for point in (a,b)}
            for pin in layout['pins'].values():
                if isinstance(pin['mapping'],str):self.assertIn(mm(pin['at']),ends)


if __name__=='__main__':unittest.main(verbosity=2)
