#!/usr/bin/env python3
"""SOLIDWORK_Agent project entry. Standard library only. No network, CAD or subprocesses."""
import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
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
