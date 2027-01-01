#!/usr/bin/env python3
"""SOLIDWORK_Agent project entry. Standard library only. No network, CAD or subprocesses."""
import argparse
import hashlib
import io
import json
import math
import os
from fractions import Fraction
from pathlib import Path, PureWindowsPath
import re
import stat
import sys
import tempfile
import unicodedata
import zipfile

# BEGIN LOCAL PINS — updated by learning/native-20261218/tools/seed.py
BUNDLE = '040e1b4e2cb236134a1ee1e22dbf63839f3d2529e3755ca20bddf725a0e8e014'
PINS = {
    "cases.json": "29e0d76cb0f65fbb057ede2cd0c8ed7360886b8a927e1bb203eac3993a10f347",
    "decision-index.json": "a02bafb9a63717ab9650ecdf14b0cacc4bbcee8e97ee57db2a3169971f4048a5",
    "decision-tree.json": "10173f3667656b8730d698434e0dccf2c6351679a9ccf407d37c47d732b5b399",
    "skills/sw-evidence/SKILL.md": "3ff92263532dc0d957dbcbd774e12f0b1358ab6f62a968a58d077eeafafbe11b",
    "skills/sw-interfaces/SKILL.md": "16f021491e442cf214f45cbeedaa8caaf3acce21904f0f2e3491ddbc17ffb2fc",
    "skills/sw-motion/SKILL.md": "91d9d06ec9a73bd0572f1a68af1d15557cea4995b50d91919ea8f93cb8093fdb",
    "skills/sw-native-rebuild/SKILL.md": "34dca5c2956b226d329adbb48f85c2e98eb9d3f7b548378070fa88f2a7747300"
}
# END LOCAL PINS
HERE = Path(__file__).resolve().parent
BASE = HERE/'arm_agent'
LIB = BASE/'library'
NAMES = ('sw-evidence', 'sw-interfaces', 'sw-motion', 'sw-native-rebuild')
FILES = {'cases.json', 'decision-index.json', 'decision-tree.json'}
RULES = {f'skills/{name}/SKILL.md': name for name in NAMES}


class Unavailable(ValueError):
    pass


