"""Synthetic, offline checks of occurrence paths, bore spans and pairwise measurements."""
import hashlib
import importlib.util
import math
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

def inspect(packet):
    """Use a fixed, independent joint list for the synthetic examples."""
    return agent.inspect_measurements(packet, joints=('joint-A', 'axis-A'),
                                      known_sources={'0'*64: 'different-model'})


def rejected(test, packet, stage):
    with test.assertRaisesRegex(agent.Unavailable, '^' + stage + ' ') as err:
        inspect(packet)
    return str(err.exception)


def engineering_fixture(scope='joint'):
    """Small synthetic hinge, for routing only. It is not a robot or a CAD receipt."""
    h='8'*64
    sample=dict(model='sample',scope=scope,revision='demo',joint='joint-A',assembly='mock',
        source=dict(model='sample',revision='demo',sha256=h,kind='drawing',units='mm'),
        select=dict(component_paths=['joint/fixed','joint/output','joint/support'],expected=3,
                    picked=3,isolated=3,graphic_proxies=0,orphan_instances=0,
                    fixed_path='joint/fixed',output_path='joint/output'),
        drive=dict(actuators=1,matched_actuators=1,guessed_parts=0,missing_paths=0,
                   source_model='sample',bom_sha256=h,type='cable',verified_inputs=1,verified_outputs=1,
                   cables=2,routed=2,preload_n=5,min_bend_margin_mm=1,slack_events=0,derailments=0),
        features=dict(parts=3,checked=3,editable_parts=2,supplier_parts=1,required_features=8,
                      verified_features=8,missing_sections=0,failed_features=0,proxy_bodies=0,
                      open_profiles=0,sectioned_parts=3,unexplained_sections=0,
                      volume_outliers=0,comparison_basis_sha256=h),
        pose=dict(instances=3,matched=3,mirrored=0,mismatched=0,
                  joint_axes=1,checked_axes=1,axis_errors=0,unit_errors=0),
        fits=dict(interfaces=2,checked_interfaces=2,holes=6,checked_holes=6,bottomed=0,
                  misaligned=0,floating=0,missing_support=0,wrong_hole_types=0,
                  min_engagement_mm=1,min_bottom_margin_mm=.5,min_radial_margin_mm=.1),
        mates=dict(required_dof=1,measured_dof=1,mate_errors=0,unconstrained_parts=0,
                   locked_outputs=0,unexpected_dof=0,limited_axes=1,unresolved_parts=0),
        motion=dict(axes=1,tested_axes=1,home=1,lower_limit=1,upper_limit=1,interior=1,return_home=1,
                    out_of_bounds_rejected=1,min_free_clearance_mm=.5,penetrations=0,
                    floating=0,failed_poses=0,unclassified_contacts=0,collision_control_detected=True),
        install=dict(ports=2,gauge_passes=2,fasteners=6,tool_passes=6,blocked_paths=0,
                     dependency_cycles=0,missing_connectors=0,min_insertion_margin_mm=.5),
        exchange=dict(expected_solids=3,valid_solids=3,instances=3,checked_instances=3,
                      invalid_shapes=0,face_mismatches=0,parser_errors=0,sha256=h,units='mm'),
        reopen=dict(expected=3,resolved=3,warnings=0,errors=0,rebuild_errors=0,broken_links=0,
                    pose_changes=0,original_references=0,copy_read_only=True,assembly_sha256=h,
                    read_only_requested=True,read_only_observed=True,expected_documents=4,
                    matched_read_only_documents=4,external_documents=0,path_map_sha256='7'*64),
        loadpath=dict(load_cases=3,verified_load_cases=3,static=True,braking=True,extended=True,
                      mass_kg=50,resisting_moment_margin_nm=4,bearing_load_margin_n=8,
                      stress_margin_mpa=2,material_sha256=h,unsupported_connections=0,unknown_ratings=0))
    # Fabricated inspection data, in mm, mm², mm³ and radians. No manufacturing use.
    paths=sample['select']['component_paths']
    for stage,folder in (('select','Build'),('reopen','Copy')):
        sample[stage]['picks']=[dict(path=p,selected_instance=p,selected_count=1,
                                    expected_file=folder+'/'+p+'.SLDPRT',
                                    selected_file=folder+'/'+p+'.SLDPRT') for p in paths]
    sample['features']['operations']=[
        dict(path=path,id=f'{j+1}',kind=kind,before_mm3=x,after_mm3=y)
        for path in paths[:2] for j,(kind,x,y) in enumerate([
            ('add',0,100),('add',100,160),('cut',160,154),('cut',154,150)])]
    sample['features']['profile_count']=2
    sample['features']['profiles']=[
        dict(path=path,id='1',plane='XY',vertices_mm=[[0,0],[10,0],[10,8],[0,8]],
             nominal_mm2=80,allowed_mm2=0,holes=[dict(center_mm=[2,4],radius_mm=1)])
        for path in paths[:2]]
    sample['features']['sections']=[
        dict(path=path,plane='X=5',nominal_mm2=11,measured_mm2=11.02,allowed_mm2=.03,
             missing_mm2=0,extra_mm2=.02)
        for path in paths]
    sample['fits']['fasteners']=[
        dict(component='H'+str(i),under_head_mm=5,stack_mm=4,thread_depth_mm=1.5,
             clearance_diameter_mm=3.4,shank_mm=3,eccentricity_mm=.1)
        for i in range(6)]
    sample['pose']['axes']=[
        dict(joint='joint-A',frame='assembly',nominal_direction=[1,0,0],measured_direction=[1,0,0],
             nominal_origin_mm=[0,3,5],measured_origin_mm=[0,3,5],
             allowed_angle_rad=.001,allowed_position_mm=.01)]
    sample['mates']['expected_mates']=3
    sample['mates']['built']=[dict(id='A'+str(i),kind=kind,paths=[paths[a],paths[b]],
                                 suppressed=False,error=0,warning=0)
        for i,(kind,a,b) in enumerate([('concentric',0,1),('coincident',0,1),
                                      ('lock',0 if scope=='assembly' else 1,2)])]
    sample['mates']['reopened']=json.loads(json.dumps(sample['mates']['built']))
    sample['motion']['tracks']=[
        dict(joint='joint-A',lower_rad=0,upper_rad=2.55,home_rad=0,allowed_error_rad=.001,
             samples=[dict(phase=phase,request_rad=x,readback_rad=x,fixed_unchanged=True,
                           follower_tracked=True,clearance_mm=.5)
                      for phase,x in [('home',0),('lower',0),('interior',.5),
                                      ('upper',2.55),('return',0)]],
             refused_outside_rad=2.56)]
    for k,r in sample.items():
        if isinstance(r,dict) and k!='source':
            r.update(revision='demo',evidence_sha256=h)
    if scope=='joint':
        for k in ('drive','install','loadpath','assembly'):
            del sample[k]
    if scope=='assembly':
        drive_labels(sample)
        load_readings(sample)
    return sample


