"""Synthetic interfaces with separate mechanical and coordinate-only frames."""
import json
import unittest
from test_quality_graph import inspect, rejected


def fixture():
    def frame(role,name,y):
        return dict(name=name,role=role,origin_mm=[0,y,0],axes=[[1,0,0],[0,0,1],[0,-1,0]],
                    has_visual=role!='tool')
    rows=[frame('parent','relative',0),frame('flange','seat',-2),frame('tool','tcp',-5)]
    def part(k,origin):
        return dict(id=k,frame=origin,volume_mm3=8,faces=12,raw_open_edges=0,merged_open_edges=0,
                    max_shift_mm=0,merge_mm=0,multiple_edges=0,duplicates=0,outward=True,
                    self_crossings=0,evidence_sha256=('3' if origin=='seat' else '4')*64)
    def rim(k,x,d):return dict(id=k,center_mm=[x,0],diameter_mm=d)
    rings=[rim('A',3,2),rim('B',-3,2)]
    def copy(x):return json.loads(json.dumps(x))
    return dict(scope='interface',model='sample',joint='axis-A',revision='demo',
         source=dict(model='sample',revision='demo',kind='mesh',units='mm',sha256='1'*64),
         datum=dict(revision='demo',evidence_sha256='2'*64,source_sha256='1'*64,
                    precision_mm=.0001,precision_rotation=1e-8,frame='relative',
                    joint='axis-A',reference=rows,measured=copy(rows)),
         interface=dict(revision='demo',evidence_sha256='5'*64,source_sha256='1'*64,
                        control_touch_mm3=0,control_overlap_mm3=1,control_contained_mm3=1,
                        bodies=[part('plate','relative'),part('adaptor','seat')],
                        patterns=[dict(body='adaptor',axes='XZ',precision_mm=1e-5,
                                       reference=rings,measured=copy(rings))],
                        pairs=[dict(first='plate',second='adaptor',first_mm3=8,second_mm3=8,
                                    common_mm3=0,positive=False,input_sha256='6'*64)]))


class ContactAudit(unittest.TestCase):
    def read(self, packet, stage=None):
        if stage:
            return rejected(self, packet, stage)
        result = inspect(packet)
        self.assertFalse(result['manufacturing'] or result['verified_geometry'])
        return result

    def test_role_and_geometry(self):
        p=fixture()
        p['datum']['measured'].reverse()
        p['interface']['patterns'][0]['measured'].reverse()
        r=self.read(p)
        self.assertEqual(r['checked'],['source','datum','interface'])
        self.assertEqual((r['datums_compared'],r['rims_compared'],r['pairs_compared']),(3,2,1))
        self.assertFalse(r['assembly_verified'])
    def test_no_tool_body_or_transpose(self):
        for name in ('tool','basis','mirror','drift','missing','location','side','source','bad_role',
                     'reference_rot','unknown_unit','claim','crossed_scope'):
            with self.subTest(change=name):
                p=fixture();d=p['datum'];a,b,c=d['measured']
                if name=='tool':c['has_visual']=True
                if name=='basis':b['axes']=[list(axis) for axis in zip(*b['axes'])]
                if name=='mirror':a['axes'][0][0]=-1
                if name=='drift':c['origin_mm'][1]+=.01
                if name=='missing':d['measured'].pop()
                if name=='location':b['origin_mm']=c['origin_mm']
                if name=='side':d['joint']='axis-B'
                if name=='source':d['source_sha256']='c'*64
                if name=='bad_role':c['role']='flange'
                if name=='reference_rot':d['reference'][0]['axes'][1][2]=0
                if name=='unknown_unit':p['source']['units']='m'
                if name=='claim':p['drive_claim']=True
                if name=='crossed_scope':p['scope']='reference'
                self.read(p,'source' if name in ('unknown_unit','claim','crossed_scope') else 'datum')
    def test_static_overlap_and_missing_stations(self):
        for name in ('swap','absent','extra','size','false','positive','bad_volume','nan','self','pairs',
                     'no_evidence','tool_part','moved','bad_mesh','axis','control','duplicate','untracked_merge',
                     'mixed_revision','bool','outside'):
            with self.subTest(change=name):
                p=fixture();x=p['interface'];a=x['bodies'][0];pair=x['pairs'][0];g=x['patterns'][0]
                first,other=g['measured']
                if name=='swap':first['center_mm']=other['center_mm']
                if name=='absent':g['measured'].pop()
                if name=='extra':g['measured'].append(first)
                if name=='size':first['diameter_mm']+=.1
                if name=='false':pair['positive']=True
                if name=='positive':pair.update(common_mm3=.00001,positive=True)
                if name=='bad_volume':pair['first_mm3']=7
                if name=='nan':pair['common_mm3']='NAN'
                if name=='self':pair['second']='plate'
                if name=='pairs':x['pairs']=[]
                if name=='no_evidence':del a['evidence_sha256']
                if name=='tool_part':a['frame']='tcp'
                if name=='moved':a['max_shift_mm']=.001
                if name=='bad_mesh':a['multiple_edges']=2
                if name=='axis':g['axes']='XX'
                if name=='control':x['control_touch_mm3']=.1
                if name=='duplicate':a['duplicates']=True
                if name=='untracked_merge':a['raw_open_edges']=2
                if name=='mixed_revision':x['revision']='old'
                if name=='bool':pair['positive']=0
                if name=='outside':g['body']='not-there'
                r=self.read(p,'interface')
                if name=='positive':self.assertIn('接口实体穿透',r)
