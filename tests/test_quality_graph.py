"""Synthetic, offline checks of occurrence paths, bore spans and pairwise measurements."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("assembly_checks", Path(__file__).resolve().parents[1] / "agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


def occurrence_example():
    root='fixture'
    g=[dict(path=[root],product=root,children=2)]
    group=dict(product='actuator',solids=3,faces=24)
    parts=[dict(path=[root,'unit:'+str(i)],definition='1',labels=[10,i])for i in (1,2)]
    a=dict(definitions={'1':group},groups=g,instances=parts,sha256='a'*64)
    b=json.loads(json.dumps(a))
    b['definitions']={'5':group.copy()}
    for i,r in enumerate(b['instances']):
        r.update(definition='5',labels=[1,i+1])
    return dict(model='sample',scope='structure',revision='unit',
                source=dict(model='sample',revision='unit',sha256='a'*64,kind='step',units='mm'),
                structure=dict(revision='unit',evidence_sha256='b'*64,reference_sha256='c'*64,
                               definitions=1,instances=2,groups=1,definition_solids=3,installed_solids=6,
                               source_tree=a,read_tree=b))


class PlacementAudit(unittest.TestCase):
    def sample(self):
        p=occurrence_example()
        s=p['structure']
        s['coordinates']=dict(frame='assembly',units='mm',precision_mm=1e-8,precision_rotation=1e-10)
        for k in ('source_tree','read_tree'):
            left,right=s[k]['instances']
            left['location']=[1,0,0,-3,0,1,0,2,0,0,1,0]
            right['location']=[0,-1,0,3,1,0,0,2,0,0,1,0]
        return p

    def evaluate(self,p):
        with self.assertRaises(agent.Unavailable):
            agent.inspect_structure(p['structure'],p)

    def test_wrong_occurrence_pose(self):
        for change in ('swap','rotation','duplicate','flip','scale','short','partial','boolean','undeclared','units','first'):
            with self.subTest(change=change):
                p=self.sample()
                s=p['structure']
                rows=s['read_tree']['instances']
                x,y=(v['location'] for v in rows)
                if change=='swap':
                    rows[0]['location'],rows[1]['location']=y,x
                if change=='rotation':x[0:3],x[4:7]=y[0:3],y[4:7]
                if change=='duplicate':rows[1]['location']=x
                if change=='flip':
                    x[10]=-1
                    s['source_tree']['instances'][0]['location'][10]=-1
                if change=='scale':
                    x[0]=2
                    s['source_tree']['instances'][0]['location'][0]=2
                if change=='short':x.pop()
                if change=='partial':rows[0].pop('location')
                if change=='boolean':x[4]=False
                if change=='undeclared':s.pop('coordinates')
                if change=='units':s['coordinates']['units']='m'
                if change=='first':s['source_tree']['instances'][0].pop('location')
                self.evaluate(p)

    def test_consistent_label_prefix(self):
        p=self.sample()
        p['structure']['read_tree']['instances'][1]['labels'][0]=42
        self.evaluate(p)
        p=self.sample()
        for k in ('source_tree','read_tree'):
            s=p['structure']
            s['groups']=3
            tree=s[k]
            for i,part in enumerate(tree['instances']):
                part['path'].insert(1,'branch'+str(i))
                part['labels'].insert(1,9)
                tree['groups'].append(dict(path=part['path'][:-1],product='branch',children=1))
        self.evaluate(p)

    def test_location_comparison_is_explicit_and_order_independent(self):
        p=self.sample()
        p['structure']['read_tree']['instances'].reverse()
        p['structure']['read_tree']['instances'][0]['location'][3]+=1e-11
        for packet in (p,occurrence_example()):
            self.assertIsNone(agent.inspect_structure(packet['structure'],packet))

    def test_unique_definition_and_occurrence_counts(self):
        p = self.sample()
        p['structure']['installed_solids'] = 3
        self.evaluate(p)
        p = self.sample()
        p['structure']['read_tree']['instances'][0]['definition'] = 'missing'
        self.evaluate(p)


def bore_packet():
    def segment(axis,center,r,a,b,i):
        return dict(axis=axis,center_mm=center,radius_mm=r,span_mm=[a,b],wall='internal',
                    basis='mesh_vertices',support=[i,i+1])
    ref=[segment('Z',dict(X=0,Y=4),3,5,10,0),
         segment('Z',dict(X=0,Y=4),2,0,5,2),
         segment('X',dict(Y=1,Z=0),1,1,4,4)]
    step=json.loads(json.dumps(ref[::-1]))
    for i,w in enumerate(step):
        w.update(basis='step_cylinder',support=[i+10])
    return dict(joint='J', frame='part', source=dict(sha256='a'*64),
                bores=dict(reference_sha256='c'*64, component='J/seat',
                           reference_frame='part',measured_frame='part',
                           expected=3,reference=ref,measured=step))


def sweep_packet():
    paths=['base','moving/plate','moving/pad']
    grid=[0,.1,.2,.3]
    pairs=[]
    for i,j in [(0,1),(0,2),(1,2)]:
        pairs.append(dict(a=paths[i],b=paths[j],intent='check_overlap' if j==2 else 'free',
                          samples=[dict(angle_rad=x,overlap_mm3=0,separation_mm=.5 if j==1 else 0)
                                   for x in (grid if i==0 else [0])]))
    return dict(axis_basis_sha256='9'*64,
                           lower_rad=0,upper_rad=.3,home_rad=0,angles_rad=grid,
                           control_overlap_mm3=50,control_touch_mm3=0,control_touch_distance_mm=0,
                           bodies=[dict(path=p,group='fixed' if i==0 else 'moving',sha256='a'*64)
                                   for i,p in enumerate(paths)],pairs=pairs)


class BoreWalls(unittest.TestCase):
    def test_order_is_independent(self):
        p = bore_packet()
        self.assertIsNone(agent.inspect_bores(p['bores'], p))

    def test_distinct_failure_modes(self):
        for change, message in [('missing','缺项'),('swap','孔轴坐标'),('depth','孔段深度')]:
            with self.subTest(change=change):
                p = bore_packet()
                items = p['bores']['measured']
                if change == 'missing':
                    items.pop()
                elif change == 'swap':
                    items[0]['center_mm'] = {'Y':0,'Z':1}
                else:
                    items[1]['span_mm'] = [0,4]
                with self.assertRaisesRegex(agent.Unavailable, message):
                    agent.inspect_bores(p['bores'], p)

    def test_face_provenance_and_units(self):
        for patch in (dict(wall='external'), dict(basis='slice_fit'), dict(support=[]),
                      dict(support=[11]), dict(support=[8,8]),dict(radius_mm=False),
                      dict(radius_mm=float('nan')),dict(span_mm=[0,0]),dict(axis='XX')):
            with self.subTest(patch=patch):
                p = bore_packet()
                p['bores']['measured'][0].update(patch)
                with self.assertRaises(agent.Unavailable):
                    agent.inspect_bores(p['bores'], p)

    def test_frame_and_reference(self):
        for patch in (dict(reference_sha256='a'*64), dict(component='K/seat'),
                      dict(measured_frame='other'),dict(expected=True)):
            p = bore_packet()
            p['bores'].update(patch)
            with self.assertRaises(agent.Unavailable):
                agent.inspect_bores(p['bores'], p)


class SampledInterference(unittest.TestCase):
    def test_nonzero_intersection_overrides_summary(self):
        s = sweep_packet()
        s['penetrations'] = 0
        s['pairs'][1]['samples'][1]['overlap_mm3'] = .25
        with self.assertRaisesRegex(agent.Unavailable, '穿透.*0.1 rad'):
            agent.inspect_sweep(s)

    def test_endpoints_pair_coverage_and_touch(self):
        for change in ('ok','touch','omit','dupe','missing','unsorted','end','free',
                       'floating','static','direction','summary','control'):
            with self.subTest(change=change):
                s = sweep_packet()
                p = s['pairs']
                if change == 'omit': p.pop()
                if change == 'dupe': p[1] = p[0]
                if change == 'missing': p[0]['samples'].pop()
                if change == 'unsorted': s['angles_rad'].reverse()
                if change == 'end': s['upper_rad'] = .4
                if change == 'free': p[0]['samples'][2]['separation_mm'] = 0
                if change in ('touch','floating'): p[2]['intent'] = 'touch'
                if change == 'floating': p[2]['samples'][0]['separation_mm'] = .1
                if change == 'static': p[2]['samples'][0]['angle_rad'] = .2
                if change == 'direction': s['bodies'][0]['group'] = 'moving'
                if change == 'summary': s['penetrations'] = 1
                if change == 'control': s['control_overlap_mm3'] = 0
                if change in ('ok','touch'):
                    self.assertIsNone(agent.inspect_sweep(s))
                else:
                    with self.assertRaises(agent.Unavailable):
                        agent.inspect_sweep(s)