def require(value, message):
    if not value:
        raise Unavailable(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


# Offline checks on already parsed, normalized observations. These functions
# compare supplied observations only. They do not inspect a CAD file, verify
# the provenance of the digests, or issue any manufacturing approval.
def named(value):
    return isinstance(value,str) and bool(value.strip())


def digest_ok(value):
    return named(value) and bool(re.fullmatch('[0-9a-f]{64}',value))


def measured(value):
    return type(value) in (float,int) and abs(value)<=sys.float_info.max and math.isfinite(value)


def observations(row, key, size=None):
    sequence = row.get(key)
    require(isinstance(sequence,list) and sequence and all(isinstance(a,dict) for a in sequence),
            '缺少逐项读数 '+key)
    if size is not None:
        require(len(sequence)==size, key+' 明细不全或计数不符')
    return sequence


def value_of(row, key, *, minimum=None, positive=False):
    x = row.get(key)
    require(measured(x) and (not positive or x>0) and (minimum is None or x>=minimum),
            '缺少有效测量值 '+key)
    return x


def bore_table(samples, kind):
    """Index an inward wall by global axis, labelled centre, radius and axial limits."""
    faces, walls = set(),set()
    for sample in samples:
        axis, center, span = (sample.get(k) for k in ('axis','center_mm','span_mm'))
        require(sample.get('wall')=='internal' and sample.get('basis')==kind,
                '孔壁证据缺失，外壁、开边和截线拟合不能代替实测内壁')
        require(axis in ('X','Y','Z') and isinstance(center,dict)
                and set(center)==set('XYZ')-{axis} and all(measured(x) for x in center.values()),
                '孔轴坐标须标明方向和另两个坐标名')
        radius = value_of(sample,'radius_mm',positive=True)
        require(isinstance(span,list) and len(span)==2 and all(measured(x) for x in span) and span[0]<span[1],
                '孔段深度缺少有效的起止站位')
        support = sample.get('support')
        require(isinstance(support,list) and support and all(type(i) is int and i>=0 for i in support)
                and len(set(support))==len(support) and faces.isdisjoint(support),
                '孔壁证据缺面号或重复使用同一面')
        faces.update(support)
        key = (axis, tuple(sorted(center.items())), radius, tuple(span))
        require(key not in walls,'同一孔壁重复登记')
        walls.add(key)
    return walls


def inspect_bores(row,data):
    joint = data['joint']
    part,frame = row.get('component'),row.get('reference_frame')
    require(named(part) and part.startswith(joint+'/') and named(part[len(joint)+1:]),
            '待核孔段与关节实例不一致')
    require(named(frame) and row.get('measured_frame')==frame,'孔轴坐标系不一致')
    require(frame==data.get('frame'),'待核孔段与声明的部件坐标系不一致')
    require(digest_ok(data['source'].get('sha256')),'缺少待核件摘要')
    require(digest_ok(row.get('reference_sha256')) and row['reference_sha256']!=data['source']['sha256'],
            '孔壁证据缺少独立的原件和待核件摘要')
    n = row.get('expected')
    require(type(n) is int and n>0,'待核孔段数无效')
    src = bore_table(observations(row,'reference',n),'mesh_vertices')
    measured_walls = bore_table(observations(row,'measured'),'step_cylinder')
    missing, extra = src-measured_walls, measured_walls-src
    if not missing and not extra:
        return
    def describe(key):
        axis, center, radius, span = key
        position = ' '.join(f'{k}={v}' for k,v in center)
        return f'{axis}向 {position} R{radius} [{span[0]}, {span[1]}]'
    if len(src)!=len(measured_walls):
        fault = '孔壁缺项或多出'
    elif {w[:3] for w in src}=={w[:3] for w in measured_walls}:
        fault = '孔段深度不同'
    else:
        fault = '孔轴坐标或半径不同'
    missing_text = '、'.join(describe(w) for w in sorted(missing)[:4])
    extra_text = '、'.join(describe(w) for w in sorted(extra)[:4])
    raise Unavailable(f'{part} {fault}，{len(src)} 段中 {len(src & measured_walls)} 段相符。'
                      f'原件未匹配 {len(missing)} 段 {missing_text}。实测未匹配 {len(extra)} 段 {extra_text}')


def inspect_sweep(row):
    """Read a single-axis, two-rigid-group solid sweep. No solver or continuous-motion claim."""
    require(digest_ok(row.get('axis_basis_sha256')),'缺少轴线与限位的依据')
    require(value_of(row,'control_overlap_mm3',positive=True)>0 and
            value_of(row,'control_touch_mm3')==0 and value_of(row,'control_touch_distance_mm')==0,
            '相切和穿透对照未通过')
    low,high,home=(value_of(row,k+'_rad') for k in ('lower','upper','home'))
    grid=row.get('angles_rad')
    require(isinstance(grid,list) and len(grid)>=3 and all(measured(x) for x in grid)
            and grid[0]==low and grid[-1]==high and home in grid
            and all(a<b for a,b in zip(grid,grid[1:])), '采样遗漏端点、零位或中间角度，或次序有误')
    groups={}
    for body in observations(row,'bodies'):
        path=body.get('path')
        require(named(path) and path.strip().casefold() not in groups and digest_ok(body.get('sha256'))
                and body.get('group') in ('fixed','moving'),'实例不唯一、缺单件摘要或刚体分组有误')
        groups[path.strip().casefold()]=body['group']
    require(set(groups.values())=={'fixed','moving'},'需完整的固定端和活动端')
    seen=set()
    for pair in observations(row,'pairs',len(groups)*(len(groups)-1)//2):
        paths=(pair.get('a'),pair.get('b'))
        require(all(named(p) for p in paths),'缺少配对实例')
        a,b=(p.strip().casefold() for p in paths)
        key=tuple(sorted((a,b)))
        require(a!=b and a in groups and b in groups and key not in seen,'有遗漏、未知或重复的零件对')
        seen.add(key)
        intent=pair.get('intent')
        require(intent in ('free','touch','check_overlap'),'未区分自由间隙、预期接触和单查穿透')
        expected=[home] if groups[a]==groups[b] else grid
        for angle,obs in zip(expected,observations(pair,'samples',len(expected))):
            require(value_of(obs,'angle_rad')==angle,'逐对姿态与采样表不符')
            overlap=value_of(obs,'overlap_mm3',minimum=0)
            gap=value_of(obs,'separation_mm',minimum=0)
            label=f'{paths[0]} / {paths[1]} @ {angle} rad'
            require(overlap==0,f'实体穿透 {label}，交叠 {overlap} mm³')
            require(intent!='free' or gap>0,'自由间隙消失 '+label)
            require(intent!='touch' or gap==0,f'预期接触却悬空 {label}，相距 {gap} mm')
    require(type(row.get('penetrations',0)) is int and row.get('penetrations',0)==0,
            '穿透总数与逐对结果不符')


def structure_index(data, count):
    """Instance paths have occurrence labels. Definition names alone discard repeated motors."""
    def integer(n):
        return type(n) is int and n>0

    definitions=data.get('definitions')
    require(isinstance(definitions,dict) and len(definitions)==count['definitions']
            and all(named(k) and isinstance(v,dict) for k,v in definitions.items()),
            '装配定义表缺项')
    for part in definitions.values():
        require(named(part.get('product')) and integer(part.get('solids')) and integer(part.get('faces')),
                '末级产品名称、面数或实体数错误')
    groups,children,parts,labels={},{},{},set()

    def identity(item):
        path=item.get('path')
        require(isinstance(path,list) and path and all(named(k) for k in path),'装配实例路径不完整')
        path=tuple(path)
        require(path not in groups and path not in parts,'同一装配实例重复登记')
        if len(path)>1:
            parent=path[:-1]
            children[parent]=children.get(parent,0)+1
        return path

    for item in observations(data,'groups',count['groups']):
        path=identity(item)
        require(named(item.get('product')) and integer(item.get('children')),'组名或直接子项数错误')
        groups[path]=(item['product'],item['children'])
    require(sum(len(k)==1 for k in groups)==1,'装配根不唯一')
    occurrences={key:set() for key in definitions}
    path_to_label,label_to_path={},{}
    for item in observations(data,'instances',count['instances']):
        path=identity(item)
        key=item.get('definition')
        tag=item.get('labels')
        require(len(path)>1 and named(key) and key in definitions,'装配实例未指向已知定义')
        require(isinstance(tag,list) and len(tag)==len(path) and all(integer(i) for i in tag)
                and tuple(tag) not in labels,'真实实例标签路径遗漏或重复')
        labels.add(tuple(tag))
        for i in range(1,len(path)+1):
            parent,identity_prefix=path[:i],tuple(tag[:i])
            require(path_to_label.setdefault(parent,identity_prefix)==identity_prefix and
                    label_to_path.setdefault(identity_prefix,parent)==parent,
                    '装配实例父级路径与标签前缀未能一一对应')
        occurrences[key].add(path)
        part=definitions[key]
        parts[path]=(part['product'],part['solids'],part['faces'])
    require(all(occurrences.values()) and children=={k:v[1] for k,v in groups.items()},
            '组层级、直接子项或引用覆盖不一致')
    require(sum(d['solids'] for d in definitions.values())==count['definition_solids']
            and sum(d[1] for d in parts.values())==count['installed_solids'],
            '采购件的定义实体数和按安装次数展开的实体数不符')
    # Definition identifiers are local to a reader. Compare their partitions of occurrence paths.
    return groups,parts,{frozenset(paths) for paths in occurrences.values()}


def compare_placements(source,actual,spec):
    """Global 3x4 matrices, in rows. The last column is translation in millimetres."""
    require(isinstance(spec,dict) and spec.get('frame')=='assembly' and spec.get('units')=='mm',
            '安装位姿需在装配坐标系声明单位与读数精度')
    dp=value_of(spec,'precision_mm',minimum=0)
    dr=value_of(spec,'precision_rotation',minimum=0)

    def matrix(row):
        m=row.get('location')
        require(isinstance(m,list) and len(m)==12 and all(measured(a) for a in m),
                '安装位姿缺完整的三行四列全局变换')
        x,y,z=m[:3],m[4:7],m[8:11]
        # Reject mirrored, scaled and non-orthogonal frames even if both readers agree.
        require(all(abs(math.hypot(*v)-1)<1e-7 for v in (x,y,z))
                and all(abs(x[i-2]*y[i-1]-x[i-1]*y[i-2]-z[i])<1e-7 for i in range(3))
                and abs(sum(a*b for a,b in zip(x,y)))<1e-7,
                '安装位姿含镜像、缩放或非正交基')
        return m[3::4],x+y+z

    expected={tuple(r['path']):matrix(r) for r in source['instances']}
    for row in actual['instances']:
        path=tuple(row['path'])
        p,r=matrix(row)
        point,axes=expected[path]
        require(math.dist(p,point)<=dp and all(abs(a-b)<=dr for a,b in zip(r,axes)),
                '安装位姿与来源不符 '+ '/'.join(path))


def inspect_structure(row,data):
    require(digest_ok(data['source'].get('sha256')) and digest_ok(row.get('evidence_sha256')),
            '缺少装配与复核摘要')
    source,actual=row.get('source_tree'),row.get('read_tree')
    require(isinstance(source,dict) and isinstance(actual,dict)
            and source.get('sha256')==actual.get('sha256')==data['source']['sha256']
            and digest_ok(row.get('reference_sha256')) and row['reference_sha256']!=row['evidence_sha256'],
            '装配源树与读回树缺独立证据或跨版本')
    for tree in (source,actual):
        require(tree.get('model',data['model'])==data['model'],'装配树机型不一致')
    for key in ('groups','definitions','instances','definition_solids','installed_solids'):
        require(type(row.get(key)) is int and row[key]>0,'结构计数无效 '+key)
    require(structure_index(source,row)==structure_index(actual,row),
            '装配实例、产品、父级、定义复用或内部实体数改变')
    if 'coordinates' in row or any('location' in t for tree in (source,actual) for t in tree['instances']):
        compare_placements(source,actual,row.get('coordinates'))


def read_measurements(text):
    """Reject duplicated keys and non-finite floats, including JSON exponents like 1e900."""
    def unique(pairs):
        result = dict(pairs)
        require(len(result)==len(pairs), '测量记录存在重复字段')
        return result

    def number(token):
        value = float(token)
        require(math.isfinite(value), '测量记录存在非有限数')
        return value

    data = json.loads(text, object_pairs_hook=unique, parse_float=number, parse_constant=number)
    require(isinstance(data,dict), '输入须为本次测量记录的 JSON 对象')
    return data


def checks(*, zero='', positive='', equal=()):
    return dict(zero=zero.split(), positive_mm=[k for k in positive.split() if k.endswith('_mm')],
                positive=[k for k in positive.split() if not k.endswith('_mm')],
                equal=[g.split() for g in equal])


MEASUREMENTS = {
    'structure':checks(), 'mount':checks(), 'cable':checks(),
    'datum':checks(), 'interface':checks(),
    'sketch':checks(), 'sweep':checks(), 'bores':checks(),
    'source':checks(),
    'partition':checks(zero='duplicate_faces missing_faces',equal=('input_faces matched_faces',)),
    'graphics':checks(zero='missing_graphics external_proxies',
                      equal=('expected picked','input_faces read_faces')),
    'select':checks(zero='graphic_proxies orphan_instances',equal=('expected picked isolated',)),
    'drive':checks(zero='guessed_parts missing_paths',
                   equal=('actuators matched_actuators verified_inputs verified_outputs',)),
    'features':checks(zero='missing_sections failed_features proxy_bodies open_profiles '
                           'volume_outliers unexplained_sections',
                      equal=('parts checked sectioned_parts','required_features verified_features')),
    'pose':checks(zero='mirrored mismatched',equal=('instances matched',)),
    'fits':checks(zero='bottomed misaligned floating missing_support wrong_hole_types',
                  positive='min_engagement_mm min_bottom_margin_mm min_radial_margin_mm',
                  equal=('interfaces checked_interfaces','holes checked_holes')),
    'mates':checks(zero='mate_errors unresolved_parts unconstrained_parts locked_outputs unexpected_dof',
                   equal=('required_dof measured_dof limited_axes',)),
    'motion':checks(zero='penetrations floating failed_poses unclassified_contacts',
                    positive='min_free_clearance_mm',
                    equal=('axes tested_axes home lower_limit upper_limit interior return_home out_of_bounds_rejected',)),
    'install':checks(zero='blocked_paths dependency_cycles missing_connectors',
                     positive='min_insertion_margin_mm',
                     equal=('ports gauge_passes','fasteners tool_passes')),
    'exchange':checks(zero='invalid_shapes face_mismatches parser_errors',
                      equal=('expected_solids valid_solids',)),
    'reopen':checks(zero='errors rebuild_errors broken_links pose_changes original_references',
                    equal=('expected resolved',)),
    'loadpath':checks(zero='unsupported_connections unknown_ratings',
                      positive='mass_kg resisting_moment_margin_nm bearing_load_margin_n stress_margin_mpa pressure_margin_mpa',
                      equal=('load_cases verified_load_cases',)),
}
ENGINEERING_ONLY = {
    'pose':checks(zero='axis_errors unit_errors',equal=('joint_axes checked_axes',)),
    'exchange':checks(equal=('instances checked_instances',)),
}
CABLE_ONLY = checks(zero='slack_events derailments',positive='preload_n min_bend_margin_mm',
                    equal=('cables routed',))
READ_ONLY_EXCEPTION = dict(only_bit=2, default_warning_mask=0,
                           require_true=['read_only_requested','read_only_observed','copy_read_only'],
                           checksum='path_map_sha256',
                           **checks(zero='external_documents',equal=('expected_documents matched_read_only_documents',)))


def unique_feature(row, paths, key, seen):
    path, name = row.get('path'),row.get(key)
    require(named(path) and path in paths and named(name), '特征或剖面没有对应实例及编号')
    identity = (path,name.strip().casefold())
    require(identity not in seen,'同一实例重复记录 '+key)
    seen.add(identity)
    return path


def picked_files(row, paths):
    """Check actual selections, including the file returned by the CAD selection manager."""
    def document(value):
        require(named(value), '点选文档未记录')
        p = PureWindowsPath(value)
        require(not p.anchor and p.suffix.lower()=='.sldprt' and '..' not in p.parts and
                all(c not in value for c in '\x00\r\n'), '点选对象缺有效零件路径')
        return p

    picked = {}
    for pick in observations(row,'picks',len(paths)):
        expected = pick.get('path')
        n = pick.get('selected_count')
        require(named(expected) and expected in paths and expected not in picked and
                type(n) is int and n==1 and pick.get('selected_instance')==expected,
                '点选结果与目标实例不符')
        picked[expected] = document(pick.get('selected_file'))
        require(picked[expected]==document(pick.get('expected_file')), '点选返回的文档与目标不符')
    return picked


def check_graphics_manifest(built, observed, files):
    """Cross-check filenames and per-instance counts against the source, not just totals."""
    paths = built['component_paths']
    expected, order = built.get('required_first'), built.get('preflight_order')
    require(isinstance(expected,list) and expected and isinstance(order,list)
            and all(named(x) for x in order) and order[:len(expected)]==expected
            and len(order)==len(paths) and set(order)==set(paths),
            '预检顺序与目标不符，使用完整实例名核对首件和全序')
    manifest = {}
    for item in observations(built,'manifest',len(paths)):
        instance, name, count = item.get('instance'), item.get('file'), item.get('faces')
        require(named(instance) and instance in files and instance not in manifest and
                named(name) and files[instance].name.casefold()==name.casefold()
                and type(count) is int and count>0,'点选文件或实例与图形源清单不符')
        manifest[instance]=count
    require(sum(manifest.values())==built['input_faces'],'源清单与输入面数不符')
    differences=[]
    for pick in observed['picks']:
        count=pick.get('read_faces')
        path=pick['path']
        require(type(count) is int and count>=0,'缺少点选件面数 '+path)
        if count!=manifest[path]:
            differences.append(f'{path} {manifest[path]} → {count}')
    if differences:
        raise Unavailable('逐件面数差共 '+str(len(differences))+' 件，'+'、'.join(differences[:8]))


def inspect_graphic_evidence(built,observed):
    """Bind a stronger claim to every original and reopened pick, not the top-level label."""
    def identifiers(stage):
        result={}
        seen=set()
        for pick in stage['picks']:
            key=pick['path']
            identifier=pick.get('selected_id')
            require(type(identifier) is int and identifier>0 and identifier not in seen,
                    '实际选中编号缺失、重复或不是正整数 '+key)
            result[key]=identifier
            seen.add(identifier)
        return result
    require(identifiers(built)==identifiers(observed),'实际选中编号与构建副本不一致')
    level=built.get('geometry')
    if level=='count_only':
        return
    require(level in ('bounds_checked','triangles_checked') and built.get('frame')=='part_local',
            '几何复核等级缺依据，须声明零件局部坐标系与逐件测量')
    tol=value_of(built,'precision_mm',minimum=0)
    def bounds(item):
        b=item.get('bounds_mm')
        require(isinstance(b,list) and len(b)==2 and all(isinstance(v,list) and len(v)==3
                and all(measured(x) for x in v)for v in b)
                and all(x<=y for x,y in zip(*b)) and b[0]!=b[1],
                '几何复核等级缺有效的局部包围盒')
        return b[0]+b[1]
    manifest={r['instance']:r for r in built['manifest']}
    for pick in observed['picks']:
        key=pick['path']
        source=manifest[key]
        require(pick.get('frame')=='part_local' and
                all(abs(x-y)<=tol for x,y in zip(bounds(pick),bounds(source))),
                '几何复核等级与实际包围盒不符 '+key)
        if level=='triangles_checked':
            ref=source.get('triangles_sha256')
            require(digest_ok(ref) and ref==pick.get('triangles_sha256'),
                    '几何复核等级与逐件三角面摘要不符 '+key)


def planar_point(p):
    require(isinstance(p,list) and len(p)==2 and all(measured(x) for x in p),
            '剖面坐标应为两个有限的毫米数')
    # Exact orientation and squared-distance tests for the reported decimal values.
    return tuple(Fraction(str(x)) for x in p)


def turn(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def boundary_edges(points):
    """Reject zero edges, fold-backs, touches and crossings, including the closing edge."""
    n=len(points)
    require(n>=3 and len(set(points))==n,'轮廓自交或重合，闭合边由末点自动接到首点')
    edges=list(zip(points,points[1:]+points[:1]))
    boxes=[]
    for i,(a,b) in enumerate(edges):
        c=points[i-1]
        if turn(c,a,b)==0:
            require((a[0]-c[0])*(b[0]-a[0])+(a[1]-c[1])*(b[1]-a[1])>0,'轮廓自交，邻边折返')
        boxes.append((min(a[0],b[0]),max(a[0],b[0]),min(a[1],b[1]),max(a[1],b[1]),i))
    active=[]
    for x0,x1,y0,y1,i in sorted(boxes):
        a,b=edges[i]
        active=[entry for entry in active if entry[0]>=x0]
        for _,low,high,j in active:
            if high<y0 or low>y1 or abs(i-j) in (1,n-1):
                continue
            c,d=edges[j]
            require(turn(a,b,c)*turn(a,b,d)>0 or turn(c,d,a)*turn(c,d,b)>0,
                    f'轮廓自交，边 {j+1} 与 {i+1} 相交或相切')
        active.append((x1,y0,y1,i))
    return edges


def sq_distance(a,b):
    return (b[0]-a[0])**2+(b[1]-a[1])**2


def point_stock(p,edges):
    """Return inside/outside and squared distance to the closest edge."""
    inside=False
    distances=[]
    for a,b in edges:
        sign=turn(a,b,p)
        if (a[1]>p[1])!=(b[1]>p[1]) and (sign>0)==(b[1]>a[1]):
            inside=not inside
        length=sq_distance(a,b)
        dot=(p[0]-a[0])*(b[0]-a[0])+(p[1]-a[1])*(b[1]-a[1])
        distances.append(sq_distance(a,p) if dot<=0 else sq_distance(b,p) if dot>=length
                         else sign**2/length)
    return inside,min(distances)


def section_contains(p,edges,holes):
    inside,d2=point_stock(p,edges)
    if d2==0:
        return None
    for center,radius in holes:
        gap=sq_distance(p,center)-radius**2
        if gap==0:
            return None
        if gap<0:
            return False
    return inside


def annular_landing(bridge,edges,holes):
    """A positive interior intersection at one XY witness on BOTH annular walls."""
    require(isinstance(bridge,dict),'未记录连接范围')
    c=planar_point(bridge.get('center_mm'))
    p=planar_point(bridge.get('witness_mm'))
    inner,outer,start,end=[Fraction(str(value_of(bridge,k,positive=True))) for k in
                           ('inner_mm','outer_mm','land_start_mm','land_end_mm')]
    lower,upper=planar_point(bridge.get('rib_span_mm'))
    require(start<end and lower < -start and upper > start,
            '轴向没有同时深入两侧保留环，端点接触不足以证明加料合并')
    require(inner**2<sq_distance(p,c)<outer**2 and section_contains(p,edges,holes) is True,
            '见证点未同时落在肋板材料及支承环的内部')



def check_hole_stock(holes,edges):
    # One exterior per material section. Coaxial steps belong on separate sections.
    require(isinstance(holes,list),'需明列本层圆孔，无孔用空列表')
    prior=[]
    for hole in holes:
        require(isinstance(hole,dict),'孔边记录无效')
        p=planar_point(hole.get('center_mm'))
        radius=Fraction(str(value_of(hole,'radius_mm',positive=True)))
        inside,distance=point_stock(p,edges)
        require(distance>radius**2,'孔边缺料，圆孔与边界相交或相切')
        require(inside,'孔边缺料，孔心在本层材料外')
        require(all(sq_distance(p,q)>(radius+r)**2 for q,r in prior),'孔边缺料，同层两孔相交或相切')
        prior.append((p,radius))
    return prior


def verify_cut_stock(stock,tool,holes):
    require(isinstance(stock,dict) and isinstance(stock.get('vertices_mm'),list),'缺少切前材料截面')
    edges=boundary_edges([planar_point(p) for p in stock['vertices_mm']])
    voids=check_hole_stock(stock.get('holes'),edges)
    p=planar_point(stock.get('witness_mm'))
    require(section_contains(p,tool,holes) is True and section_contains(p,edges,voids) is True,
            '空切检查　材料和切除轮廓没有共同的已知内点')


def verify_blind_cuts(profile):
    """Reconstruct single-ended FeatureCut3 start/end stations from independent flags."""
    normal_axis={'XY':'Z','XZ':'Y','YZ':'X'}.get(profile['plane'])
    names,intervals=set(),set()
    for cut in observations(profile,'blind_cuts'):
        name=cut.get('station')
        require(named(name) and normal_axis and cut.get('axis')==normal_axis,'工位或法向轴错误')
        n,flip,reverse=cut.get('normal'),cut.get('flip_start_offset'),cut.get('reverse_cut')
        require(type(n) is int and n in (-1,1) and type(flip) is bool and type(reverse) is bool,
                '未记录实际草图法向和两项反向开关')
        def mm(field,**kw):
            return Fraction(str(value_of(cut,field,**kw)))
        # Default start is along the plane normal. The default cut is in the opposite direction.
        start=mm('origin_mm')+(-n if flip else n)*mm('offset_mm',minimum=0)
        end=start+(n if reverse else -n)*mm('depth_mm',positive=True)
        require((start,end)==(mm('start_mm'),mm('end_mm')),
                f'{name} 复算起止为 {float(start):.9g} 到 {float(end):.9g} mm，与目标不符')
        station_key=name.strip().casefold()
        span=tuple(sorted((start,end)))
        require(station_key not in names and span not in intervals,'重复切孔　相同轮廓重复加工同一工位或区间')
        names.add(station_key)
        intervals.add(span)


def inspect_profiles(row,paths,operations=None):
    count=row.get('profile_count')
    require(type(count) is int and count>0,'未提供草图截面总数')
    checked,ids=set(),set()
    for profile in observations(row,'profiles',count):
        path=unique_feature(profile,paths,'id',ids)
        if operations is not None:
            require((path,profile['id'].strip().casefold()) in operations,'轮廓未关联到本件构建特征')
        require(named(profile.get('plane')),'未记录剖切平面')
        coords=profile.get('vertices_mm')
        require(isinstance(coords,list),'缺少轮廓坐标')
        try:
            edges=boundary_edges([planar_point(p) for p in coords])
            holes=check_hole_stock(profile.get('holes'),edges)
            if 'cut_stock' in profile:
                verify_cut_stock(profile['cut_stock'],edges,holes)
            if 'blind_cuts' in profile:
                try:
                    if operations is not None:
                        require(operations[path,profile['id'].strip().casefold()]=='cut','盲切关联到非切除特征')
                    verify_blind_cuts(profile)
                except Unavailable as exc:
                    if '重复切孔' in str(exc):
                        raise
                    raise Unavailable('起点偏移或切除方向　'+str(exc)) from exc
            if 'annular_bridge' in profile:
                try:
                    annular_landing(profile['annular_bridge'],edges,holes)
                except Unavailable as exc:
                    raise Unavailable('支承悬空检查　'+str(exc)) from exc
            if 'probes' in profile:
                for probe in observations(profile,'probes'):
                    p=planar_point(probe.get('point_mm'))
                    inside=probe.get('inside')
                    require(type(inside) is bool and section_contains(p,edges,holes) is inside,
                            '剖面测点不符或落在边界　'+str(probe['point_mm']))
            area=abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in edges))/2
            nominal=Fraction(str(value_of(profile,'nominal_mm2',positive=True)))
            allowed=Fraction(str(value_of(profile,'allowed_mm2',minimum=0)))
            require(area>0 and abs(area-nominal)<=allowed,'剖面面积不符，复查折返、倒角及首个回转')
        except Unavailable as exc:
            raise Unavailable(f"{path} / {profile['id']} / {profile['plane']}　{exc}") from exc
        checked.add(path)
    require(checked==set(paths),'有待测件未提交轮廓')



def inspect_geometry(row, paths):
    # An ok flag on the feature manager does not show whether material was removed.
    volumes, ids, kinds = {},set(),{}
    for record in observations(row,'operations',row['required_features']):
        path = unique_feature(record,paths,'id',ids)
        before = value_of(record,'before_mm3',minimum=0)
        after = value_of(record,'after_mm3',positive=True)
        if path in volumes:
            require(before==volumes[path],'同件相邻特征的前后体积不连续')
        kind = record.get('kind')
        require((kind=='add' and after>before) or (kind=='cut' and after<before),
                'features.volume_outliers 加料未增加体积或切除未减少体积')
        volumes[path] = after
        kinds[path,record['id'].strip().casefold()]=kind
    require(len(volumes)==row['editable_parts'],'有可编辑件缺少原生特征读数')
    inspect_profiles(row,volumes,kinds)
    sections, ids = set(),set()
    for record in observations(row,'sections'):
        path = unique_feature(record,paths,'plane',ids)
        nominal = value_of(record,'nominal_mm2',minimum=0)
        actual = value_of(record,'measured_mm2',minimum=0)
        allowed = value_of(record,'allowed_mm2',minimum=0)
        missing = value_of(record,'missing_mm2',minimum=0)
        extra = value_of(record,'extra_mm2',minimum=0)
        require(missing<=nominal and extra<=actual and missing+extra<=allowed
                and math.isclose(actual,nominal-missing+extra,rel_tol=1e-12,abs_tol=1e-10),
                'features.unexplained_sections 剖面缺材与多料合计超差，或交叠面积不能复算')
        sections.add(path)
    require(sections==set(paths),'features.missing_sections 存在未剖切的零件')


def check_minimum(row, key, readings):
    # Rounding here is only for a double-precision arithmetic identity, not a fit tolerance.
    smallest = min(readings)
    require(smallest>0 and math.isclose(smallest,row[key],rel_tol=1e-12,abs_tol=0),
            key+' 实测余量非正或与汇总不一致')


def inspect_fasteners(row):
    seen = set()
    engagements, bottoms, radial = [], [], []
    for sample in observations(row,'fasteners'):
        name = sample.get('component')
        require(named(name) and name.strip().casefold() not in seen, '螺钉缺编号或重复')
        seen.add(name.strip().casefold())
        length, stack, depth, bore, shank = (value_of(sample,k,positive=True) for k in
            ('under_head_mm','stack_mm','thread_depth_mm','clearance_diameter_mm','shank_mm'))
        engagement = length-stack
        engagements.append(engagement)
        bottoms.append(depth-engagement)
        radial.append((bore-shank)/2-value_of(sample,'eccentricity_mm',minimum=0))
    require(len(seen)<=row['holes'],'紧固件数超过已核孔位数')
    check_minimum(row,'min_engagement_mm',engagements)
    check_minimum(row,'min_bottom_margin_mm',bottoms)
    check_minimum(row,'min_radial_margin_mm',radial)


def vector3(record, name, *, direction=False):
    v = record.get(name)
    require(isinstance(v,list) and len(v)==3 and all(measured(x) for x in v),
            '缺三维读数 '+name)
    if direction:
        length = math.hypot(*v)
        require(length>0 and math.isfinite(length),'无效的轴线方向')
        return [x/length for x in v]
    return v


def inspect_axes(row, data, joints):
    if data['scope']=='joint':
        require(row['joint_axes']==1,'单个转动关节只能申报一个轴')
    seen = set()
    for axis in observations(row,'axes',row['joint_axes']):
        j = axis.get('joint')
        require(named(j) and j in joints and j not in seen and
                (data['scope']!='joint' or j==data['joint']), '轴编号与机型或关节不一致')
        seen.add(j)
        require(named(axis.get('frame')),'缺少轴线坐标系')
        a,b = (vector3(axis,k+'_direction',direction=True) for k in ('nominal','measured'))
        delta = math.dist(vector3(axis,'nominal_origin_mm'),vector3(axis,'measured_origin_mm'))
        cross = [a[i-2]*b[i-1]-b[i-2]*a[i-1] for i in range(3)]
        angle = math.atan2(math.hypot(*cross),math.fsum(x*y for x,y in zip(a,b)))
        require(delta<=value_of(axis,'allowed_position_mm',minimum=0) and
                angle<=value_of(axis,'allowed_angle_rad',minimum=0),'实测轴线原点或方向与依据不符')


DRIVE_ROLES=('motor','mount','output')


def drive_bill(row):
    """Keep the exact UTF-8 bill. A valid-looking digest alone cannot identify a motor."""
    text=row.get('bom_text')
    require(named(text),'电机工位缺原始物料清单，统计数和摘要不能代替逐件记录')
    try:
        require(sha(text.encode('utf-8'))==row['bom_sha256'],'电机工位物料清单字节摘要不符')
        return read_measurements(text)
    except (ValueError,RecursionError) as exc:
        raise Unavailable('电机工位物料清单不是可读取的 UTF-8 JSON') from exc


def inspect_drive(row,data,joints,known_sources,stage):
    bill=drive_bill(row)
    require(bill.get('model')==data['model'] and bill.get('revision')==data['revision'],
            '电机工位物料清单机型或版本不符')
    picks={p['path']:p for p in data[stage]['picks']}
    positions,motors,types,covered=set(),set(),set(),set()
    stations=observations(bill,'units',row['actuators'])
    for unit in stations:
        position,kind,joint=(unit.get(k) for k in ('position','type','joint'))
        require(named(position) and position.strip().casefold() not in positions,
                '电机工位编号缺失或重复')
        positions.add(position.strip().casefold())
        require(named(joint) and joint in joints and kind in ('direct','geared','cable'),
                '电机工位的关节或传动类型无效')
        source=unit.get('source_sha256')
        require(unit.get('source_model')==data['model'] and digest_ok(source)
                and source not in known_sources and source!=row['bom_sha256'],
                '电机工位缺对应机型的独立安装依据')
        types.add(kind)
        covered.add(joint)
        roles=set()
        for role in DRIVE_ROLES:
            part=unit.get(role)
            require(isinstance(part,dict),'电机工位缺少 '+role)
            path,number,filename,checksum=(part.get(k) for k in ('path','part_number','file','sha256'))
            require(named(path) and path in picks and path not in roles,
                    '电机工位缺少独立点选的电机、固定座或输出端')
            roles.add(path)
            pick=picks[path]
            require(named(filename) and filename.casefold()==PureWindowsPath(pick['selected_file']).name.casefold()
                    and named(number) and number==pick.get('selected_part_number')
                    and digest_ok(checksum) and checksum not in known_sources
                    and checksum==pick.get('selected_sha256') and pick.get('visible_instances')==[path],
                    '电机工位 '+position+' 的 '+role+' 料号、选中文档、摘要或隔离结果不符')
        motor=unit['motor']['path']
        require(motor not in motors,'电机工位复用同一安装实例')
        motors.add(motor)
    require(row['type']==(next(iter(types)) if len(types)==1 else 'mixed'),'电机工位与整机传动类型不符')
    pose=data.get('pose')
    require(isinstance(pose,dict),'电机工位缺少待核轴表')
    axes=observations(pose,'axes')
    require(all(named(a.get('joint')) for a in axes) and covered=={a['joint'] for a in axes},
            '电机工位与实测关节轴表覆盖不一致')
    selected=data['select']
    require(any(u['mount']['path']==selected['fixed_path'] for u in stations)
            and any(u['output']['path']==selected['output_path'] for u in stations),
            '电机工位未覆盖申报的固定座与输出端')


def cable_units(data):
    return [u for u in drive_bill(data['drive'])['units'] if u['type']=='cable']


def cable_geometry(row):
    """Verify the physical path, even if no transmission or load is being claimed."""
    count=row.get('count')
    expected=row.get('expected_ids')
    require(type(count) is int and count>0 and isinstance(expected,list) and len(expected)==count
            and all(named(k) and k==k.strip() for k in expected)
            and len({k.casefold() for k in expected})==count, '绳路缺逐绳清单或绳号重复')
    todo=set(expected)
    terminal_ids=set()
    routes={}
    for line in observations(row,'paths',count):
        key=line.get('id')
        require(named(key) and key in todo,'绳路有重复绳号或清单外的绳')
        todo.remove(key)
        # An STL made of many capped short cylinders can be watertight.
        shells=line.get('closed_sets')
        require(type(shells) is int and shells==1 and line.get('watertight') is True
                and line.get('oriented') is True,
                f'绳体分段 {key} 连通分量 {shells!s}，需为一个连续、封闭且法向一致的绳体')
        for field in ('volume_mm3','min_area_mm2'):
            value_of(line,field,positive=True)
        for field in ('self_intersections','forbidden_crossings'):
            require(type(line.get(field)) is int and line[field]==0,key+' 未排除自交或与邻件穿透')
        contacts=observations(line,'contacts')
        require(len(contacts)>=2,key+' 缺起止锚点')
        coordinates=[]
        for j,seat in enumerate(contacts):
            part,feature=seat.get('part'),seat.get('feature')
            require(named(part) and named(feature),key+' 缺载体或绳槽特征')
            if j in (0,len(contacts)-1):
                terminal=(part.strip().casefold(),feature.strip().casefold())
                require(terminal not in terminal_ids,key+' 锚点被重复使用')
                terminal_ids.add(terminal)
            p=vector3(seat,'point_mm')
            distance=math.dist(p,vector3(seat,'carrier_mm'))
            require(distance<=value_of(seat,'allowed_mm',minimum=0),
                    f'绳端悬空或导向脱离 {key} {feature}，偏差 {distance:g} mm')
            if coordinates:
                length=math.dist(p,coordinates[-1])
                require(math.isfinite(length) and length>0,key+' 相邻接触点重合或距离无效')
            coordinates.append(p)
        routes[key]=line
    return routes


def inspect_cable(row,data,known_sources):
    require(row.get('source_sha256')==data['source']['sha256']!=row['evidence_sha256'],
            '绳路原件和实测证据不独立或跨版本')
    paths=cable_geometry(row)
    result=dict(strands_compared=len(paths))
    if data['scope']=='cable':
        # Absence of operating data is legitimate in a geometry-only readback.
        # Supplied evidence of a slack strand or bend violation is never silently discarded.
        for key,line in paths.items():
            if 'preload_n' in line:
                value_of(line,'preload_n',positive=True)
            if any(k in line for k in ('bends','samples','min_radius_mm')):
                limit=value_of(line,'min_radius_mm',positive=True)
                require(digest_ok(line.get('limit_sha256')) and line['limit_sha256'] not in known_sources
                        and line['limit_sha256'] not in (row['evidence_sha256'],row['source_sha256']),
                        key+' 缺绳材弯曲依据')
                if 'bends' in line:
                    for bend in observations(line,'bends'):
                        require(value_of(bend,'radius_mm',positive=True)>limit,
                                key+' 绳路实测弯曲半径余量不足')
                if 'samples' in line:
                    for point in observations(line,'samples'):
                        require(named(point.get('phase')) and measured(point.get('readback_rad'))
                                and point.get('in_groove') is True and measured(point.get('tension_n'))
                                and point['tension_n']>0 and value_of(point,'radius_mm',positive=True)>limit,
                                key+' 绳路已有脱槽、零张力、超弯或不完整的工况记录')
        return result
    drive=data['drive']
    positions={}
    for unit in drive_bill(drive)['units']:
        if unit['type']!='cable':
            require('cable_ids' not in unit,'非绳驱工位不应申报绳路')
            continue
        ids=unit.get('cable_ids')
        require(isinstance(ids,list) and ids,'电机工位缺绳号清单')
        for k in ids:
            require(named(k) and k in paths and k not in positions,'绳号未对应唯一的驱动工位')
            positions[k]=unit
    require(len(positions)==len(paths)==drive['cables'],'绳路明细与物料清单、驱动汇总不同')
    selected=set(data['select']['component_paths'])
    motion=data.get('motion')
    require(isinstance(motion,dict),'绳驱缺少同一组关节运动读数')
    tracks=observations(motion,'tracks')
    preloads,margins=[],[]
    samples_seen=0
    for key,line in paths.items():
        unit=positions[key]
        require(line.get('position')==unit['position'] and line.get('joint')==unit['joint']
                and all(line.get(role+'_path')==unit[role]['path'] for role in DRIVE_ROLES),
                key+' 绳路的工位、关节、主动件、固定座或输出端不符')
        contacts=line['contacts']
        require(contacts[0]['part']==line['motor_path'] and contacts[-1]['part']==line['output_path']
                and all(x['part'] in selected for x in contacts),key+' 绳路未按驱动次序连接到实选组件')
        source=line.get('limit_sha256')
        require(digest_ok(source) and source not in known_sources and source not in
                (row['evidence_sha256'],row['source_sha256'],drive['bom_sha256']),
                key+' 缺对应绳材的弯曲半径依据')
        limit=value_of(line,'min_radius_mm',positive=True)
        preloads.append(value_of(line,'preload_n',positive=True))
        # The last point is the terminal. A straight terminal has no sheave radius.
        seats=[(c['part'],c['feature']) for c in contacts[:-1]]
        for bend,site in zip(observations(line,'bends',len(seats)),seats):
            require((bend.get('part'),bend.get('feature'))==site,key+' 弯曲半径未对应卷筒与各导向件')
            margins.append(value_of(bend,'radius_mm',positive=True)-limit)
        track=[t for t in tracks if t.get('joint')==line['joint']]
        require(len(track)==1,key+' 未对应唯一运动轨迹')
        angle_samples=observations(track[0],'samples')
        for x,ref in zip(observations(line,'samples',len(angle_samples)),angle_samples):
            require(named(x.get('phase')) and x['phase']==ref.get('phase')
                    and value_of(x,'readback_rad')==value_of(ref,'readback_rad'),
                    key+' 绳路与关节实测姿态不一致')
            require(x.get('in_groove') is True and value_of(x,'tension_n',positive=True)>0,
                    key+' 绳路未确认在槽内并受张力')
            margins.append(value_of(x,'radius_mm',positive=True)-limit)
            samples_seen+=1
    check_minimum(drive,'preload_n',preloads)
    check_minimum(drive,'min_bend_margin_mm',margins)
    result.update(cable_samples=samples_seen)
    return result


def inspect_strand_torque(sample,expected,known_sources):
    """Signed tangential tension about the output pitch radius, not a bearing reaction."""
    wanted=set(expected)
    torques,margins=[],[]
    for line in observations(sample,'lines',len(wanted)):
        key=line.get('id')
        require(named(key) and key in wanted,'工况绳号缺失、重复或串轴')
        wanted.remove(key)
        direction=line.get('direction')
        rating=line.get('rating_sha256')
        require(type(direction) is int and direction in (-1,1) and digest_ok(rating)
                and rating not in known_sources and rating==expected[key],
                '绳力方向或工作限值缺独立依据 '+key)
        t=value_of(line,'tension_n',positive=True)
        limit=value_of(line,'working_limit_n',positive=True)
        require(t<limit,'绳力超过或达到工作限值 '+key)
        margins.append(limit-t)
        radius=value_of(line,'pitch_mm',positive=True)/1000
        torque=direction*t*radius
        require(math.isfinite(torque) and torque!=0,'绳力矩数值无效 '+key)
        torques.append(torque)
    demand=value_of(sample,'required_nm')
    try:
        output=math.fsum(torques)
    except OverflowError:
        raise Unavailable('绳力矩汇总溢出') from None
    require(math.isclose(output,demand,rel_tol=1e-12,abs_tol=0),
            '绳力矩与工况需求不符，核对方向、节圆半径和毫米换算')
    return margins


def inspect_load_cases(row,data,known_sources):
    """Horizontal floor and the supplied tipping edge. This path cannot certify a rating."""
    m=value_of(row,'mass_kg',positive=True)
    g=value_of(row,'gravity_m_s2',positive=True)
    material=row.get('material_sha256')
    require(digest_ok(material) and material not in known_sources and
            material not in (data['source']['sha256'],row['evidence_sha256']),
            '几何和测量摘要不能代替独立材料依据')
    expected={}
    if 'cable' in data:
        for line in data['cable']['paths']:
            expected.setdefault(line['joint'],{})[line['id']]=line['limit_sha256']
    selected=set(data['select']['component_paths'])
    ids=set()
    kinds=set()
    by_edge={}
    bearing,pressure,stress,strands=[],[],[],[]
    for case in observations(row,'cases',row['load_cases']):
        key,kind=case.get('id'),case.get('kind')
        require(named(key) and key.strip().casefold() not in ids and kind in ('static','extended','braking'),
                '受力工况缺少类别或编号重复')
        ids.add(key.strip().casefold())
        kinds.add(kind)
        require(named(case.get('edge')) and digest_ok(case.get('basis_sha256'))
                and case['basis_sha256'] not in known_sources,'缺少倾覆边或该工况的受力依据 '+key)
        d=value_of(case,'edge_distance_mm',positive=True)
        height=value_of(case,'com_height_mm',positive=True)
        accel=value_of(case,'outward_accel_m_s2',minimum=0)
        overturn=value_of(case,'external_moment_nm',minimum=0)
        require((kind!='braking' or accel>0) and (kind!='static' or accel==0),
                '制动与静载的向外等效加速度不符 '+key)
        reserve=m*(g*d-accel*height)/1000-overturn
        require(math.isfinite(reserve) and reserve>0,'指定倾覆边的静力余量不足 '+key)
        by_edge[key]=reserve
        visited=set()
        for link in observations(case,'connections'):
            part,face=link.get('path'),link.get('face')
            require(named(part) and part in selected and named(face) and (part,face) not in visited,
                    '工况缺实际承载件、支承面或同一面重复 '+key)
            visited.add((part,face))
            source=link.get('rating_sha256')
            require(digest_ok(source) and source not in known_sources and link.get('allowable_basis')=='working'
                    and source not in (data['source']['sha256'],row['evidence_sha256']),
                    '承载限值须有对应工况的工作许用依据 '+key)
            def force(k):return value_of(link,k,positive=True)
            bearing.append(force('bearing_allowable_n')-value_of(link,'bearing_n',minimum=0))
            nominal=force('normal_n')/force('area_mm2')
            require(math.isfinite(nominal) and nominal>0,'平均面压无效 '+key)
            pressure.append(force('pressure_allowable_mpa')-nominal)
            stress.append(force('stress_allowable_mpa')-value_of(link,'stress_mpa',minimum=0))
            require(min(bearing[-1],pressure[-1],stress[-1])>0,'支承载荷、面压或材料应力余量不足 '+key+' / '+part)
        if expected:
            remaining=set(expected)
            for output in observations(case,'outputs',len(expected)):
                joint=output.get('joint')
                require(named(joint) and joint in remaining,'工况与绳驱关节覆盖不一致 '+key)
                remaining.remove(joint)
                strands.extend(inspect_strand_torque(output,expected[joint],known_sources))
        else:
            require(case.get('outputs',[])==[],'无绳传动夹带绳力矩')
    require(kinds=={'static','braking','extended'},'缺静载、制动或伸臂工况明细')
    for key,readings in [('resisting_moment_margin_nm',by_edge.values()),('bearing_load_margin_n',bearing),
                         ('pressure_margin_mpa',pressure),('stress_margin_mpa',stress)]:
        check_minimum(row,key,readings)
    result=dict(cases_compared=len(by_edge),limiting_case=min(by_edge,key=by_edge.get),
                min_edge_margin_nm=min(by_edge.values()),min_pressure_margin_mpa=min(pressure),
                load_certified=False)
    if strands:result.update(min_strand_margin_n=min(strands))
    return result


def inspect_rigid_links(built,selected,drive):
    """A chain of effective Lock mates is rigid even if the summary claims one free axis."""
    graph={p:set() for p in selected['component_paths']}
    for kind,refs in built.values():
        if kind=='lock':
            for item in refs[1:]:
                graph[refs[0]].add(item)
                graph[item].add(refs[0])
    rigid={}
    for path in graph:
        if path in rigid:
            continue
        rigid[path]=path
        pending=[path]
        while pending:
            for item in graph[pending.pop()]:
                if item not in rigid:
                    rigid[item]=path
                    pending.append(item)
    require(rigid[selected['fixed_path']]!=rigid[selected['output_path']],'锁死输出端，实测自由度与锁定链矛盾')
    if drive:
        for unit in drive_bill(drive)['units']:
            motor,mount,output=(rigid[unit[k]['path']] for k in DRIVE_ROLES)
            require(output not in (motor,mount),'锁死输出端，电机壳或固定座与活动端刚性相连')


def inspect_mates(row, selected, drive=None):
    """Compare actual Mate2 subfeatures. A group or a creation count is not a constraint."""
    size=row.get('expected_mates')
    require(type(size) is int and size>0,'配合子特征缺预期数量')
    paths=set(selected['component_paths'])
    def snapshot(stage):
        items={}
        for m in observations(row,stage,size):
            ident=m.get('id')
            kind=m.get('kind')
            refs=m.get('paths')
            require(named(ident) and ident.strip().casefold() not in items,'编号缺失或重复')
            require(named(kind) and kind in ('concentric','coincident','hinge','lock','distance',
                    'parallel','perpendicular','angle','limit_angle','limit_distance','tangent',
                    'gear','symmetric','width','cam','rack_pinion','slot','screw','universal_joint'),
                    '类型无效，不能登记文件夹')
            require(m.get('suppressed') is False and all(type(m.get(k)) is int and m[k]==0
                    for k in ('error','warning')), '受抑制、求解失败或存在警告')
            require(isinstance(refs,list) and len(refs)>=2 and all(named(p) and p in paths for p in refs)
                    and len(set(refs))>=2, '未能识别相连的实际组件')
            items[ident.strip().casefold()]=(kind,tuple(sorted(refs)))
        return items
    try:
        built=snapshot('built')
        require(built==snapshot('reopened'),'重开前后参与者或类型不符')
        graph={k:set() for k in paths}
        for _,refs in built.values():
            for item in refs[1:]:
                graph[refs[0]].add(item)
                graph[item].add(refs[0])
        pending=[selected['fixed_path']]
        reached=set(pending)
        while pending:
            for neighbor in graph[pending.pop()]-reached:
                reached.add(neighbor)
                pending.append(neighbor)
        require(reached==paths,'部分组件没有连接到固定端')
        inspect_rigid_links(built,selected,drive)
    except Unavailable as exc:
        raise Unavailable('配合子特征 '+str(exc)) from exc


def inspect_motion(row, pose):
    wanted = {t['joint'] for t in pose['axes']}
    clearances = []
    for track in observations(row,'tracks',row['axes']):
        joint = track.get('joint')
        require(named(joint) and joint in wanted,'运动记录关节与轴表不一致')
        wanted.remove(joint)
        low,high,home = (value_of(track,k+'_rad') for k in ('lower','upper','home'))
        require(low<high and low<=home<=high,'关节上下限或零位无效')
        rejected = value_of(track,'refused_outside_rad')
        require(not low<=rejected<=high,'所报拒绝指令未越界')
        error = value_of(track,'allowed_error_rad',minimum=0)
        series = observations(track,'samples')
        phases = [s.get('phase') for s in series]
        require(phases[0]=='home' and phases[-1]=='return' and 'interior' in phases
                and all(phases.count(k)==1 for k in ('home','lower','upper','return')),
                '运动必须覆盖起点、两端、中间姿态和复位')
        bound = dict(home=home,lower=low,upper=high,**{'return':home})
        for sample in series:
            command = value_of(sample,'request_rad')
            actual = value_of(sample,'readback_rad')
            phase = sample.get('phase')
            require((low<command<high) if phase=='interior' else
                    named(phase) and command==bound.get(phase),'目标姿态与限位表不符')
            require(low<=actual<=high and abs(actual-command)<=error,
                    'motion.failed_poses 实际角度越界或未达到指令')
            require(sample.get('fixed_unchanged') is True and sample.get('follower_tracked') is True,
                    '固定件移动或输出件没有跟随')
            clearances.append(value_of(sample,'clearance_mm',positive=True))
    check_minimum(row,'min_free_clearance_mm',clearances)


def inspect_native_index(row,data):
    """One native file per product, for exports explicitly declaring this convention."""
    directory=row.get('native_index')
    root=next(g['product'] for g in row['read_tree']['groups'] if len(g['path'])==1)
    require(isinstance(directory,dict) and directory.get('model')==data['model']
            and directory.get('revision')==data['revision']
            and digest_ok(directory.get('tree_sha256')) and directory.get('root_product')==root
            and directory.get('export_sha256')==data['source']['sha256'],
            '原生目录与交换件的机型、修订、产品或原件依据不同')
    touched=set()
    def native_file(item,suffix,stem):
        require(isinstance(item,dict) and named(item.get('path')) and named(stem),
                '原生目录缺文件或产品名')
        name=item['path']
        p=PureWindowsPath(name)
        require(not p.anchor and p.as_posix()==name and '..' not in p.parts
                and all(part==part.strip() and not part.endswith('.') and not part.startswith('~$')
                        and not re.search(r'[<>:"|?*\x00-\x1f]',part) for part in p.parts)
                and p.suffix.casefold()==suffix and p.stem==stem and name.casefold() not in touched,
                '原生目录路径、后缀、产品名或复用关系不符 '+stem)
        touched.add(name.casefold())
        require(type(item.get('bytes')) is int and item['bytes']>0 and named(item.get('git_blob'))
                and re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})',item['git_blob']),
                '原生目录缺文件长度或 Git 对象编号 '+stem)
    native_file(directory.get('assembly'),'.sldasm',root)
    tree=row['read_tree']
    counts={}
    for occ in tree['instances']:
        product=tree['definitions'][occ['definition']]['product']
        counts[product]=counts.get(product,0)+1
    require(len(counts)==row['definitions'],'原生目录不能单凭同名产品推断不同配置的文件')
    for record in observations(directory,'parts',row['definitions']):
        product=record.get('product')
        require(named(product) and product in counts and type(record.get('occurrences')) is int
                and record['occurrences']==counts[product],
                '原生目录产品或安装次数不符')
        native_file(record,'.sldprt',product)
        del counts[product]
    return dict(product_files_compared=row['definitions'],installed_occurrences=row['instances'],
                native_reopen_verified=False)


