"""Compare synthetic picks at each level of geometric evidence."""
import hashlib
import unittest
from test_quality_graph import graphics_fixture, inspect, rejected


def data(level):
    p=graphics_fixture()
    g=p['graphics']
    g.update(geometry=level,frame='part_local',precision_mm=1e-5)
    for i,source in enumerate(g['manifest']):
        source['bounds_mm']=[[i,2,3],[i+2,7,8]]
        source['triangles_sha256']=hashlib.sha256(source['instance'].encode()).hexdigest()
        for stage in ['graphics','reopen']:
            pick=p[stage]['picks'][i]
            pick.update(selected_id=i+21,bounds_mm=[list(t) for t in source['bounds_mm']],
                        triangles_sha256=source['triangles_sha256'],frame='part_local')
    return p

class MeshReadings(unittest.TestCase):
    def result(self, packet, stage=None):
        if stage:
            return rejected(self, packet, stage)
        result = inspect(packet)
        self.assertEqual(result['geometry_basis'], packet['graphics']['geometry'])
        self.assertFalse(result['verified_geometry'] or result['manufacturing'])
        return result

    def test_changing_a_label_cannot_upgrade_an_inspection(self):
        for level in ('bounds_checked','triangles_checked'):
            with self.subTest(level=level):
                p=graphics_fixture();p['graphics']['geometry']=level
                self.result(p,'graphics')
    def test_check_selected_instance_id(self):
        for stage,node in [('graphics','graphics'),('reopen','reopen')]:
            for fault in ('bool','duplicate','absent'):
                with self.subTest(stage=stage,fault=fault):
                    p=data('count_only');picks=p[stage]['picks']
                    if fault=='bool':picks[0]['selected_id']=True
                    if fault=='duplicate':picks[1]['selected_id']=21
                    if fault=='absent':picks[-1].pop('selected_id')
                    self.result(p,node)

    def test_both_passes_drop_selection_identifiers(self):
        for level in ('count_only','bounds_checked','triangles_checked'):
            p=data(level)
            for stage in ('graphics','reopen'):
                for pick in p[stage]['picks']:
                    pick.pop('selected_id')
            with self.subTest(level=level):
                rejected=self.result(p,'graphics')
                self.assertIn('实际选中编号',rejected)
    def test_count_only_is_never_a_geometric_release(self):
        p=data('count_only')
        q=self.result(p)
        self.assertTrue(q.get('selection_ids_matched'))
        self.assertFalse(q.get('full_triangles_claimed',True))
        self.assertFalse(q['verified_geometry'])
        p=data('count_only');p['reopen']['picks'][0]['selected_id']=101
        self.result(p,'reopen')
    def test_per_part_geometry_reopen(self):
        for level in ('bounds_checked','triangles_checked'):
            p=data(level)
            p['reopen']['picks'].reverse()
            p['graphics']['picks'][0]['bounds_mm'][0][0]+=1e-7
            if level=='bounds_checked':
                for row in p['graphics']['manifest']+p['graphics']['picks']+p['reopen']['picks']:
                    del row['triangles_sha256']
            self.result(p)
        for fault in ('origin','smaller','inverted','no_source','empty','same_count','wrong_frame',
                      'wrong_digest','no_reading','unit','no_bounds','duplicate_proof','degenerate'):
            for stage,node in [('graphics','graphics'),('reopen','reopen')]:
                with self.subTest(fault=fault,stage=stage):
                    p=data('triangles_checked')
                    pick=p[stage]['picks'][1]
                    if fault=='origin':pick['bounds_mm'][0][0]+=1
                    if fault=='smaller':pick['bounds_mm'][1][2]-=.01
                    if fault=='inverted':pick['bounds_mm'].reverse()
                    if fault=='no_source':p['graphics']['manifest'][1].pop('triangles_sha256');node='graphics'
                    if fault=='empty':pick['bounds_mm']=[]
                    if fault=='same_count':pick['triangles_sha256']='d'*64
                    if fault=='wrong_frame':pick['frame']='assembly'
                    if fault=='wrong_digest':pick['triangles_sha256']='invalid'
                    if fault=='no_reading':del pick['triangles_sha256']
                    if fault=='unit':p['graphics']['frame']='m';node='graphics'
                    if fault=='no_bounds':del pick['bounds_mm']
                    if fault=='duplicate_proof':pick['triangles_sha256']=p[stage]['picks'][0]['triangles_sha256']
                    if fault=='degenerate':pick['bounds_mm'][1]=pick['bounds_mm'][0]
                    self.result(p,node)

    def test_per_part_face_loss_precedes_a_matching_total(self):
        packet = graphics_fixture()
        a, b = packet['reopen']['picks'][:2]
        a['read_faces'], b['read_faces'] = b['read_faces'], a['read_faces']
        self.assertIn(a['path'], rejected(self, packet, 'reopen'))

    def test_preflight_order_and_copy_documents(self):
        packet = graphics_fixture()
        packet['graphics']['preflight_order'].reverse()
        rejected(self, packet, 'graphics')
        packet = graphics_fixture()
        packet['reopen']['picks'] = packet['graphics']['picks']
        rejected(self, packet, 'reopen')