def load_readings(sample):
    # Purely synthetic SI arithmetic. All values are independent of any published hardware.
    row=sample['loadpath']
    row.update(gravity_m_s2=9.81,material_sha256='9'*64,resisting_moment_margin_nm=3.81,
               pressure_margin_mpa=2.5,cases=[])
    for name,kind,edge,dist,accel in [('still','static','front',20,0),('decel-X','braking','front',20,.4),
                                     ('reach','extended','right',12,0)]:
        support=dict(path=sample['select']['fixed_path'],face='bearing pad 1',
                     allowable_basis='working',rating_sha256='6'*64,
                     bearing_n=12,bearing_allowable_n=20,normal_n=10,area_mm2=4,pressure_allowable_mpa=5,
                     stress_mpa=3,stress_allowable_mpa=5)
        lines=[dict(id='strand-'+str(i+1),direction=1 if i==0 else -1,tension_n=t,pitch_mm=20,
                    working_limit_n=10,rating_sha256='1'*64)for i,t in enumerate([7,5])]
        output=dict(joint='joint-A',required_nm=.04,lines=lines)
        row['cases'].append(dict(id=name,kind=kind,edge=edge,basis_sha256='7'*64,edge_distance_mm=dist,
                                 com_height_mm=300,outward_accel_m_s2=accel,external_moment_nm=0,
                                 connections=[support],outputs=[output]))


def attach_bill(sample,bill):
    text=json.dumps(bill,ensure_ascii=False,sort_keys=True)
    sample['drive'].update(bom_text=text,bom_sha256=hashlib.sha256(text.encode()).hexdigest())


