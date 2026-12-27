"""Opt-in synthesis extensions (2026-12-22): hierarchical capacity and derived (series-fed) power rails.

Defaults must behave exactly as before; the extensions only accept what they claim to.
"""
from copy import deepcopy
import unittest

from tools.kicad_cli import KiCad, host
from tools.schematic.library import Library
from tools.synthesis.model import validate


def part(ref, symbol, pins, footprint):
    return {'reference': ref, 'symbol': symbol, 'value': ref, 'pins': pins,
            'footprint': {'library_id': footprint, 'pad_to_pin': {p: p for p in pins}}}


R0805 = 'Resistor_SMD:R_0805_2012Metric'
HDR2 = 'Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical'


def derived_fixture():
    """J1 supplies VIN/GND; R1 feeds VF from VIN; U1 (TPS7A20) takes VF as its supply input."""
    nets = [{'name': n, 'kind': 'power'} for n in ('VIN', 'GND', 'VF', 'VOUT')] + [{'name': 'EN', 'kind': 'signal'}]
    comps = [
        part('J1', 'Connector_Generic:Conn_01x02', {'1': 'VIN', '2': 'GND'}, HDR2),
        part('R1', 'Device:R', {'1': 'VIN', '2': 'VF'}, R0805),
        part('R2', 'Device:R', {'1': 'VF', '2': 'EN'}, R0805),
        part('R3', 'Device:R', {'1': 'EN', '2': 'GND'}, R0805),
        part('U1', 'Regulator_Linear:TPS7A20xxxDBV', {'1': 'VF', '2': 'GND', '3': 'EN', '4': {'no_connect': 'NC'},
                                                      '5': 'VOUT'}, 'Package_TO_SOT_SMD:SOT-23-5'),
        part('R4', 'Device:R', {'1': 'VOUT', '2': 'GND'}, R0805),
        {'reference': '#FLG1', 'symbol': 'power:PWR_FLAG', 'value': 'PWR_FLAG', 'pins': {'1': 'VIN'}, 'footprint': None},
        {'reference': '#FLG2', 'symbol': 'power:PWR_FLAG', 'value': 'PWR_FLAG', 'pins': {'1': 'GND'}, 'footprint': None},
        {'reference': '#FLG3', 'symbol': 'power:PWR_FLAG', 'value': 'PWR_FLAG', 'pins': {'1': 'VF'}, 'footprint': None},
    ]
    sources = [{'net': 'VIN', 'reference': 'J1', 'pin': '1', 'reason': 'external supply connector'},
               {'net': 'GND', 'reference': 'J1', 'pin': '2', 'reason': 'external supply return'},
               {'net': 'VF', 'reference': 'R1', 'pin': '2', 'reason': 'RC-filtered branch of VIN'}]
    return {'schema_version': 2, 'name': 'derived_fixture', 'nets': nets, 'components': comps,
            'power_sources': sources}


def chain_fixture(count):
    """J1 plus `count` resistors in a chain: count + 1 components, count + 1 nets."""
    nets = [{'name': f'N{i}', 'kind': 'signal'} for i in range(count + 1)]
    comps = [part('J1', 'Connector_Generic:Conn_01x02', {'1': 'N0', '2': f'N{count}'}, HDR2)]
    comps += [part(f'R{i + 1}', 'Device:R', {'1': f'N{i}', '2': f'N{i + 1}'}, R0805) for i in range(count)]
    return {'schema_version': 2, 'name': 'chain_fixture', 'nets': nets, 'components': comps, 'power_sources': []}


class ExtensionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = host.share(KiCad(log='logs/synthesis-extension-tests.jsonl').executable)
        cls.lib = Library(base / 'symbols')
        cls.fp = base / 'footprints'

    def test_default_capacity_unchanged(self):
        spec = chain_fixture(256)          # 257 components and nets
        with self.assertRaises(ValueError):
            validate(spec, self.lib, self.fp, hierarchical=True)
        validate(spec, self.lib, self.fp, hierarchical=True, capacity=512)

    def test_capacity_is_hierarchical_and_not_lowered(self):
        with self.assertRaises(ValueError):
            validate(chain_fixture(3), self.lib, self.fp, capacity=512)
        with self.assertRaises(ValueError):
            validate(chain_fixture(3), self.lib, self.fp, hierarchical=True, capacity=100)

    def test_derived_rail_rejected_by_default(self):
        with self.assertRaisesRegex(ValueError, 'real connector endpoint or physical power output'):
            validate(derived_fixture(), self.lib, self.fp)

    def test_derived_rail_accepted_and_reported(self):
        model = validate(derived_fixture(), self.lib, self.fp, derived_power=True)
        self.assertEqual(model['derived_rails'], {'VF': {'from': 'VIN', 'reference': 'R1', 'symbol': 'Device:R',
                                                         'chain': ['VF', 'VIN']}})

    def test_derived_rail_needs_power_feed(self):
        spec = derived_fixture()
        spec['nets'] = [dict(n, kind='signal') if n['name'] == 'VIN' else n for n in spec['nets']]
        spec['components'] = [c for c in spec['components'] if c['reference'] != '#FLG1']
        spec['power_sources'] = [s for s in spec['power_sources'] if s['net'] != 'VIN']
        with self.assertRaises(ValueError):
            validate(spec, self.lib, self.fp, derived_power=True)

    def test_cyclic_derived_rails_rejected(self):
        spec = derived_fixture()
        # VG fed from VF and VF re-declared as fed from VG: no driven root.
        spec['nets'].append({'name': 'VG', 'kind': 'power'})
        spec['components'].append(part('R5', 'Device:R', {'1': 'VF', '2': 'VG'}, R0805))
        spec['components'].append(part('R6', 'Device:R', {'1': 'VG', '2': 'GND'}, R0805))
        spec['components'].append({'reference': '#FLG4', 'symbol': 'power:PWR_FLAG', 'value': 'PWR_FLAG',
                                   'pins': {'1': 'VG'}, 'footprint': None})
        spec['power_sources'] = [s for s in spec['power_sources'] if s['net'] != 'VF']
        spec['power_sources'] += [{'net': 'VF', 'reference': 'R5', 'pin': '1', 'reason': 'loop'},
                                  {'net': 'VG', 'reference': 'R5', 'pin': '2', 'reason': 'loop'}]
        with self.assertRaisesRegex(ValueError, 'Cyclic derived power rail'):
            validate(spec, self.lib, self.fp, derived_power=True)

    def test_derived_rail_without_driven_root_rejected(self):
        spec = derived_fixture()
        # VIN is no longer a declared source: its flag has no justification and VF has no driven root.
        spec['power_sources'] = [s for s in spec['power_sources'] if s['net'] != 'VIN']
        spec['components'] = [c for c in spec['components'] if c['reference'] != '#FLG1']
        with self.assertRaises(ValueError):
            validate(spec, self.lib, self.fp, derived_power=True)

    def test_series_diode_feeds_derived_rail(self):
        spec = derived_fixture()
        spec['components'] = [part('D1', 'Device:D', {'1': 'VF', '2': 'VIN'}, 'Diode_SMD:D_SMA') if c['reference'] == 'R1'
                              else c for c in spec['components']]
        spec['power_sources'] = [dict(s, reference='D1', pin='1', reason='hold-up diode') if s['net'] == 'VF' else s
                                 for s in spec['power_sources']]
        model = validate(spec, self.lib, self.fp, derived_power=True)
        self.assertEqual(model['derived_rails']['VF']['symbol'], 'Device:D')

    def test_non_series_part_cannot_derive(self):
        spec = derived_fixture()
        spec['power_sources'] = [s for s in spec['power_sources'] if s['net'] != 'VF']
        spec['power_sources'].append({'net': 'VF', 'reference': 'U1', 'pin': '1', 'reason': 'not a series element'})
        with self.assertRaises(ValueError):
            validate(spec, self.lib, self.fp, derived_power=True)