def inspect_mount(row,data):
    """Compare finite, full cylindrical spans in the local basis of each installed motor."""
    structure=data['structure']
    require('coordinates' in structure, '电机孔阵缺装配位姿，不能用全局角度代替局部角度')
    require(row.get('source_sha256')==data['source']['sha256'] and digest_ok(row.get('reference_sha256'))
            and len({row['source_sha256'],row['reference_sha256'],row['evidence_sha256']})==3,
            '孔阵基准、读数和三维源件需有独立的版本依据')
    tol=value_of(row,'precision_mm',minimum=0)
    tree=structure['read_tree']
    instances={tuple(part['path']):part for part in tree['instances']}
    faces=set()
    bolts=set()
    axes=set()
    margins=[]
    def path(item,key='path'):
        seq=item.get(key)
        require(isinstance(seq,list) and all(named(x) for x in seq) and tuple(seq) in instances,
                '孔阵未指向装配树中的末级实例 '+key)
        return tuple(seq)

    def span(wall,role,expected,diameter,center,axis,location):
        label=location+' '+role
        require(isinstance(wall,dict) and wall.get('internal') is (role!='shaft'),
                label+' 缺圆柱读数或内外壁相反')
        part=path(wall)
        idx=wall.get('face')
        maximum=tree['definitions'][instances[part]['definition']]['faces']
        require(part==expected and type(idx) is int and 0<=idx<maximum and (part,idx) not in faces,
                label+' 圆柱面编号越界、重复或归属错误')
        faces.add((part,idx))
        radius=value_of(wall,'radius_mm',positive=True)
        require(abs(value_of(wall,'angle_rad',positive=True)-math.tau)<=1e-7,
                label+' 只有局部弧面，不能按整圆孔核对')
        require(abs(2*radius-diameter)<=tol,
                label+f' 直径 {2*radius:g} mm 与逐孔基准 {diameter:g} mm 不符')
        ends=[]
        for field in ('from_mm','to_mm'):
            point=wall.get(field)
            require(isinstance(point,list) and len(point)==3 and all(measured(v) for v in point),
                    label+' 缺完整的轴线端点')
            delta=[v-o for v,o in zip(point,center)]
            depth=sum(d*a for d,a in zip(delta,axis))
            offset=[d-depth*a for d,a in zip(delta,axis)]
            require(math.isfinite(depth) and math.hypot(*offset)<=tol,label+' 偏离分度圆或孔轴倾斜')
            ends.append((depth,offset))
        (lo,a),(hi,b)=sorted(ends)
        require(hi-lo>tol and math.isfinite(hi-lo),label+' 有效轴段不足')
        return lo,hi,radius,a,b

    def offset_at(c,z):
        lo,hi,_,a,b=c
        return [u+(v-u)*((z-lo)/(hi-lo)) for u,v in zip(a,b)]

    def clearance(shaft,other,label):
        lo,hi=max(shaft[0],other[0]),min(shaft[1],other[1])
        require(hi-lo>tol,label+' 杆身没有伸入该段')
        # Distance between two straight axes is convex on the common interval.
        offset=max(math.dist(offset_at(shaft,z),offset_at(other,z)) for z in (lo,hi))
        require(offset<=tol,label+' 与杆身不同轴')
        return other[2]-shaft[2]-offset

    require(all(type(row.get(k)) is int and row[k]>0 for k in ('station_count','count')),
            '孔阵与螺钉数量必须是正整数')
    for pattern in observations(row,'patterns',row['station_count']):
        motor,guide,target=(path(pattern,k) for k in ('motor','guide','receiver'))
        sign=pattern.get('sign')
        require(guide!=target and type(sign) is int and sign in (-1,1),'孔阵缺分离的过孔和对侧件或装入方向错误')
        pcd=value_of(pattern,'pcd_mm',positive=True)
        degrees=pattern.get('angles_deg')
        sizes=pattern.get('diameters_mm')
        require(isinstance(degrees,list) and degrees and all(measured(x) and 0<=x<360 for x in degrees)
                and len(set(degrees))==len(degrees) and isinstance(sizes,list) and len(sizes)==len(degrees),
                '孔阵的局部相位、逐孔直径或数量有误')
        expected=dict(zip(degrees,sizes))
        frame=instances[motor]['location']
        axis=[sign*k for k in frame[2::4]]
        for stack in observations(pattern,'stacks',len(degrees)):
            phase=value_of(stack,'angle_deg')
            require(phase in expected,'螺钉相位重复或不在孔阵表')
            diam=expected.pop(phase)
            require(isinstance(diam,list) and len(diam)==3 and all(measured(d) and d>0 for d in diam),
                    '须逐孔给出杆径、过孔直径和对侧孔径')
            place=(motor,sign,pcd,phase)
            require(place not in axes,'同一孔位重复计入')
            axes.add(place)
            label=f'{motor[-1]} PCD {pcd:g} mm {phase:g}°'
            angle=math.radians(phase)
            x,y=pcd/2*math.cos(angle),pcd/2*math.sin(angle)
            center=[frame[i]*x+frame[i+1]*y+frame[i+3] for i in (0,4,8)]
            screw=stack.get('shaft')
            require(isinstance(screw,dict),label+' 缺螺钉')
            bolt=path(screw)
            require(bolt not in bolts and bolt not in (motor,guide,target),label+' 杆身实例复用或装错')
            bolts.add(bolt)
            shaft,hole,entry=(span(stack.get(k),k,part,d,center,axis,label)
                              for k,part,d in zip(('shaft','hole','entry'),(bolt,guide,target),diam))
            require(hole[1]<=entry[0]+tol,label+' 过孔和对侧孔的装入顺序错误或相互穿入')
            margin=clearance(shaft,hole,label+' 过孔')
            require(margin>tol,label+' 过孔没有可分辨的径向余量')
            clearance(shaft,entry,label+' 对侧孔')
            margins.append(margin)
    require(len(margins)==row['count'],'孔阵实测总数与螺钉数不同')
    return dict(axes_compared=len(margins),min_radial_mm=min(margins),axis_precision_mm=tol)