def cable_line(sample,index,position='E1'):
    # Synthetic readbacks only. No hardware parameters are asserted here.
    fixed,output,motor=sample['select']['component_paths'][:3]
    line='strand-'+str(index)
    def contact(part,feature,x):
        return dict(part=part,feature=feature+'-'+line,point_mm=[x,index,0],
                    carrier_mm=[x,index,0],allowed_mm=.01)
    return dict(id=line,position=position,joint='joint-A',motor_path=motor,mount_path=fixed,
                output_path=output,closed_sets=1,watertight=True,oriented=True,volume_mm3=13,
                min_area_mm2=.002,self_intersections=0,forbidden_crossings=0,
                contacts=[contact(motor,'drum',-10),contact(fixed,'guide',0),contact(output,'anchor',10)],
                limit_sha256='1'*64,min_radius_mm=3,preload_n=5,
                bends=[dict(part=motor,feature='drum-'+line,radius_mm=4),
                       dict(part=fixed,feature='guide-'+line,radius_mm=4.5)],
                samples=[dict(phase=x['phase'],readback_rad=x['readback_rad'],tension_n=5,
                              in_groove=True,radius_mm=4) for x in sample['motion']['tracks'][0]['samples']])


def cable_packet(sample):
    return dict(revision='demo',evidence_sha256='2'*64,source_sha256=sample['source']['sha256'],
                expected_ids=['strand-1','strand-2'],count=2,
                paths=[cable_line(sample,k) for k in (1,2)])


def drive_labels(sample):
    fixed,output,motor=sample['select']['component_paths']
    def part(path,number,sha):
        return dict(path=path,file=path.split('/')[-1]+'.SLDPRT',part_number=number,sha256=sha*64)
    unit=dict(position='E1',joint='joint-A',type='cable',source_model='sample',source_sha256='5'*64,
              motor=part(motor,'TEST-MOTOR','a'),mount=part(fixed,'TEST-BASE','b'),
              output=part(output,'TEST-SHAFT','c'))
    sample['cable']=cable_packet(sample)
    unit['cable_ids']=list(sample['cable']['expected_ids'])
    bill=dict(model='sample',revision='demo',units=[unit])
    for stage in ('select','reopen'):
        for pick,role in zip(sample[stage]['picks'],('mount','output','motor')):
            pick.update(selected_part_number=unit[role]['part_number'],visible_instances=[unit[role]['path']],
                        selected_sha256=unit[role]['sha256'])
    attach_bill(sample,bill)
    return bill


def graphics_fixture():
    d=engineering_fixture()
    s=d['select']
    d['source']['kind']='mesh'
    r=dict(scope='graphics',model='sample',revision='demo',source=d['source'],reopen=d['reopen'],
           partition=dict(input_faces=355,matched_faces=355,missing_faces=0,duplicate_faces=0,regions=3,
                          non_solid=3,graphics_only=3),
           pose={k:d['pose'][k] for k in ('instances','matched','mirrored','mismatched')},
           graphics=dict(component_paths=s['component_paths'],expected=3,picked=3,picks=s['picks'],
                         revision='demo',evidence_sha256='2'*64,missing_graphics=0,external_proxies=0,
                         geometry='count_only',input_faces=355,read_faces=355))
    g=r['graphics']
    g['preflight_order']=s['component_paths'][:]
    g['required_first']=s['component_paths'][:1]
    g['manifest']=[dict(instance=p,file=p.split('/')[-1]+'.SLDPRT',faces=n)
                   for p,n in zip(s['component_paths'],[150,160,45])]
    for stage in ('graphics','reopen'):
        for identifier,(pick,item) in enumerate(zip(r[stage]['picks'],g['manifest']),1):
            pick['selected_id']=identifier
            pick['read_faces']=item['faces']
    return r


