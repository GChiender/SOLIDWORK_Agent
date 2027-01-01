"""Synthetic strand geometry, contact, tension and motion observations."""
import json
import unittest
from test_quality_graph import engineering_fixture, attach_bill, inspect, rejected


class CableReadbacks(unittest.TestCase):
    def read(self, packet, expected=None):
        if expected:
            return rejected(self, packet, expected)
        result = inspect(packet)
        self.assertFalse(result['verified_geometry'] or result['manufacturing'])
        return result

    def test_assembly_requires_individual_strands(self):
        a=engineering_fixture('assembly')
        a.pop('cable')
        self.read(a,'cable')

    def test_geometric_check_isolated_from_drive(self):
        p=engineering_fixture('assembly')
        q={k:p[k] for k in ('source','model','revision','cable')}
        q.update(scope='cable')
        q['source']['kind']='mesh'
        for row in q['cable']['paths']:
            for k in ('preload_n','samples','bends','limit_sha256','min_radius_mm'):
                row.pop(k)
        r=self.read(q)
        self.assertEqual(r['scope'],'cable')
        self.assertEqual(r['checked'],['source','cable'])
        self.assertEqual(r['strands_compared'],2)
        q['drive_claim']=True
        self.read(q,'source')
        del q['drive_claim']
        q['scope']='reference'
        self.read(q,'source')

    def test_shape_and_seating_cannot_be_faked_with_mesh_counts(self):
        for fault in ('split','bool','open','winding','volume','triangle','self_crossing','touching_shell',
                      'two_same','wrong_j','other_revision','coincident_sites','bad_contact','duplicate_feature',
                      'string_id','extra_count','detached','supply_swap','same_hidden','no_source'):
            with self.subTest(fault=fault):
                p=engineering_fixture('assembly')
                cable=p['cable'];a,b=cable['paths'];sites=b['contacts']
                if fault=='split':a['closed_sets']=2
                if fault=='bool':a['closed_sets']=True
                if fault=='open':a['watertight']=False
                if fault=='winding':b['oriented']=False
                if fault=='volume':b['volume_mm3']=-1
                if fault=='triangle':b['min_area_mm2']=0
                if fault=='self_crossing':a['self_intersections']=3
                if fault=='touching_shell':a['forbidden_crossings']=1
                if fault=='two_same':b['id']=a['id']
                if fault=='wrong_j':a['joint']='joint-B'
                if fault=='other_revision':cable['source_sha256']='3'*64
                if fault=='coincident_sites':sites[1].update(point_mm=sites[0]['point_mm'],carrier_mm=sites[0]['carrier_mm'])
                if fault=='bad_contact':sites[1]['part']='missing'
                if fault=='duplicate_feature':sites[2]['feature']=a['contacts'][2]['feature']
                if fault=='string_id':cable['expected_ids'][1]=dict()
                if fault=='extra_count':cable['count']=True
                if fault=='detached':sites[2]['point_mm'][2]+=1
                if fault=='supply_swap':b['motor_path']=b['output_path']
                if fault=='same_hidden':a['id']=cable['expected_ids'][0]='other'
                if fault=='no_source':del cable['evidence_sha256']
                r=self.read(p,'cable')
                if fault=='split':self.assertIn('绳体分段',r)
                if fault=='detached':self.assertIn('绳端悬空',r)

    def test_tension_and_bend_readings_are_bound_to_every_strand(self):
        p=engineering_fixture('assembly')
        p['cable']['paths'].reverse()
        r=self.read(p)
        with self.subTest(fault='control'):
            self.assertEqual((r.get('strands_compared'),r.get('cable_samples')),(2,10))
            self.assertEqual(r['scope'],'assembly')
        for fault in ('unsourced','limit','negative','unknown_station','wrong_groove','no_samples','wrong_angle',
                      'tension_drop','derailed','wrong_phase','bending','omit_guide','missing_route',
                      'overclaim_preload','overclaim_bend','reverse_order'):
            with self.subTest(fault=fault):
                p=engineering_fixture('assembly')
                a=p['cable']['paths'][0];s=a['samples'][2]
                if fault=='unsourced':a['limit_sha256']='?'
                if fault=='limit':a['min_radius_mm']=4
                if fault=='negative':a['preload_n']=-4
                if fault=='unknown_station':a['position']='E9'
                if fault=='wrong_groove':a['bends'][1]['feature']='unseen'
                if fault=='no_samples':a['samples'].pop()
                if fault=='wrong_angle':s['readback_rad']+=.3
                if fault=='tension_drop':s['tension_n']=0
                if fault=='derailed':s['in_groove']=False
                if fault=='wrong_phase':s['phase']='home'
                if fault=='bending':s['radius_mm']=2
                if fault=='omit_guide':a['bends'].pop()
                if fault=='missing_route':del a['contacts']
                if fault=='overclaim_preload':p['drive']['preload_n']=9
                if fault=='overclaim_bend':p['drive']['min_bend_margin_mm']=1.1
                if fault=='reverse_order':a['contacts'].reverse()
                self.read(p,'cable')

    def test_direct_drive_has_no_cable_inputs(self):
        p=engineering_fixture('assembly')
        d=p['drive'];bill=json.loads(d['bom_text'])
        d['type']=bill['units'][0]['type']='direct'
        bill['units'][0].pop('cable_ids')
        attach_bill(p,bill)
        for k in ('cables','routed','preload_n','min_bend_margin_mm','derailments','slack_events'):
            del d[k]
        self.read(p,'cable')
        del p['cable']
        for case in p['loadpath']['cases']:
            case['outputs']=[]
        r=self.read(p)
        self.assertNotIn('strands_compared',r)
        self.assertEqual(r['scope'],'assembly')

    def test_geometry_may_omit_tension_but_must_not_discard_a_reported_failure(self):
        p=engineering_fixture('assembly')
        base={k:p[k] for k in ('model','source','revision','cable')}
        base.update(scope='cable',source=dict(base['source'],kind='mesh'))
        self.assertEqual(self.read(base)['scope'],'cable')
        for change in ('zero_tension','derailed','negative_preload','negative_margin','missing_tension',
                       'invalid_sample','bad_bend','zero_radius'):
            with self.subTest(fault=change):
                q=json.loads(json.dumps(base));c=q['cable']['paths'][0]
                a=c['samples'][0]
                if change=='zero_tension':a['tension_n']=0
                if change=='derailed':a['in_groove']=False
                if change=='negative_preload':c['preload_n']=-5
                if change=='negative_margin':a['radius_mm']=c['min_radius_mm']
                if change=='missing_tension':a.pop('tension_n')
                if change=='invalid_sample':c['samples']=True
                if change=='bad_bend':c['bends'][1]['radius_mm']=.2
                if change=='zero_radius':a['radius_mm']=0
                self.read(q,'cable')
