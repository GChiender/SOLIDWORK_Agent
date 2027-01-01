"""Synthetic consistency checks for submitted horizontal-floor load records."""
import unittest
from test_quality_graph import engineering_fixture, inspect, rejected


class EnvelopeCases(unittest.TestCase):
    def check(self, data, fail=True):
        if fail:
            return rejected(self, data, 'loadpath')
        result = inspect(data)
        self.assertEqual(result['cases_compared'], 3)
        self.assertAlmostEqual(result['min_edge_margin_nm'], 3.81, places=8)
        self.assertAlmostEqual(result['min_pressure_margin_mpa'], 2.5, places=8)
        self.assertFalse(result['load_certified'])
        return result

    def test_per_case_minimum(self):
        p=engineering_fixture('assembly')
        p['loadpath']['cases'].reverse()
        r=self.check(p,False)
        self.assertEqual(r['limiting_case'],'decel-X')
        self.assertAlmostEqual(r['min_strand_margin_n'],3)
    def test_invented_load_summary_and_sign(self):
        for fault in ('no_cases','case_boolean','no_brake','no_extension','id','missing_basis','negative_distance',
                      'inflated','tip','bearing','pressure','under_pressure','stress','wrong_part','rating',
                      'missing_face','missing_direction','reaction','missing_strength','no_brake_input',
                      'no_result','missing_cable','duplicate_cable','strand','negative_radius','direction_flip',
                      'sign_bool','torque','one_unknown','missing_loads','wrong_joint','wrong_limit','borrowed'):
            with self.subTest(change=fault):
                p=engineering_fixture('assembly')
                d=p['loadpath'];s,b,x=d['cases'];z=b['connections'][0]
                rope=b['outputs'][0];a,c=rope['lines']
                if fault=='no_cases':d.pop('cases')
                if fault=='case_boolean':d['load_cases']=True
                if fault=='no_brake':b['kind']='static'
                if fault=='no_extension':x['kind']='static'
                if fault=='id':s['id']=b['id'].upper()
                if fault=='missing_basis':x['basis_sha256']=''
                if fault=='negative_distance':b['edge_distance_mm']=-1
                if fault=='inflated':d['resisting_moment_margin_nm']=9
                if fault=='tip':b['outward_accel_m_s2']=1
                if fault=='bearing':z['bearing_n']=21
                if fault=='pressure':z['normal_n']=15
                if fault=='under_pressure':z['area_mm2']=.1
                if fault=='stress':z['stress_mpa']=5
                if fault=='wrong_part':z['path']='ghost'
                if fault=='rating':z['allowable_basis']='peak_motor'
                if fault=='missing_face':z['face']=''
                if fault=='missing_direction':b['edge']=''
                if fault=='reaction':z['bearing_n']=-3
                if fault=='missing_strength':del z['rating_sha256']
                if fault=='no_brake_input':b['outward_accel_m_s2']=0
                if fault=='no_result':b.pop('connections')
                if fault=='missing_cable':rope['lines'].pop()
                if fault=='duplicate_cable':a['id']=c['id']
                if fault=='strand':a['tension_n']=10
                if fault=='negative_radius':a['pitch_mm']=-20
                if fault=='direction_flip':a['direction']=-1
                if fault=='sign_bool':a['direction']=True
                if fault=='torque':rope['required_nm']=-.04
                if fault=='one_unknown':a['working_limit_n']=None
                if fault=='missing_loads':b['outputs']=[]
                if fault=='wrong_joint':rope['joint']='joint-B'
                if fault=='wrong_limit':x['outputs'][0]['lines'][0]['rating_sha256']='a'
                if fault=='borrowed':d['material_sha256']=p['source']['sha256']
                self.check(p)