class ReadableSheetTests(unittest.TestCase):
    """On hierarchical sheets no wire may cross a chip's or connector's drawn body, or the flag of a supply label (r24, 2026-12-22)."""
    @classmethod
    def setUpClass(cls):
        base = host.share(KiCad(log='logs/synthesis-extension-tests.jsonl').executable)
        cls.model = staticmethod(lambda spec: validate(spec, Library(base / 'symbols'), base / 'footprints'))

    def crossings(self, hierarchical):
        from tools.synthesis.layout import route
        spec = {'schema_version': 2, 'name': 'body', 'power_sources': [], 'nets': [{'name': n, 'kind': 'signal'} for n in ('A', 'B', 'C', 'D')],
                'components': [part('J1', 'Connector_Generic:Conn_01x04', {'1': 'A', '2': 'B', '3': 'C', '4': 'D'},
                                    'Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical'),
                               part('R1', 'Device:R', {'1': 'A', '2': 'B'}, R0805), part('R2', 'Device:R', {'1': 'B', '2': 'C'}, R0805),
                               part('R3', 'Device:R', {'1': 'C', '2': 'D'}, R0805), part('R4', 'Device:R', {'1': 'D', '2': 'A'}, R0805)]}
        # R4 stands below J1, R1 to its right: the short way between them is through J1's body
        for ref, at in (('J1', [101.6, 50.8]), ('R1', [152.4, 50.8]), ('R2', [152.4, 101.6]), ('R3', [203.2, 50.8]), ('R4', [101.6, 101.6])):
            next(c for c in spec['components'] if c['reference'] == ref)['at'] = at
        model = self.model(spec)
        if hierarchical:
            model['hierarchical_layout'] = True
        inside = lambda p: 100.4 < p[0] < 102.8 and 47.0 < p[1] < 57.1          # J1's drawn rectangle
        return [(a, b) for _, a, b in route(model)['wires'] if inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)) or inside(a) or inside(b)]

    def test_no_wire_through_a_connector_body(self):
        self.assertEqual(self.crossings(True), [])


class ManySheetTests(unittest.TestCase):
    """More than 32 sheets (2026-12-23, four-channel board): opt-in, on a root sheet large enough."""
    def test_opt_in_and_real_netlist(self):
        import tempfile
        from pathlib import Path
        from tools.synthesis.hierarchy import partition, generate, compare
        tool = KiCad(log='logs/synthesis-extension-tests.jsonl')
        base = host.share(tool.executable)
        spec = chain_fixture(33)
        sheets = [{'name': f'S{i}', 'references': [c['reference']], 'notes': []} for i, c in enumerate(spec['components'])]          # 34 sheets
        roots = (Library(base / 'symbols'), base / 'footprints')
        with self.assertRaisesRegex(ValueError, 'Need 1..32 sheets'):
            partition(spec, sheets, *roots)
        with self.assertRaisesRegex(ValueError, 'opt-in'):
            partition(spec, sheets, *roots, max_sheets=65)
        with tempfile.TemporaryDirectory(prefix='many-', dir='build') as folder:
            out = Path(folder)
            with self.assertRaisesRegex(ValueError, 'Root sheet too small'):
                generate(spec, sheets, out / 'a2', base / 'symbols', base / 'footprints', project='many', max_sheets=64)
            model, manifest = generate(spec, sheets, out / 'a0', base / 'symbols', base / 'footprints', project='many', max_sheets=64, root_paper='A0')
            self.assertEqual(tool.erc(out / 'a0/many.kicad_sch', out / 'erc.json')['findings'], {'error': 0, 'warning': 0, 'exclusion': 0})
            tool.netlist(out / 'a0/many.kicad_sch', out / 'netlist.xml')
            self.assertTrue(compare(spec, model, out / 'netlist.xml', manifest)['passed'])


if __name__ == '__main__':
    unittest.main()