def mount_fixture():
    p=occurrence_example()
    p['scope']='mount'
    s=p['structure']
    s.update(definitions=3,instances=4,definition_solids=3,installed_solids=4,
             coordinates=dict(frame='assembly',units='mm',precision_mm=1e-8,precision_rotation=1e-10))
    ids=['motor','plate','bolt:1','bolt:2']
    paths=[['root',k]for k in ids]
    frame=[1,0,0,10,0,1,0,5,0,0,1,0]
    for key in ('source_tree','read_tree'):
        side=s[key]
        side['definitions']={k:dict(product=k,solids=1,faces=6) for k in ('motor','plate','bolt')}
        side['groups']=[dict(product='root',path=['root'],children=4)]
        side['instances']=[dict(path=path,definition=path[-1].split(':')[0],labels=[1,i+1],
                                 location=list(frame)) for i,path in enumerate(paths)]
        for inst,x in zip(side['instances'][2:],(13,7)):inst['location'][3]=x
    pattern=dict(motor=paths[0],guide=paths[1],receiver=paths[0],sign=1,pcd_mm=6,
                 angles_deg=[0,180],diameters_mm=[[3,3.4,2.5],[3,3.2,2.5]],stacks=[])
    for i,x in enumerate([13,7]):
        def wall(part,r,lo,hi):
            return dict(path=paths[part],face=i,internal=part<2,radius_mm=r,
                        from_mm=[x,5,lo],to_mm=[x,5,hi],angle_rad=math.tau)
        pattern['stacks'].append(dict(angle_deg=i*180,shaft=wall(i+2,1.5,-1,4),
                                     hole=wall(1,1.7 if i==0 else 1.6,0,2),entry=wall(0,1.25,3,5)))
    p['mount']=dict(revision='unit',source_sha256='a'*64,evidence_sha256='d'*64,reference_sha256='e'*64,
                    precision_mm=1e-7,station_count=1,count=2,patterns=[pattern])
    return p


def sketch_packet():
    full=engineering_fixture()
    return dict(model='sample',scope='sketch',revision='demo',joint='joint-A',source=full['source'],
                sketch=dict(revision='demo',evidence_sha256='a'*64,profile_count=2,
                            profiles=full['features']['profiles'],component_paths=full['select']['component_paths'][:2]))


class PacketChecks(unittest.TestCase):
    def test_invalid_inputs_and_nonfinite_json(self):
        for text in ('{"a":1,"a":2}', '{"a":1e999}', '{"a":[NaN]}', '[]'):
            with self.subTest(text=text), self.assertRaises(agent.Unavailable):
                agent.read_measurements(text)
        for packet in (None, {}, {"scope": "unknown"}, {"scope": "joint", "model": ""}):
            with self.subTest(packet=packet), self.assertRaises(agent.Unavailable):
                inspect(packet)

    def test_joint_readings_are_a_consistency_check(self):
        packet = engineering_fixture()
        audit = inspect(agent.read_measurements(json.dumps(packet)))
        self.assertEqual(audit['scope'], 'joint')
        self.assertEqual(audit['checked'][-1], 'reopen')
        self.assertFalse(audit['verified_geometry'] or audit['manufacturing'])
        with self.assertRaises(agent.Unavailable):
            agent.inspect_measurements(packet)
        packet['source']['sha256'] = '0'*64
        rejected(self, packet, 'source')

    def test_stage_readings_cannot_be_dropped_by_changing_scope(self):
        packet = mount_fixture()
        packet['scope'] = 'structure'
        rejected(self, packet, 'source')
        packet = engineering_fixture('assembly')
        packet['scope'] = 'joint'
        rejected(self, packet, 'source')

    def test_closed_loop_and_cut_directions(self):
        packet = sketch_packet()
        profile = packet['sketch']['profiles'][0]
        profile['vertices_mm'].reverse()
        profile['blind_cuts'] = [
            dict(station=name, normal=1, axis='Z', origin_mm=0,
                 offset_mm=4, flip_start_offset=back, depth_mm=1,
                 reverse_cut=back, start_mm=sign*4, end_mm=sign*3)
            for name, back, sign in [('front', False, 1), ('back', True, -1)]
        ]
        self.assertEqual(inspect(packet)['checked'], ['source', 'sketch'])
        for change in (dict(reverse_cut=True), dict(flip_start_offset=True), dict(depth_mm=2),
                       dict(reverse_cut=0), dict(axis='X'), dict(station='back')):
            with self.subTest(change=change):
                copy = json.loads(json.dumps(packet))
                copy['sketch']['profiles'][0]['blind_cuts'][0].update(change)
                rejected(self, copy, 'sketch')
        profile['blind_cuts'].append(dict(profile['blind_cuts'][0], station='again'))
        rejected(self, packet, 'sketch')

    def test_invalid_profile_or_missing_material(self):
        for change in (
            dict(vertices_mm=[[0,0],[10,8],[0,8],[10,0]]),
            dict(vertices_mm=[[0,0],[10,0],[9,0],[10,8],[0,8]]),
            dict(vertices_mm=[[0,0],[10,0],[10,8],[0,8],[0,4],[0,4]]),
            dict(holes=[dict(center_mm=[1,4], radius_mm=1)]),
            dict(holes=[dict(center_mm=[2,4], radius_mm=1), dict(center_mm=[3,4], radius_mm=1)]),
            dict(nominal_mm2=79), dict(allowed_mm2=-1), dict(holes=None),
            dict(probes=[dict(point_mm=[2,4], inside=True)]),
            dict(probes=[dict(point_mm=[0,4], inside=False)]),
        ):
            with self.subTest(change=change):
                packet = sketch_packet()
                packet['sketch']['profiles'][0].update(change)
                rejected(self, packet, 'sketch')

    def test_cut_needs_stock_and_tool_intersection(self):
        packet = sketch_packet()
        profile = packet['sketch']['profiles'][0]
        stock = dict(vertices_mm=[[6,0],[12,0],[12,8],[6,8]],holes=[],witness_mm=[8,4])
        profile['cut_stock'] = stock
        inspect(packet)
        for change in (dict(witness_mm=[6,4]), dict(witness_mm=[11,4]), dict(witness_mm=[2,4]),
                       dict(holes=[dict(center_mm=[8,4], radius_mm=1)])):
            profile['cut_stock'] = stock | change
            with self.subTest(change=change):
                rejected(self, packet, 'sketch')

    def test_bridge_must_overlap_both_lands(self):
        packet = sketch_packet()
        profile = packet['sketch']['profiles'][0]
        bridge = dict(center_mm=[0,0],inner_mm=2,outer_mm=8,land_start_mm=5,land_end_mm=8,
                      rib_span_mm=[-6,6],witness_mm=[5,3])
        profile['annular_bridge'] = bridge
        inspect(packet)
        for change in (dict(rib_span_mm=[-5,6]), dict(rib_span_mm=[-5,5]), dict(witness_mm=[1,0]),
                       dict(witness_mm=[0,2.5]), dict(witness_mm=[2,4]), dict(outer_mm=5)):
            profile['annular_bridge'] = bridge | change
            with self.subTest(change=change):
                rejected(self, packet, 'sketch')


