"""Real installed libraries and native CLI tests; routing is never mocked."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from tools.schematic.generator import load_spec
from tools.schematic.library import Library
from tools.schematic.sexpr import child,children,parse,dumps
from tools.kicad_cli import KiCad, host
from tools.synthesis.demo import specification,calculate,component,R
from tools.synthesis.model import validate
from tools.synthesis.layout import route
from tools.synthesis.schema import validate_schema
from tools.synthesis.engine import generate,verify,compare,render
from tools.planning.capabilities import assess_schematic
from tools.synthesis.evidence import check_evidence

class V2SchemaTests(unittest.TestCase):
    def test_schema_and_unknown_fields(self):
        validate_schema(specification())
        for item in (None,{},[],{**specification(),'mystery':1},{**specification(),'schema_version':True}):
            with self.subTest(item=str(item)[:30]),self.assertRaises(ValueError):validate_schema(item)

    def test_timing_calculations(self):
        c=calculate();self.assertAlmostEqual(c['high_s'],.54054);self.assertAlmostEqual(c['low_s'],.47124)
        self.assertAlmostEqual(c['frequency_hz'],.98835715274)
        self.assertLess(c['ideal_rc_frequency_min_hz'],c['frequency_hz'])
        self.assertGreater(c['ideal_rc_frequency_max_hz'],c['frequency_hz'])
        for args in ((0,1,1), (1,1,float('nan')), (1,1,1,1,0)):
            with self.assertRaises(ValueError):calculate(*args)

    def test_duplicate_json_pins_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'bad.json';p.write_text('{"pins":{"1":"A","1":"B"}}')
            with self.assertRaisesRegex(ValueError,'Duplicate JSON key'):load_spec(p)

@unittest.skipUnless(os.environ.get('KICAD_INTEGRATION')=='1','Set KICAD_INTEGRATION=1: real KiCad')
class SynthesisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool=KiCad(log='logs/phase3b-tests.jsonl')
        cls.lib=Library(host.share(cls.tool.executable)/'symbols')
        cls.fp=host.share(cls.tool.executable)/'footprints'
        cls.spec=specification();Path('build').mkdir(exist_ok=True)
        cls.root=Path(tempfile.mkdtemp(prefix='phase3b-',dir='build'))
        cls.input=cls.root/'circuit.json';cls.input.write_text(json.dumps(cls.spec))
        cls.sch=cls.root/'flasher.kicad_sch';cls.manifest=generate(cls.input,cls.sch,log='logs/phase3b-tests.jsonl')
        cls.report=verify(cls.input,cls.sch,cls.root/'validation',log='logs/phase3b-tests.jsonl')

    def model(self,spec=None):return validate(spec or deepcopy(self.spec),self.lib,self.fp)
    def reject(self,mutate,pattern='.+'):
        s=deepcopy(self.spec);mutate(s)
        with self.assertRaisesRegex(ValueError,pattern):self.model(s)

    def test_real_555_erc_and_all_endpoints(self):
        r=self.report;self.assertTrue(r['passed']);self.assertEqual(r['erc']['findings'],{'error':0,'warning':0,'exclusion':0})
        self.assertEqual((r['connectivity']['components'],r['connectivity']['pins']),(9,24))
        self.assertEqual(len(r['connectivity']['nets']['TIMING']),4)
        self.assertTrue(r['connectivity']['uuid_instance_paths_verified'])

    def test_generic_wire_tree_and_junctions(self):
        l=route(self.model());self.assertGreater(len(l['junctions']),0)
        for _,a,b in l['wires']:self.assertTrue(a[0]==b[0] or a[1]==b[1])
        a=route(self.model());self.assertEqual(l['wires'],a['wires'])
        s=deepcopy(self.spec)
        for c in s['components']:c.pop('at',None)
        # Automatic grid placement is topology independent; feasibility is checked, not assumed.
        self.assertEqual(len(route(self.model(s))['pins']),26)

    def test_invalid_symbol_pin_and_missing_power(self):
        self.reject(lambda s:s['components'][1].update(symbol='Timer:NOT_REAL'))
        self.reject(lambda s:s['components'][1]['pins'].update({'99':'GND'}),'Invalid pins')
        self.reject(lambda s:s['components'][1]['pins'].pop('8'),'missing connections')
        self.reject(lambda s:s['components'][1]['pins'].update({'8':{'no_connect':'unused'}}),'Missing power')

    def test_illegal_mapping_and_nc_reason(self):
        self.reject(lambda s:s['components'][1]['pins'].update({'3':'UNDECLARED'}),'Illegal net')
        self.reject(lambda s:s['components'][1]['pins'].update({'8':'TIMING'}),'Power pin')
        self.reject(lambda s:s['components'][1]['pins'].update({'3':{'no_connect':''}}))

    def test_undriven_power_and_unjustified_flags(self):
        self.reject(lambda s:s['components'].pop(-1),'Undriven power')
        self.reject(lambda s:s.update(power_sources=[]),'justification')
        self.reject(lambda s:s['power_sources'][0].update(reference='#FLG1',pin='1'),'real connector')

    def test_output_conflicts(self):
        def duplicate(s):
            c=deepcopy(s['components'][1]);c.update(reference='U2',at=[304.8,101.6]);s['components'].append(c)
        self.reject(duplicate,'multiple push-pull')
        self.reject(lambda s:s['components'][1]['pins'].update({'3':'VCC'}),'conflict|Signal output')

    def test_bad_footprints_and_pad_mapping(self):
        self.reject(lambda s:s['components'][1]['footprint'].update(library_id='Package_DIP:NOT_REAL'),'footprint missing')
        self.reject(lambda s:s['components'][1]['footprint']['pad_to_pin'].update({'1':'8'}),'pad-to-symbol')
        self.reject(lambda s:s['components'][1]['footprint'].update(library_id='LED_THT:LED_D5.0mm'),'pad-to-symbol')

    def test_invalid_rotations_and_placements(self):
        self.reject(lambda s:s['components'][1].update(rotation=45))
        self.reject(lambda s:s['components'][1].update(at=[float('nan'),50]))
        s=deepcopy(self.spec);s['components'][2]['at']=s['components'][3]['at']
        with self.assertRaisesRegex(ValueError,'overlap'):route(self.model(s))

    def test_generation_failure_creates_no_native_file(self):
        s=deepcopy(self.spec);s['components'][2]['at']=s['components'][3]['at']
        spec=self.root/'overlap.json';spec.write_text(json.dumps(s));target=self.root/'failure'/'bad.kicad_sch'
        with self.assertRaises(ValueError):generate(spec,target,log='logs/phase3b-tests.jsonl')
        self.assertFalse(target.exists());self.assertFalse(target.parent.exists())

    def test_page_capacity_and_manifest_collision(self):
        s=deepcopy(self.spec);s['components'][1]['at']=[379.73,254]
        with self.assertRaisesRegex(ValueError,'A3 layout capacity'):route(self.model(s))
        target=self.root/'collision.kicad_sch';target.with_suffix('.manifest.json').write_text('preserved')
        with self.assertRaisesRegex(ValueError,'manifest'):generate(self.input,target,log='logs/phase3b-tests.jsonl')
        self.assertFalse(target.exists());self.assertEqual(target.with_suffix('.manifest.json').read_text(),'preserved')

    def test_export_tampering_detected(self):
        for kind in ('net','name','type','value','identity'):
            tree=ET.parse(self.root/'validation/netlist.xml')
            if kind=='net':tree.find('nets/net/node').set('pin','99')
            if kind=='name':tree.find('nets/net/node').set('pinfunction','WRONG')
            if kind=='type':tree.find('nets/net/node').set('pintype','output')
            if kind=='value':tree.find('components/comp/value').text='WRONG'
            if kind=='identity':tree.find('components/comp/tstamps').text='00000000-0000-0000-0000-000000000000'
            p=self.root/(kind+'.xml');tree.write(p)
            with self.subTest(kind=kind),self.assertRaises(ValueError):compare(self.spec,p,self.sch,self.model())

    def test_explicit_no_connects_native_erc(self):
        s=deepcopy(self.spec);j=s['components'][0]
        j.update(symbol='Connector_Generic:Conn_01x04')
        j['pins'].update({'3':{'no_connect':'Reserved connector pin'},'4':{'no_connect':'Reserved connector pin'}})
        j['footprint']={'library_id':'Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical','pad_to_pin':{p:p for p in j['pins']}}
        p=self.root/'nc.json';p.write_text(json.dumps(s));sch=self.root/'nc.kicad_sch'
        generate(p,sch,log='logs/phase3b-tests.jsonl');r=verify(p,sch,self.root/'nc_validation',log='logs/phase3b-tests.jsonl')
        self.assertEqual(r['connectivity']['explicit_no_connects'],[('J1','3'),('J1','4')])

    def test_real_diodes_transistors_and_power_symbols(self):
        s=deepcopy(self.spec)
        s['components'].extend([
            component('Q1','Transistor_BJT:Q_NPN_BCE','NPN',{'1':'DISCH','2':'OUT','3':'GND'},'Package_TO_SOT_THT:TO-92_Inline',[279.4,101.6]),
            component('D2','Device:D','DIODE',{'1':'OUT','2':'GND'},'Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal',[279.4,50.8],180),
            component('#PWR1','power:VCC','VCC',{'1':'VCC'},None,[50.8,127]),
            component('#PWR2','power:GND','GND',{'1':'GND'},None,[50.8,152.4])])
        p=self.root/'mixed.json';p.write_text(json.dumps(s));sch=self.root/'mixed.kicad_sch'
        generate(p,sch,log='logs/phase3b-tests.jsonl');r=verify(p,sch,self.root/'mixed_validation',log='logs/phase3b-tests.jsonl')
        self.assertEqual(r['connectivity']['components'],11)

    def test_global_power_symbol_alias_rejected(self):
        s=deepcopy(self.spec)
        s['components'].append(component('#PWR1','power:VCC','VCC',{'1':'GND'},None,[50.8,127]))
        with self.assertRaisesRegex(ValueError,'Global power'):self.model(s)

    def test_hidden_installed_pins_are_explicit(self):
        symbol=self.lib.resolve('74xx:74ALVC164245')
        hidden={num for num,p in symbol['pins'].items() if p['hidden']}
        self.assertIn('10',hidden);self.assertIn('18',hidden)
        # Rendering exposes actual installed hidden pins, keeping their number/type.
        model=self.model();e=model['entries'][1]
        e['symbol']=symbol;e['component']=deepcopy(e['component']);e['component']['symbol']=symbol['library_id']
        e['component']['pins']={num:'GND' if p['hidden'] else {'no_connect':'Isolated rendering fixture'} for num,p in symbol['pins'].items()}
        # Same-position hidden pins with different nets must fail instead of shorting.
        e['component']['pins']['15']='VCC'
        with self.assertRaisesRegex(ValueError,'Overlapping pin escapes'):route(model)

    def test_hidden_power_pins_native_roundtrip(self):
        symbol=self.lib.resolve('74xx:74ALVC164245');s=deepcopy(self.spec)
        s['nets']=[n for n in s['nets'] if n['kind']=='power']
        pins={num:('GND' if p['name']=='GND' else 'VCC' if p['name'].startswith('V_{CC') else {'no_connect':'Unused in pin-exposure integration fixture'}) for num,p in symbol['pins'].items()}
        s['components']=[deepcopy(s['components'][0]),component('U1',symbol['library_id'],'74ALVC164245',pins,
            'Package_SO:TSSOP-48_6.1x12.5mm_P0.5mm',[152.4,101.6]),*deepcopy(s['components'][-2:])]
        p=self.root/'hidden.json';p.write_text(json.dumps(s));sch=self.root/'hidden.kicad_sch'
        generate(p,sch,log='logs/phase3b-tests.jsonl');r=verify(p,sch,self.root/'hidden_validation',log='logs/phase3b-tests.jsonl')
        self.assertTrue(r['passed']);self.assertEqual(r['connectivity']['pins'],50)
        tree=parse(sch.read_text());definition=next(d for d in children(child(tree,'lib_symbols'),'symbol') if d[1]==symbol['library_id'])
        for unit in children(definition,'symbol'):
            for pin in children(unit,'pin'):self.assertNotIn('hide',pin)

    def test_impossible_route_reports_failure(self):
        from tools.synthesis.layout import _route
        # Closing a foreign net around a terminal is not a licence to short it.
        # Pin-escape overlaps are detected before any file can be published.
        s=deepcopy(self.spec);s['components'][0]['at']=[91.44,50.8]
        s['components'][0]['rotation']=90
        with self.assertRaisesRegex(ValueError,'overlap|Overlapping|route'):
            route(self.model(s))

    def test_capability_assessment_preserves_pcb_gate(self):
        r=assess_schematic(self.input)
        self.assertTrue(r['schematic_model_supported']);self.assertFalse(r['pcb_generation_supported'])
        self.assertFalse(r['routing_supported']);self.assertTrue(r['approval_required'])
        self.assertEqual(r['components_retained'],11)

    def test_multiunit_limit_is_explicit(self):
        self.reject(lambda s:s['components'][1].update(symbol='Amplifier_Operational:LM358'),'single-unit')

    def test_manufacturer_evidence_and_rating_negatives(self):
        # TI's two data sheets are not in this repository; small files stand in for them, with their own hashes.
        record=load_spec(Path(__file__).resolve().parent/'data/ne555/evidence.json')
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        for source in record['sources']:
            file=root/source['file'];file.parent.mkdir(exist_ok=True);file.write_bytes(b'%PDF-1.4 stand-in for '+source['url'].encode())
            source['sha256']=hashlib.sha256(file.read_bytes()).hexdigest()
        r=check_evidence(self.spec,record,root,self.lib)
        self.assertEqual(r['manufacturer_reviewed'][0]['mpn'],'NE555P')
        self.assertEqual(len(r['manufacturer_reviewed'][0]['electrical_type_differences']),2)
        for change in ('missing','rating','pin','difference','hash'):
            bad=deepcopy(record)
            if change=='missing':bad['parts'][0]['datasheet_id']='ABSENT'
            if change=='rating':bad['supply_assumption_v']['maximum']=20
            if change=='pin':bad['parts'][0]['pinout']['8']['accepted_library_names']=['GND']
            if change=='difference':bad['parts'][0]['pinout']['7'].pop('difference_review')
            if change=='hash':bad['sources'][0]['sha256']='0'*64
            with self.subTest(change=change),self.assertRaises(ValueError):check_evidence(self.spec,bad,root,self.lib)