def inspect_datums(row,data):
    """A placement matrix maps local unit vectors to its columns, not to its rows."""
    require(row.get('source_sha256')==data['source']['sha256']!=row['evidence_sha256']
            and row.get('joint')==data['joint'],'接口基准机型、关节或原件不符')
    origin=row.get('frame')
    dp=value_of(row,'precision_mm',minimum=0)
    dr=value_of(row,'precision_rotation',minimum=0)
    def index(items):
        table={}
        for item in items:
            name=item.get('name')
            role=item.get('role')
            require(named(name) and name not in table and role in ('parent','flange','tool','adjacent'),
                    '接口基准名称重复、为空或缺用途')
            require(item.get('has_visual') is (role!='tool'),'工具坐标系与实体零件混淆 '+name)
            xyz=vector3(item,'origin_mm')
            axes=item.get('axes')
            require(isinstance(axes,list) and len(axes)==3 and
                    all(isinstance(a,list) and len(a)==3 and all(measured(v)for v in a) for a in axes),
                    '缺三个局部单位轴在同一坐标系中的分量')
            x,y,z=axes
            require(all(abs(math.hypot(*a)-1)<1e-7 for a in axes)
                    and abs(sum(i*j for i,j in zip(x,y)))<1e-7
                    and all(abs(x[i-2]*y[i-1]-x[i-1]*y[i-2]-z[i])<1e-7 for i in range(3)),
                    '接口基准存在镜像、缩放或非正交轴')
            table[name]=(role,xyz,x+y+z)
        require(named(origin) and origin in table and table[origin][0]=='parent'
                and sum(t[0]=='parent'for t in table.values())==1
                and {'flange','tool'}<={t[0]for t in table.values()},
                '接口须标明父系、装接端和无实体工具系')
        return table
    reference=index(observations(row,'reference'))
    measured_frames=index(observations(row,'measured'))
    require(reference.keys()==measured_frames.keys(),'接口坐标系漏项或串侧')
    for key,(role,point,basis) in reference.items():
        other,check,axes=measured_frames[key]
        require(role==other and math.dist(point,check)<=dp,'装接原点或工具坐标系位置错误 '+key)
        require(all(abs(a-b)<=dr for a,b in zip(basis,axes)),'局部轴方向错误，查矩阵行列和坐标系 '+key)
    return dict(datums_compared=len(reference))