class MountAxes(unittest.TestCase):
    def test_pattern_to_shanks(self):
        p = mount_fixture()
        p['mount']['patterns'][0]['stacks'].reverse()
        result = inspect(p)
        self.assertEqual((result['placements_compared'], result['axes_compared']), (4,2))
        self.assertAlmostEqual(result['min_radial_mm'], .1)
        self.assertFalse(result['verified_geometry'])

    def test_mismatched_or_fake_stacks(self):
        for change in ('wrong_side','copy','short','open','wrong_face','radius','outside','reuse',
                       'offset','angle','angle_sign','swapped','thread','source','identity',
                       'outer','wrong_size','false_direction','reference','no_pose'):
            with self.subTest(change=change):
                p=mount_fixture()
                b=p['mount'];g=b['patterns'][0];a,c=g['stacks']
                if change=='wrong_side':g['sign']=-1
                if change=='copy':c['hole']['radius_mm']=1.7
                if change=='short':a['shaft']['to_mm'][2]=2
                if change=='open':a['hole']['angle_rad']=3.1
                if change=='wrong_face':a['hole']['face']=6
                if change=='radius':g['pcd_mm']=12
                if change=='outside':a['entry']['path']=['root','unknown']
                if change=='reuse':c['shaft']['path']=a['shaft']['path']
                if change=='offset':a['entry']['from_mm'][1]+=.1
                if change=='angle':c['angle_deg']=0
                if change=='angle_sign':g['angles_deg'][0]=-1
                if change=='swapped':a['entry'],c['entry']=c['entry'],a['entry']
                if change=='thread':p['drive_claim']=True
                if change=='source':b['source_sha256']='f'*64
                if change=='identity':c['entry']['face']=a['entry']['face']
                if change=='outer':c['entry']['internal']=False
                if change=='wrong_size':g['diameters_mm'][1][1]=3.0;c['hole']['radius_mm']=1.5
                if change=='false_direction':g['sign']=True
                if change=='reference':b['reference_sha256']=b['evidence_sha256']
                if change=='no_pose':
                    del p['structure']['coordinates']
                    for k in ('source_tree','read_tree'):
                        for row in p['structure'][k]['instances']:del row['location']
                rejected(self, p, 'source' if change == 'thread' else 'mount')


