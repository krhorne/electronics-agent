"""Codex-authored 555 design specification, not a natural-language parser."""
import json
from pathlib import Path

ROOT=Path('projects/phase3b_555')
R='Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal'
C='Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm'
def component(ref,symbol,value,pins,footprint,at,rotation=0):
    return {'reference':ref,'symbol':symbol,'value':value,'pins':pins,'at':at,'rotation':rotation,
            'footprint':None if footprint is None else {'library_id':footprint,'pad_to_pin':{p:p for p in pins}}}

def specification():
    return {'schema_version':2,'name':'phase3b_555','description':'5 V NE555P astable LED flasher; schematic experiment only',
            'nets':[{'name':s,'kind':'power' if s in ('VCC','GND') else 'signal'} for s in ('VCC','GND','DISCH','TIMING','CONT','OUT','LED_A')],
            'components':[
                component('J1','Connector_Generic:Conn_01x02','5V_IN',{'1':'VCC','2':'GND'},'Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical',[50.8,50.8]),
                component('U1','Timer:NE555P','NE555P',{'1':'GND','2':'TIMING','3':'OUT','4':'VCC','5':'CONT','6':'TIMING','7':'DISCH','8':'VCC'},'Package_DIP:DIP-8_W7.62mm',[152.4,101.6]),
                component('R1','Device:R','10k',{'1':'VCC','2':'DISCH'},R,[91.44,60.96]),
                component('R2','Device:R','68k',{'1':'DISCH','2':'TIMING'},R,[91.44,86.36]),
                component('C1','Device:C_Polarized','10u',{'1':'TIMING','2':'GND'},'Capacitor_THT:CP_Radial_D5.0mm_P2.00mm',[91.44,119.38]),
                component('C2','Device:C','10n',{'1':'CONT','2':'GND'},C,[177.8,60.96]),
                component('C3','Device:C','100n',{'1':'VCC','2':'GND'},C,[213.36,60.96]),
                component('R3','Device:R','1k',{'1':'VCC','2':'LED_A'},R,[228.6,83.82]),
                component('D1','Device:LED','LED',{'1':'OUT','2':'LED_A'},'LED_THT:LED_D5.0mm',[228.6,106.68],90),
                component('#FLG1','power:PWR_FLAG','PWR_FLAG',{'1':'VCC'},None,[50.8,76.2]),
                component('#FLG2','power:PWR_FLAG','PWR_FLAG',{'1':'GND'},None,[50.8,101.6])],
            'power_sources':[{'net':'VCC','reference':'J1','pin':'1','reason':'External regulated 5 V supply assumed at J1.1; PWR_FLAG models this source, not an added regulator.'},
                             {'net':'GND','reference':'J1','pin':'2','reason':'External supply return at J1.2 provides ground reference.'}]}

def calculate(ra=10000,rb=68000,c=10e-6,r_tol=.05,c_tol=.2):
    if any(type(v) not in (int,float) or not __import__('math').isfinite(v) for v in (ra,rb,c,r_tol,c_tol)) or min(ra,rb,c)<=0 or not 0<=r_tol<1 or not 0<=c_tol<1:
        raise ValueError('Invalid timing calculation')
    high=.693*(ra+rb)*c;low=.693*rb*c;period=high+low
    return {'high_s':high,'low_s':low,'period_s':period,'frequency_hz':1/period,
            'led_on_duty':low/period,'ideal_rc_frequency_min_hz':1/(period*(1+r_tol)*(1+c_tol)),
            'ideal_rc_frequency_max_hz':1/(period*(1-r_tol)*(1-c_tol)),
            'basis':'Ideal datasheet astable equations, assumed R ±5% and C ±20%; excludes IC threshold, leakage and temperature errors',
            'led_current_nominal_a':(5-2-.1)/1000,'led_current_assumed_min_a':(4.75-2.2-.35)/1050,
            'led_current_assumed_max_a':(5.25-1.8)/950,'led_resistor_short_fault_power_w':5.25**2/950,
            'ra_discharge_max_current_a':5.25/(ra*(1-r_tol)),'ra_max_power_w':5.25**2/(ra*(1-r_tol)),
            'supply_margin_above_ic_min_v':4.75-4.5,'supply_margin_below_ic_max_v':16-5.25}

if __name__=='__main__':
    ROOT.mkdir(parents=True,exist_ok=True)
    for name,value in (('circuit.json',specification()),('calculations.json',calculate())):
        with (ROOT/name).open('x',encoding='utf-8') as stream:json.dump(value,stream,indent=2);stream.write('\n')