def inspect_rims(row,bodies):
    """A circular mouth is identified by carrier, coordinates and station, not by its count."""
    seen=set()
    compared=0
    for group in observations(row,'patterns'):
        carrier=group.get('body')
        axes=group.get('axes')
        require(named(carrier) and carrier in bodies and axes in ('XY','XZ','YZ')
                and (carrier,axes) not in seen,'端面圆口缺承载件或投影基准重复')
        seen.add((carrier,axes))
        precision=value_of(group,'precision_mm',minimum=0)
        def inventory(items):
            d={}
            centers=set()
            for item in items:
                key=item.get('id')
                point=item.get('center_mm')
                require(named(key) and key not in d and isinstance(point,list) and len(point)==2 and
                        all(measured(v)for v in point) and tuple(point) not in centers,
                        '端面圆口重复、缺编号或圆心不完整')
                centers.add(tuple(point))
                d[key]=(point,value_of(item,'diameter_mm',positive=True))
            return d
        raw=inventory(observations(group,'reference'))
        actual=inventory(observations(group,'measured'))
        require(raw.keys()==actual.keys(),'端面圆口数量或身份有误 '+carrier)
        for key,(center,diameter) in raw.items():
            p,d=actual[key]
            require(math.dist(p,center)<=precision and abs(d-diameter)<=precision,
                    '端面圆口中心或直径与原件不符 '+carrier+' / '+key)
        compared+=len(raw)
    return compared