class DriveStations(unittest.TestCase):
    def result(self, data, node):
        if node:
            rejected(self, data, node)
        else:
            self.assertEqual(inspect(data)['scope'], 'assembly')

    def test_counts_and_other_models_cannot_prove_a_motor(self):
        data=engineering_fixture('assembly')
        data['drive'].pop('bom_text')
        self.result(data,'drive')

    def test_match_stations_to_actual_selections(self):
        self.result(engineering_fixture('assembly'),None)
        for stage,change in [
          ('drive',dict(bom_sha256='6'*64)),('drive',dict(bom_text='{')),
          ('unit',dict(joint='joint-B')),('unit',dict(position='  ')),('unit',dict(source_model='other-model')),
          ('unit',dict(source_sha256='0'*64)),
          ('unit',dict(type='direct')),('unit',dict(mount=None)),('unit',dict(output=None)),
          ('bill',dict(revision='old')),('bill',dict(model='different-model')),('bill',dict(units=[])),
          ('motor',dict(path='joint/output')),('motor',dict(file='other.SLDPRT')),
          ('motor',dict(path='bogus')),('motor',dict(part_number='TEST-MOTOR-P')),
          ('select',dict(selected_part_number='TEST-MOTOR-P')),('select',dict(visible_instances=[])),
          ('select',dict(visible_instances=['joint/fixed'])),('select',dict(selected_sha256='c'*64)),
          ('reopen',dict(selected_part_number='TEST-MOTOR-P')),('reopen',dict(selected_sha256='d'*64)),
          ('reopen',dict(visible_instances=['joint/support','joint/fixed']))]:
            with self.subTest(stage=stage,change=change):
                p=engineering_fixture('assembly')
                b=json.loads(p['drive']['bom_text'])
                if stage in ('select','reopen'):
                    p[stage]['picks'][2].update(change)
                elif stage=='drive':
                    p[stage].update(change)
                else:
                    u=b['units'][0]
                    {'unit':u,'motor':u['motor'],'bill':b}[stage].update(change)
                    attach_bill(p,b)
                self.result(p,'reopen' if stage=='reopen' else 'drive')

    def test_motor_instances_must_be_distinct_but_may_reuse_one_file(self):
        p=engineering_fixture('assembly')
        drive=p['drive']
        b=json.loads(drive['bom_text'])
        drive.update(actuators=2,matched_actuators=2,verified_inputs=2,verified_outputs=2)
        u=json.loads(json.dumps(b['units'][0]))
        u['position']='E2'
        b['units'].append(u)
        attach_bill(p,b)
        self.result(p,'drive')
        path='joint/support-copy'
        u['motor']['path']=path
        b['units'][0]['cable_ids']=['strand-1']
        u['cable_ids']=['strand-2']
        strand=p['cable']['paths'][1]
        strand.update(position='E2',motor_path=path)
        strand['contacts'][0]['part']=strand['bends'][0]['part']=path
        attach_bill(p,b)
        p['select']['component_paths'].append(path)
        for stage in ('select','reopen'):
            row=p[stage]
            row['picks'].append(dict(row['picks'][-1],path=path,selected_instance=path,
                                     visible_instances=[path]))
            row['expected']=4
        p['select'].update(picked=4,isolated=4)
        p['features'].update(parts=4,checked=4,supplier_parts=2,sectioned_parts=4)
        p['features']['sections'].append(dict(p['features']['sections'][-1],path=path))
        p['pose'].update(instances=4,matched=4)
        p['mates']['expected_mates']=4
        for stage in ('built','reopened'):
            p['mates'][stage].append(dict(p['mates'][stage][-1],id='A3',paths=['joint/fixed',path]))
        p['exchange'].update(instances=4,checked_instances=4,valid_solids=4,expected_solids=4)
        p['reopen'].update(resolved=4)
        self.result(p,None)
        u['position']='e1'
        attach_bill(p,b)
        self.result(p,'drive')

    def test_locked_output_overrides_reported_dof(self):
        for pair in [('joint/support','joint/output'),('joint/fixed','joint/output')]:
            with self.subTest(pair=pair):
                p=engineering_fixture('assembly')
                for stage in ('built','reopened'):
                    p['mates'][stage][-1]['paths']=list(pair)
                self.result(p,'mates')
        p=engineering_fixture()
        for stage in ('built','reopened'):
            p['mates'][stage].append(dict(p['mates'][stage][-1],id='extra',paths=['joint/fixed','joint/support']))
        p['mates']['expected_mates']=4
        self.result(p,'mates')


class PhysicalChecks(unittest.TestCase):
    def reject(self, where, change, scope='joint'):
        item = engineering_fixture(scope)
        change(item)
        rejected(self, item, where)

    def test_cut_and_boss_have_opposite_effects(self):
        for index,value in [(1,90),(2,160),(3,160),(0,True)]:
            with self.subTest(index=index):
                self.reject('features',lambda d:d['features']['operations'][index].update(after_mm3=value))
        self.reject('features',lambda d:d['features']['operations'][2].update(before_mm3=180))
        self.reject('features',lambda d:d['features']['operations'].pop())
        self.reject('features',lambda d:d['features']['operations'][1].update(id='1'))

    def test_section_must_match_each_part(self):
        for changes in [dict(measured_mm2=11.04),dict(path='joint/output'),
                        dict(allowed_mm2=-1),dict(nominal_mm2=False)]:
            with self.subTest(changes=changes):
                self.reject('features',lambda d:d['features']['sections'][0].update(changes))
        self.reject('features',lambda d:d['features'].pop('sections'))

    def test_recompute_fastener_margins(self):
        for edits in [dict(thread_depth_mm=1),dict(under_head_mm=4),dict(eccentricity_mm=.21),
                      dict(shank_mm=0),dict(eccentricity_mm=-1),dict(component='H0')]:
            with self.subTest(fields=edits):
                self.reject('fits',lambda d:d['fits']['fasteners'][2].update(edits))
        self.reject('fits',lambda d:d['fits'].update(min_bottom_margin_mm=8))
        self.reject('fits',lambda d:d['fits'].pop('fasteners'))

    def test_joint_must_have_only_one_correctly_directed_axis(self):
        for edits in [dict(measured_direction=[0,0,1]),dict(measured_direction=[-1,0,0]),
                      dict(measured_origin_mm=[0,3,7]),dict(frame=''),dict(joint='joint-B'),
                      dict(measured_direction=[0,0,0])]:
            with self.subTest(fields=edits):
                self.reject('pose',lambda d:d['pose']['axes'][0].update(edits))
        self.reject('pose',lambda d:d['pose'].update(checked_axes=6,joint_axes=6))

    def test_actual_angle_and_attachment_must_be_checked(self):
        for fields in [dict(readback_rad=-.5),dict(clearance_mm=-.3),
                       dict(follower_tracked=False),dict(fixed_unchanged=False),dict(phase='home')]:
            with self.subTest(fields=fields):
                self.reject('motion',lambda d:d['motion']['tracks'][0]['samples'][2].update(fields))
        self.reject('motion',lambda d:d['motion']['tracks'][0].update(refused_outside_rad=2.0))
        self.reject('motion',lambda d:d['motion']['tracks'][0].update(joint='joint-B'))
        self.reject('motion',lambda d:d['motion']['tracks'][0]['samples'].pop())


class ConstraintEvidence(unittest.TestCase):
    def test_real_mates_survive_reopen(self):
        for change in ('folder','suppressed','lost','wrong','duplicate','loose','missing','bad','warning'):
            packet=engineering_fixture()
            m=packet['mates']
            new=m['reopened']
            if change=='folder': new[0]['kind']='MateGroup'
            if change=='suppressed': new[0]['suppressed']=True
            if change=='lost': new.pop()
            if change=='wrong': new[2]['paths']=['joint/fixed','joint/support']
            if change=='duplicate': new[0]['id']=new[1]['id']
            if change=='loose':
                for key in ('built','reopened'):
                    m[key][2]['paths']=['joint/fixed','joint/output']
            if change=='missing': del m['reopened']
            if change=='bad': new[0]['error']=5
            if change=='warning': new[0]['warning']=1
            with self.subTest(change=change):
                rejected(self, packet, 'mates')
        packet = engineering_fixture()
        packet['mates']['reopened'].reverse()
        packet['mates']['reopened'][2]['paths'].reverse()
        inspect(packet)