def inspect_interface(row,data):
    """Single-pose closed regions. A zero overlap alone is not a mating or clearance certificate."""
    require(row.get('source_sha256')==data['source']['sha256']!=row['evidence_sha256']
            and row['evidence_sha256']!=data['datum']['evidence_sha256'],'接口测量未绑定独立读回证据')
    require(value_of(row,'control_touch_mm3')==0 and value_of(row,'control_overlap_mm3',positive=True)>0
            and value_of(row,'control_contained_mm3',positive=True)>0,'相切、相交和内含控制不完整')
    roles={d['name']:d['role'] for d in data['datum']['reference']}
    bodies={}
    kinds=set()
    for part in observations(row,'bodies'):
        name,frame=part.get('id'),part.get('frame')
        require(named(name) and name not in bodies and named(frame) and frame in roles
                and roles[frame]!='tool' and digest_ok(part.get('evidence_sha256')),
                '实体名称重复、工具系冒充零件或缺网格来源')
        kinds.add(roles[frame])
        for key in ('faces','raw_open_edges','merged_open_edges','multiple_edges','duplicates','self_crossings'):
            x=part.get(key)
            require(type(x) is int and (x>=4 if key=='faces' else x>=0 if key=='raw_open_edges' else x==0),
                    '闭体拓扑不符 '+name+' / '+key)
        tol=value_of(part,'merge_mm',minimum=0)
        delta=value_of(part,'max_shift_mm',minimum=0)
        require(delta<=tol and (not part['raw_open_edges'] or delta>0) and part.get('outward') is True,
                '闭体合并缺口、位移或朝向未核 '+name)
        bodies[name]=value_of(part,'volume_mm3',positive=True)
    require({'parent','flange'}<=kinds,'缺父件或连接件的实体')
    circles=inspect_rims(row,bodies)
    pairs=set()
    conflicts=[]
    for pair in observations(row,'pairs',len(bodies)*(len(bodies)-1)//2):
        a,b=pair.get('first'),pair.get('second')
        require(named(a) and named(b) and a in bodies and b in bodies and a!=b and
                frozenset((a,b)) not in pairs and digest_ok(pair.get('input_sha256')),
                '未覆盖独立的几何对或缺少成对输入证据')
        pairs.add(frozenset((a,b)))
        for key,part in [('first_mm3',a),('second_mm3',b)]:
            require(value_of(pair,key,positive=True)==bodies[part], '布尔运算与输入体积不符 '+part)
        overlap=value_of(pair,'common_mm3',minimum=0)
        require(overlap<=min(bodies[a],bodies[b]) and pair.get('positive') is (overlap>0),
                '布尔交集与体积或相交状态不符')
        if overlap>0:
            conflicts.append(f'{a} / {b} {overlap:.8g} mm³')
    require(not conflicts,'接口实体穿透 '+ '，'.join(conflicts[:8]))
    return dict(rims_compared=circles,pairs_compared=len(pairs),assembly_verified=False)


def inspect_xde(row):
    """A STEP reader can transfer all the shapes despite invalid product declarations."""
    tree = row['xde']
    require(isinstance(tree,dict), '缺 STEP 装配树证据')
    log = tree.get('parser_log')
    if isinstance(log,str) and re.search(r'Complex\s+Type\s+incorrect[^\n]*(?:PLANE|SOLID)_ANGLE_UNIT',log,re.I):
        raise Unavailable('角度单位子类型顺序异常，请核对平面角和立体角的声明')
    require(tree.get('read_status')=='IFSelect_RetDone' and isinstance(log,str) and
            not re.search(r'ERR\s+StepFile|Incorrect Syntax|Undefined Parsing|Entity has illegal type'
                          r'|Complex\s+Type\s+incorrect|Count of Parameters is not|Fails Count\s*:\s*[1-9]',log,re.I),
            'STEP 解析错误，请核对复合单位、产品上下文和原始输出')
    leaves=tree.get('leaves')
    require(type(leaves) is int and 0<leaves<=row['valid_solids'],'STEP 解析错误或装配关系不符 leaves')
    if 'leaf_solid_counts' in tree:
        counts=tree['leaf_solid_counts']
        require(isinstance(counts,list) and len(counts)==leaves
                and all(type(n) is int and n>0 for n in counts) and sum(counts)==row['valid_solids'],
                'STEP 末级实例的内部实体数不完整')
    else:
        require(leaves==row['valid_solids'],'STEP 解析错误或装配关系不符 leaves')
    if 'instances' in row:
        require(type(row['instances']) is int and leaves==row['instances'],'STEP 末级实例数与选件数不符')
    for field,expected in [('model_errors',0),('unresolved_warnings',0),
                           ('wrong_parent',0),('missing_references',0),
                           ('root_products',1)]:
        require(type(tree.get(field)) is int and tree[field]==expected,
                'STEP 解析错误或装配关系不符 '+field)
    require(type(tree.get('expected_groups')) is int and type(tree.get('groups')) is int
            and 0<tree['groups']==tree['expected_groups'],'装配分组丢失或改变')


def _inspect_stage(stage, data, joints, known_sources):
    """Validate a measurement packet. Geometry and authenticity are checked by the sender."""
    scope = data['scope']
    graphics = scope=='graphics'
    ref = scope in ('reference','structure','mount','cable','interface') or graphics
    if stage=='cable' and scope=='assembly' and not cable_units(data):
        require('cable' not in data and not any('cable_ids' in u for u in drive_bill(data['drive'])['units'])
                and not any(k in data['drive'] for k in ('cables','routed','preload_n','min_bend_margin_mm')),
                '非绳驱工位夹带绳路申报')
        return {}
    r = data.get(stage)
    require(isinstance(r,dict) and r, '缺少 '+stage+' 测量记录')
    if ((not ref and stage!='source') or (graphics and stage in ('graphics','reopen'))
            or stage in ('structure','mount','cable','datum','interface')):
        require(r.get('revision')==data['revision'] and digest_ok(r.get('evidence_sha256')),
                stage+' 缺本版原始测量记录摘要或修订号不符')

    def count(key, minimum=1):
        n = r.get(key)
        require(type(n) is int and n>=minimum,stage+'.'+key+' 应为不小于 '+str(minimum)+' 的整数')
        return n

    def apply(rule):
        for k in rule['zero']:
            require(count(k,0)==0,stage+'.'+k+' 未清零')
        for k in rule['positive_mm']+rule['positive']:
            require(measured(r.get(k)) and r[k]>0,stage+'.'+k+' 缺实测正值')
        for group in rule['equal']:
            first = count(group[0])
            for other in group[1:]:
                require(count(other)==first,stage+'.'+group[0]+' 与 '+other+' 不一致')

    if stage!='graphics':
        apply(MEASUREMENTS[stage])
    if not ref and stage in ENGINEERING_ONLY:
        apply(ENGINEERING_ONLY[stage])
    if stage=='fits':
        inspect_fasteners(r)
        return
    if stage=='install':
        require(len(data['fits']['fasteners'])==r['fasteners'],'装入顺序与逐颗检查清单不符')
        return

    if stage=='source':
        require(named(data.get('revision')) and r.get('revision')==data['revision']
                and r.get('model')==data['model'],'机型或修订不一致')
        require(r.get('units')=='mm' and digest_ok(r.get('sha256')), '缺原件摘要或尚未按毫米核对')
        require(known_sources.get(r['sha256'],data['model'])==data['model'],'已知 STEP 原件的机型与本次申报不符')
        require(scope=='mount' or 'mount' not in data, '有孔阵明细时须选 mount 独立核对')
        require(scope in ('assembly','cable') or 'cable' not in data,'绳路须在独立几何或整机分支复核')
        require(scope=='interface' or not any(k in data for k in ('datum','interface')),
                '端面和工具坐标系须走接口复核')
        if scope=='interface':
            require(named(data.get('joint')) and data['joint'] in joints,'接口缺本机型关节')
        if scope in ('cable','interface'):
            require(not any(k in data for k in ('partition','pose','graphics','structure','reopen','select','exchange')),
                    '局部几何不可夹带其他装配或工程结论')
        if scope in ('structure','mount'):
            require(r.get('kind') in ('cad','step') and not any(
                k in data for k in ('partition','pose','graphics','reopen','select','exchange')),
                    '装配关系需独立的 CAD 或 STEP 树，不能一并申报实机或选件')
        allowed = ('mesh','cad','step') if ref else ('drawing','native','cad')
        require(r.get('kind') in allowed,'原始外形图形只能进入参照分支，工程件需图纸或 CAD 依据')
        if ref:
            require(data.get('drive_claim',False) is False and not any(
                k in data for k in ('drive','fits','features','mates','motion','install','loadpath')),
                '参照分支不能包含工程验收或驱动结论')
        if not ref:
            require(named(data.get('joint')) and data['joint'] in joints if scope in ('joint','sketch','sweep','bores') else named(data.get('assembly')),
                    '未指定待测关节或整机')
            require(scope not in ('sweep','bores') or not any(k in data for k in ('mates','motion','features','fits')),
                    '预定姿态不能作为实际配合、特征或运动的验收结果')
            require(scope=='assembly' or (data.get('drive_claim',False) is False
                    and not any(k in data for k in ('drive','install','loadpath'))),
                    '局部试装不能证明传动，需按整机路径复核')
    elif stage=='structure':
        inspect_structure(r,data)
        if 'native_index' in r:
            return inspect_native_index(r,data)
        return {}
    elif stage=='mount':
        return inspect_mount(r,data)
    elif stage=='datum':
        return inspect_datums(r,data)
    elif stage=='interface':
        return inspect_interface(r,data)
    elif stage=='partition':
        require(count('regions')<=r['input_faces'] and
                (count('non_solid',0)==r['regions'] if graphics else count('non_solid',0)<r['regions']),
                '分区数量无效或没有可读实体')
        if r['non_solid'] or 'graphics_only' in r:
            require(count('graphics_only',0)==r['non_solid'],'非实体区须单列为图形')
    elif stage in ('select','graphics'):
        paths = r.get('component_paths')
        require(isinstance(paths,list) and len(paths)>=2 and all(named(p) for p in paths),
                '应能分别点选固定侧与活动侧，缺少实例路径')
        require(len({p.strip().casefold() for p in paths})==len(paths)==count('expected'),'有重名、漏选或无法隔离的实例')
        files = picked_files(r,paths)
        if graphics:
            # Report mismatching files first. The total cannot reveal a swapped part.
            count('input_faces')
            check_graphics_manifest(r,r,files)
            apply(MEASUREMENTS[stage])
            inspect_graphic_evidence(r,r)
            require(r['expected']==data['partition']['regions'] and len(set(files.values()))==len(paths)
                    and r['input_faces']==data['partition']['input_faces']
                    and r.get('geometry') in ('count_only','bounds_checked','triangles_checked'),
                    '图形装配缺项或独立文件和几何核对范围不符')
            return
        require(r.get('fixed_path') in paths and r.get('output_path') in paths
                and r['fixed_path']!=r['output_path'],'缺少独立固定端和输出端')
    elif stage=='drive':
        require(r.get('source_model')==data['model'] and digest_ok(r.get('bom_sha256')),
                '缺本机型传动明细，其他机型电机不可代用')
        require(r['bom_sha256'] not in known_sources,'已知 STEP 外形件不能充当本机型电机物料明细')
        require(r.get('type') in ('cable','direct','geared','mixed'),'传动形式未核')
        inspect_drive(r,data,joints,known_sources,'select')
        if cable_units(data):
            apply(CABLE_ONLY)
    elif stage=='cable':
        return inspect_cable(r,data,known_sources)
    elif stage=='bores':
        inspect_bores(r,data)
    elif stage=='sweep':
        inspect_sweep(r)
    elif stage=='sketch':
        paths=r.get('component_paths')
        require(isinstance(paths,list) and paths and all(named(k) for k in paths)
                and len({p.strip().casefold() for p in paths})==len(paths),'待测件明细无效')
        inspect_profiles(r,paths)
    elif stage=='features':
        require(count('parts')==data['select']['expected'],'实例数与零件检查表不一致')
        count('editable_parts')
        require(r['editable_parts']+count('supplier_parts',0)==r['parts'],'可编辑件及有来源采购件未覆盖全部实例')
        require(digest_ok(r.get('comparison_basis_sha256')),'缺少本次几何比较依据')
        inspect_geometry(r,data['select']['component_paths'])
    elif stage=='pose':
        expected = data['partition']['regions'] if ref else data['select']['expected']
        require(r['instances']==expected,'变换数量与分件数量不一致')
        if not ref:
            inspect_axes(r,data,joints)
    elif stage=='mates':
        require(r['required_dof']==data['pose']['joint_axes'],'自由度与已核实的关节轴数量不符')
        inspect_mates(r,data['select'],data.get('drive'))
    elif stage=='motion':
        require(r['axes']==data['mates']['measured_dof'],'运动检查未覆盖全部关节')
        require(r.get('collision_control_detected') is True,'干涉正对照未生效')
        inspect_motion(r,data['pose'])
    elif stage=='exchange':
        if 'xde' in r:
            inspect_xde(r)
        if ref:
            p = data['partition']
            require(r['valid_solids']==p['regions']-p['non_solid'],'实体数与来源分区不一致')
        else:
            require(r['instances']==data['select']['expected'] and r['valid_solids']>=r['instances'],
                    '按装配实例展开后的实体数未覆盖全部已选零件')
        require(r.get('units')=='mm' and digest_ok(r.get('sha256')), '交换件单位或摘要缺失')
    elif stage=='reopen':
        built = data['graphics'] if graphics else data['select']
        require(r['expected']==built['expected'],'独立重开实例数不一致')
        require(r.get('copy_read_only') is True and digest_ok(r.get('assembly_sha256')),
                '缺少只读副本重开证据')
        warning = count('warnings',0)
        policy = READ_ONLY_EXCEPTION
        require(warning in (policy['default_warning_mask'],policy['only_bit']),
                '只允许主动请求且核实为只读的单独警告位')
        require(all(r.get(k) is True for k in policy['require_true']),
                '未核实主动只读请求与全部文档的实际只读状态')
        apply(policy)
        require(r['expected_documents']>=2 and digest_ok(r.get(policy['checksum'])),
                '缺少总装与全部引用副本的只读路径清单')
        paths = built['component_paths']
        originals,copies = (picked_files(row,paths) for row in (built,r))
        if scope=='assembly':
            inspect_drive(data['drive'],data,joints,known_sources,'reopen')
        if graphics:
            check_graphics_manifest(built,r,copies)
            inspect_graphic_evidence(built,r)
        require(set(originals.values()).isdisjoint(copies.values())
                and all(originals[k].name.casefold()==copies[k].name.casefold() for k in paths)
                and len(set(originals.values()))==len(set(copies.values()))
                and len(set(copies.values()))+1<=r['expected_documents'],
                '点选重开副本跳回原件，或文档映射缺项')
    elif stage=='loadpath':
        require(r.get('static') is True and r.get('braking') is True and r.get('extended') is True,
                '未覆盖静载、制动与伸臂工况')
        return inspect_load_cases(r,data,known_sources)
    else:
        raise Unavailable('未知的复核节点 '+stage)


# Only measurement stages are exposed here. The library and restoration package
# stay independent of the caller's model names, joint lists and source digests.
_MEASUREMENT_STAGES = {
    'reference': ('source', 'partition', 'pose', 'exchange'),
    'graphics': ('source', 'partition', 'pose', 'graphics', 'reopen'),
    'joint': ('source', 'select', 'features', 'pose', 'fits', 'mates', 'motion', 'exchange', 'reopen'),
    'assembly': ('source', 'select', 'drive', 'cable', 'features', 'pose', 'fits', 'mates',
                 'motion', 'install', 'exchange', 'reopen', 'loadpath'),
    'sketch': ('source', 'sketch'),
    'sweep': ('source', 'sweep'),
    'bores': ('source', 'bores'),
    'structure': ('source', 'structure'),
    'mount': ('source', 'structure', 'mount'),
    'cable': ('source', 'cable'),
    'interface': ('source', 'datum', 'interface'),
}


def inspect_measurements(data, *, joints=(), known_sources=None):
    """Check one normalized measurement packet. No CAD, file reads or physical approval.

    Supply the allowed joint names independently. A caller may also supply an
    independently verified mapping of source digests to model identifiers.
    """
    require(isinstance(data, dict), '需要测量对象')
    scope = data.get('scope')
    require(named(scope) and scope in _MEASUREMENT_STAGES and named(data.get('model')),
            '缺少模型或不支持的复核范围')
    stages = _MEASUREMENT_STAGES[scope]
    require(isinstance(joints, (tuple, list, set, frozenset)) and all(named(j) for j in joints),
            '关节清单无效')
    if known_sources is None:
        known_sources = {}
    require(isinstance(known_sources, dict)
            and all(digest_ok(k) and named(v) for k, v in known_sources.items()),
            '来源映射无效')
    unexpected = set(data).intersection(MEASUREMENTS).difference(stages)
    require(not unexpected, 'source 当前范围未覆盖测量项 ' + ', '.join(sorted(unexpected)))
    result = dict(scope=scope, checked=[], verified_geometry=False, manufacturing=False)
    for stage in stages:
        try:
            metrics = _inspect_stage(stage, data, joints, known_sources)
        except Unavailable as exc:
            raise Unavailable(stage + ' ' + str(exc)) from exc
        except (KeyError, IndexError, TypeError, AttributeError, OverflowError) as exc:
            raise Unavailable(stage + ' 测量字段缺失、格式不符或数值越界') from exc
        if metrics:
            result.update(metrics)
        if stage != 'cable' or 'cable' in data:
            result['checked'].append(stage)
    if scope == 'graphics':
        level = data['graphics']['geometry']
        result.update(geometry_basis=level, selection_ids_matched=True,
                      full_triangles_claimed=level == 'triangles_checked')
    if scope in ('structure', 'mount'):
        tree = data['structure']
        result['placements_compared'] = tree['instances'] if 'coordinates' in tree else 0
    return result


def safe(path, directory=False):
    """Reject symlinks, Windows directory junctions and special files, including dangling links."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    reparse = getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
    regular = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    require(regular and not reparse, '路径类型或重定向异常，停止读写 ' + path.name)
    return True


def ensure_dir(path):
    if not safe(path, True):
        path.mkdir(exist_ok=True)
        require(safe(path, True), '目录不可用 ' + path.name)


def settings(base):
    path = base/'settings.json'
    if not safe(path):
        return set()
    cfg = json.loads(path.read_text(encoding='utf-8-sig'))
    require(isinstance(cfg, dict) and set(cfg) == {'disabled_skills'}, '不支持的项目设置')
    disabled = cfg['disabled_skills']
    require(isinstance(disabled, list) and all(v in NAMES for v in disabled), '禁用技能名称无效')
    return set(disabled)


def restore(path, data):
    """Publish a complete file only if absent. No follow/replace of a concurrent writer's file."""
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as tmp:
            name = tmp.name
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            return False
        return True
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


class Library:
    def __init__(self):
        self.recovered = []
        self.from_memory = []
        self.skills = {}
        self.missing = []
        self.hashes = {}
        self.disabled = set()
        self.seed = None
        self.seed_status = '未检查'
        self.tree = {}
        self.records = {}
        self.index = {}

    def load_seed(self):
        p = BASE/'seed.zip'
        if not safe(p):
            self.seed_status = '缺失'
            return
        content = p.read_bytes()
        if sha(content) != BUNDLE:
            self.seed_status = '摘要不符'
            return
        with zipfile.ZipFile(io.BytesIO(content)) as package:
            require(sorted(package.namelist()) == sorted([*PINS, 'manifest.json']), '恢复包目录异常')
            require(json.loads(package.read('manifest.json')) == PINS, '恢复包版本不匹配')
        self.seed = content
        self.seed_status = '可用'

    def get(self, name):
        path = LIB/name
        folder = LIB
        for part in Path(name).parts[:-1]:
            folder /= part
            ensure_dir(folder)
        present = safe(path)
        if present:
            local = path.read_bytes()
            if sha(local) == PINS[name]:
                return local
        if self.seed is None:
            self.missing.append(name)
            return None
        with zipfile.ZipFile(io.BytesIO(self.seed)) as package:
            raw = package.read(name)
        require(sha(raw) == PINS[name], '恢复内容不匹配 ' + name)
        if not present:
            try:
                created = restore(path, raw)
            except (PermissionError, OSError):
                # For read-only or non-hardlink volumes, the verified in-memory source still works.
                created = False
            if safe(path) and sha(path.read_bytes()) == PINS[name]:
                if created:
                    self.recovered.append(name)
                return raw
        # Modified work files stay untouched and never become reasoning input.
        self.from_memory.append(name)
        return raw

    def load(self):
        require(set(PINS) == FILES | set(RULES), '入口缺少完整资源清单')
        require(safe(BASE, True), '缺少 arm_agent 目录，请从同版包恢复 seed.zip')
        self.disabled = settings(BASE)
        self.load_seed()
        ensure_dir(LIB)
        for name in sorted(PINS):
            if RULES.get(name) in self.disabled:
                continue
            raw = self.get(name)
            if raw is None:
                continue
            require(sha(raw) == PINS[name], '加载失败 ' + name)
            self.hashes[name] = PINS[name]
            if name in RULES:
                body = raw.decode('utf-8')
                require(body.startswith('---\nname: ' + RULES[name] + '\n') and '\n---\n' in body[4:], '技能正文无效')
                self.skills[RULES[name]] = body
            elif name == 'decision-tree.json':
                self.tree = json.loads(raw)
            elif name == 'decision-index.json':
                self.index = json.loads(raw)
            elif name == 'cases.json':
                self.records = json.loads(raw)
        require(not (FILES & set(self.missing)), '缺少可信的决策资料，需恢复同版 seed.zip')
        self.validate()

    def validate(self):
        nodes = self.tree['nodes']
        require(self.tree['version'] == 1 and self.tree['writers'] == 1 and not self.tree['automatic_release'], '工作流版本不符')
        require(self.records and self.records.keys() == self.index['docs'].keys(), '案例索引不全')
        require(all(key in self.records for group in self.index['terms'].values() for key in group), '倒排记录失效')
        done = set()
        while len(done) < len(nodes):
            ready = {k for k, n in nodes.items() if set(n['requires']) <= done} - done
            require(ready, '依赖不存在或成环')
            done.update(ready)
        for key, node in nodes.items():
            require(set(node['skills']) <= set(NAMES) and self.records[node['correct']]['status']=='correct', key)
            require(node['errors'] and all(key in self.records[e]['retry'] for e in node['errors']), key)
        for key, r in self.records.items():
            require(r['node'] in nodes and r['id']==key, key)
            if r['status'] == 'error':
                require(self.records[r['baseline']]['status']=='correct' and r['fix'] and r['recheck'], key)

    def report(self):
        return dict(ready=True, cad_started=False, automatic_release=False, seed=self.seed_status,
                    recovered=self.recovered, from_memory=self.from_memory, hashes=self.hashes,
                    missing=self.missing, disabled=sorted(self.disabled), skills=sorted(self.skills),
                    nodes=len(self.tree.get('nodes', {})), cases=len(self.records))


def normalize(text):
    return unicodedata.normalize('NFKC', text).lower().strip()


def search(lib, words, model=None, joint=None, status=None, limit=8, broad=False,
           purpose=False, minimum=False):
    """Require all terms for find, rank partial matches for a natural-language task."""
    words = list(dict.fromkeys(words))
    if not words:
        return []
    exact = {w:set(lib.index['terms'].get(w, [])) for w in words}
    ranked = []
    for key, (heading, content) in lib.index['docs'].items():
        r = lib.records[key]
        if (model and r['model'] != model) or (joint and joint not in r['joints']) or (status and r['status'] != status):
            continue
        score, matches = 0, 0
        for w in words:
            if key.lower() == w:
                score += 150
            elif key in exact[w]:
                score += 15
            elif w in heading and not w.isdecimal():
                score += 9
            elif w in content and not w.isdecimal():
                score += 3
            else:
                continue
            matches += 1
        if not matches or (not broad and matches != len(words)):
            continue
        score += 30*matches
        if purpose and key == lib.tree['nodes'][r['node']]['correct']:
            purpose_text = lib.tree['nodes'][r['node']]['purpose']
            score += 24 + 22*sum(w in purpose_text for w in words)
        if minimum and r['source']=='native_port':
            score += 12 + 10/(1+r['measured']['moving'])
        score += {'observed':9, 'revision':6, 'decision':5, 'native_mutation':4,
                  'native_bore':6, 'offline_drill':-2}.get(r['source'], 0)
        if joint and r['joints'] == [joint]:
            score += 7
        ranked.append((-score, key))
    ranked.sort()
    if broad and ranked:
        ranked = [(s,k) for s,k in ranked if s <= ranked[0][0]*.72]
    return [key for _,key in ranked[:limit]]


TOPICS = {
    'sw-interfaces': ('孔','螺丝','螺钉','螺纹','安装面','法兰','止口','同轴','触底','余底','旋入','错相','定位销','支承','电机','安装','pcd','flange','bolt'),
    'sw-motion': ('运动','姿态','干涉','接触','碰撞','插拔','插头','接口','端口','量规','夹爪','装入','预装','装配','合拢','调试口','间隙','轨迹','motion'),
    'sw-native-rebuild': ('重开','重建','原生','保存','警告','错误码','warn','32','实体','读回','solidwork','草图','com 会话','实例','sldasm','sldprt'),
}
KEYWORDS = ('基座','臂长','肩轴','肩部','底板','尺寸','整臂','用途','图纸','同心孔','沉孔','偏心','相位','触底','法兰悬空','孔位',
            '转子','偏移','警告','会话','重开','共享实例','进程','插头','阻挡','联接','校验',
            '未挂载','没有挂载','自动挂载','误装','导轨','光孔误装螺钉','夹紧层','径向','孔深','合拢','滑块','指尖','触达','双销',
            '固定端','输出','定位孔','光孔','留孔','过短','余量','供电','越界','插拔','上限','导轨','立柱','无挂载',
            '挂载','启动','缺失','技能','索引','禁用','错相','损坏','版本','恢复','重建','加载','法兰','螺丝孔','螺钉',
            '螺丝','电机接口','前壳','背面','背孔','原生','闭合','预装','承压','顺序','支架','时间戳')


def is_build(q, mode):
    """Only expose results for a review. Default ambiguous work orders to the blind view."""
    if mode != 'auto':
        return mode == 'build'
    # An explicit diagnostic phrase may refer to a past rebuild, not a new modeling request.
    stripped = re.sub(r'重建(?:时|后|的)?(?:警告|错误|报错|故障|异常|失败)', '警告', q)
    create = ('建模','重建','建一个','训练','设计','复刻','建零件','复建','创建','生成模型',
              '构建','画','绘制','绘图','制作','建一','做个','做一','先做','再做','按图做','照图','按图',
              '搭建','还原','复原','二维图','三维模型')
    if any(w in stripped for w in create) or re.search(
            r'\b(?:build|rebuild|make|draw|draft|create|model|modeling|design|train|reconstruct)\b',stripped):
        return True
    review = ('查','复核','核对','验证','看看','复盘','检索','比较','对比','分析','解释','说明','如何','怎么',
              '为什么','原因','哪','什么','作用','用途','功能','问题','错误','故障','异常','失败','处理','修复',
              '加载','缺失','技能','索引','挂载','启动','触底','余底','偏移','错相','同心孔','越界','插拔','误装',
              '最小','受阻','挡住','悬空','警告','重开','病例','案例','交接','报告','回执','证据','warn','replay',
              'review','inspect','check','find','lookup','diagnose','error')
    term = re.fullmatch(r'(?:[jlr][1-8]_(?:out|fixed)_\d+|螺丝孔|螺钉孔|定位孔|盲孔|沉孔|法兰|电机接口|量规)',q)
    return not (any(w in q for w in review) or term)


def select_nodes(lib, model, joint):
    """Return a topologically ordered list including indirect and cross-model prerequisites."""
    result, seen = [], set()
    def add(key):
        if key in seen:
            return
        n = lib.tree['nodes'][key]
        for parent in n['requires']:
            add(parent)
        seen.add(key)
        result.append(dict(node=key, purpose=n['purpose'], requires=n['requires'], skills=n['skills']))
    for key,n in lib.tree['nodes'].items():
        if model and not key.startswith(('sw.',model+'.')):
            continue
        if joint and n['joints'] and joint not in n['joints']:
            continue
        add(key)
    return result


def task_context(lib, text, args, out):
    q = normalize(text)
    require(q, '需要任务原句')
    build = is_build(q,args.mode)
    out['mode'] = 'build' if build else 'review'
    required = {'sw-evidence'}
    for name, tokens in TOPICS.items():
        if any(w in q for w in tokens):
            required.add(name)
    if build:
        required.update(NAMES)
    purpose = any(t in q for t in ('作用','用途','干什么','用来','有什么用','目的','功能'))
    extract = q.replace('螺丝','螺钉').replace('定位孔','定位光孔')
    terms = re.findall(r'[a-z][a-z0-9_.=-]*', extract)
    if re.search(r'(?:法兰|转子).{0,5}(?:偏移|平移|移位)',q):
        terms += ['移动','转子']
    terms += [s for s in KEYWORDS if s in extract]
    terms += [w for vs in TOPICS.values() for w in vs if len(w)>1 and w in extract]
    if '32' in q and ('warn' in q or '警告' in q or '错误码' in q):
        terms.append('warn=32')
    terms = [s for s in terms if not any(s!=other and s in other for other in terms)]
    has_b = 'b601' in q or '单臂' in q
    has_o = 'openarm' in q or 'open arm' in q or '双臂' in q
    model = args.case if args.case else ('b601' if has_b else 'openarm') if has_b != has_o else None
    if has_b != has_o and args.case:
        require(args.case==('b601' if has_b else 'openarm'), '指定机型与任务原句不一致')
    joints = list(dict.fromkeys(j.upper() for j in re.findall(r'(?<![a-z0-9])([jlr][1-8])(?![a-z0-9])',q)))
    for side, number in re.findall(r'(左|右)(?:臂|侧)?\s*第?([一二三四五六七八1-8])(?:轴|关节)',q):
        j = ('L' if side=='左' else 'R') + (number if number.isdigit() else str('一二三四五六七八'.index(number)+1))
        if j not in joints:
            joints.append(j)
            terms.append(j.lower())
        if '转子' in q:
            terms.append(j.lower()+'_rotor')
    if args.joint and joints:
        require(args.joint in joints,'指定关节与任务原句不一致')
    joint = args.joint or (joints[0] if len(joints)==1 else None)
    if not model and joint:
        model = 'b601' if joint.startswith('J') else 'openarm'
    if model and joint:
        require(model in lib.tree['models'] and joint in lib.tree['models'][model]['joints'], '机型与关节不一致')
    if model and not terms:
        terms = [model]
    if not terms:
        terms = ['sw.boot']
    # Introduce relevant skills before ranking. Do not expose past measurements to a builder.
    out['model'] = model
    if build:
        out['hits'] = select_nodes(lib,model,joint)
        out['scope'] = '建模仅使用二维图与参数。原生实测与故障答案只给后续独立验收。'
    else:
        # General runtime failures can affect both arm models. Keep find --case strict.
        if any(w in q for w in ('warn','警告','挂载','资料缺失','启动时','会话','进程','共享实例','80131509')):
            model, joint = 'sw', None
            terms = [w for w in terms if w not in ('openarm','b601','b601-rs')]
            if '80131509' in q:
                terms.append('80131509')
            if '警告' in q and '32' in q:
                terms.append('warn=32')
        ids = search(lib, terms, model, joint, args.status, args.limit, broad=True,
                     purpose=purpose,minimum='最小' in q or '最窄' in q)
        out['hits'] = [compact(lib,k) for k in ids]
        # Purpose enquiries route by the best matching function. Secondary matches may
        # describe unrelated obstructions involving the same supporting component.
        for k in (ids[:1] if purpose else ids):
            required.update(lib.tree['nodes'][lib.records[k]['node']]['skills'])
        out['scope'] = '只读复盘。先核对图纸和版本，历史记录不能替代当前复测。'
    out['required'] = sorted(required)
    # Unavailable skills block dependent work even though unrelated retrieval remains useful.
    require(required <= lib.skills.keys(), '所需技能不可用 ' + ', '.join(sorted(required-lib.skills.keys())))
    out['bodies'] = {s:lib.skills[s] for s in sorted(required)}


def decorated(lib,key):
    item = lib.records[key]
    return dict(item, purpose=lib.tree['nodes'][item['node']]['purpose'],
                source_label=lib.tree['types'][item['source']])


def compact(lib,key):
    r = decorated(lib,key)
    return {k:r[k] for k in ('id','node','title','status','source','source_label','purpose','trigger','cause','fix',
                              'recheck','retry','baseline','evidence') if k in r}


def execute(lib, args, out):
    key = args.text
    require(not (args.command in ('show','find') and args.mode=='build'),
            '建模模式只能用 context 获取用途和检查前提，不能查询答案。')
    if args.command in ('status','check'):
        require(key is None,'状态检查无需附加参数')
        require(set(NAMES) <= lib.skills.keys(), '项目技能未全部启用或加载，详见禁用与缺失列表')
        if args.command=='check':
            require(lib.seed_status=='可用' or not lib.missing, '资源不完整')
            out['stats'] = lib.tree['stats']
        return
    if key=='-':
        key = sys.stdin.read()
    require(key and key.strip(), '请提供检索词、记录编号或任务原句')
    require(len(key) <= 16384, '输入过长，请分段检索')
    if args.command=='context':
        task_context(lib,key,args,out)
        return
    if args.command=='show':
        key = key.strip()
        if key in lib.tree['nodes']:
            out['node'] = lib.tree['nodes'][key]
            out['node_id'] = key
        else:
            require(key in lib.records,'找不到该编号')
            r = lib.records[key]
            out['record'] = decorated(lib,key)
            if r['status']=='error':
                out['baseline'] = decorated(lib,r['baseline'])
        return
    ids = search(lib, normalize(key).split(), args.case, args.joint, args.status, args.limit)
    out['hits'] = [compact(lib,k) for k in ids]


def human(out):
    print(f"项目资料　{out['nodes']} 个节点 · {out['cases']} 条记录 · {len(out['skills'])} 份技能")
    print('本地恢复包　'+out['seed']+'　已补齐 '+str(len(out['recovered']))+' 项')
    for k,label in [('recovered','已补齐'),('from_memory','工作副本异常或不可写，使用已校验的内存副本'),
                    ('disabled','按配置禁用'),('missing','缺少可信来源')]:
        if out[k]:
            print(label+'　'+'、'.join(out[k]))
    if not out['ready']:
        print('停止　'+out['error'])
        return
    if out.get('scope'):
        print(out['scope'])
    if 'node' in out:
        n=out['node']
        print(out['node_id']+'　'+n['title']+'\n'+n['purpose']+'\n'+n['decision'])
        print('退回后　'+n['if_failed']+'\n复测　'+n['recheck'])
        print('前提　'+' / '.join(n['requires'])+'\n通过后　'+' / '.join(n['on_pass']))
        print('错误记录　'+str(len(n['errors']))+' 条　'+' / '.join(n['errors'][:8]))
    if 'hits' in out and not out['hits']:
        print('没有匹配的记录')
    items = out.get('hits',[]) + [out[t] for t in ('record','baseline') if t in out]
    for r in items:
        if 'id' not in r:
            print(r['node']+'　'+r['purpose']+'　前提 '+' / '.join(r['requires']))
            continue
        print('\n'+r['id']+'　'+('错误' if r['status']=='error' else '正确')+' · '+r['source_label']+'　'+r['title'])
        print('用途　'+r['purpose'])
        print(r['trigger'])
        if r['status']=='error':
            print('原因　'+r['cause']+'\n处理　'+r['fix']+'\n退回　'+' / '.join(r['retry'])+'　对照 '+r['baseline'])
        print('复测　'+r['recheck']+'\n依据　'+' · '.join(r['evidence']))
    for name,body in out.get('bodies',{}).items():
        print('\n'+body)
    if not any(k in out for k in ('node','record','hits')):
        print('已加载　'+'、'.join(out['skills']))
        print('可用 context - 读取任务，find 检索，show 查看编号。不会自动启动 CAD。')


def main():
    parser=argparse.ArgumentParser(description='机械臂项目资料启动与恢复，全部操作均在本地完成')
    parser.add_argument('command',nargs='?',default='status',choices=('status','check','context','find','show'))
    parser.add_argument('text',nargs='?',help='输入原句、检索词或编号，用 - 从标准输入读取')
    parser.add_argument('--case',choices=['b601','openarm','sw'])
    parser.add_argument('--joint',type=str.upper)
    parser.add_argument('--status',choices=['correct','error'])
    parser.add_argument('--mode',choices=['auto','build','review'],default='auto')
    parser.add_argument('--limit',type=int,default=6)
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args()
    lib=Library()
    out=None
    try:
        lib.load()
        out=lib.report()
        require(1<=args.limit<=100,'检索条数应为 1 到 100')
        if args.joint:
            require(any(args.joint in m['joints'] for m in lib.tree['models'].values()),'未知关节')
        execute(lib,args,out)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        out=out or lib.report()
        out.pop('hits',None)
        out.update(ready=False,error=str(exc))
    if args.json:
        print(json.dumps(out,ensure_ascii=False,allow_nan=False))
    else:
        human(out)
    return 0 if out['ready'] else 2


if __name__=='__main__':
    sys.exit(main())
