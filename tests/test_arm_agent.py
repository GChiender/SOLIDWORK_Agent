"""Start the distributed entry point in a new directory on every test."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
REQUIRED = {'sw-evidence', 'sw-interfaces', 'sw-motion', 'sw-native-rebuild'}

class Boot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.base = self.top/'arm_agent'
        self.base.mkdir()
        self.lib = self.base/'library'
        self.bundle = self.base/'seed.zip'
        shutil.copyfile(REPO/'agent.py', self.top/'agent.py')
        shutil.copyfile(REPO/'arm_agent/seed.zip', self.bundle)

    def run_it(self,*args, ok=True, user=''):
        p = subprocess.run([sys.executable,'-I','-X','utf8','-B',str(self.top/'agent.py'),*args,'--json'],
                           capture_output=True, input=user, text=True, timeout=15, cwd=self.top)
        self.assertEqual(p.returncode, 0 if ok else 2, (p.stderr,p.stdout[:260]))
        return json.loads(p.stdout)

    def test_offline_start_and_warm_start(self):
        first = self.run_it()
        self.assertEqual(set(first['skills']),REQUIRED)
        self.assertTrue(first['ready'])
        self.assertEqual(first['recovered'], sorted(first['hashes']))
        self.assertEqual(len(first['recovered']),7)
        for f,h in first['hashes'].items():
            self.assertEqual(hashlib.sha256((self.lib/f).read_bytes()).hexdigest(),h)
        self.assertEqual(self.run_it('status')['recovered'],[])

    def test_automatic_repair_on_find_show_and_context(self):
        self.run_it()
        for item,cmd in [('decision-index.json',['find','J1_out_01 触底']),
                         ('decision-tree.json',['show','openarm.D05']),
                         ('skills/sw-interfaces/SKILL.md',['context','-'])]:
            (self.lib/item).unlink()
            r=self.run_it(*cmd,user='检查 B601-RS 的 J1 输出法兰和螺丝孔')
            self.assertEqual(r['recovered'],[item])
            self.assertTrue((self.lib/item).is_file())
            if cmd[0]=='context':
                self.assertIn('sw-interfaces',r['bodies'])
                self.assertIn('旋入量',r['bodies']['sw-interfaces'])
                self.assertIn('sw-evidence',r['bodies'])
                self.assertTrue(r['hits'])
                self.assertFalse(r['cad_started'])
            elif cmd[0]=='find':
                self.assertIn('b601.J1.out.01.bottom',[x['id'] for x in r['hits']])
            else:
                self.assertTrue(r['node']['errors'])

    def test_modified_copy_is_preserved_and_untrusted(self):
        self.run_it()
        path=self.lib/'skills/sw-interfaces/SKILL.md'
        path.write_text('UNTRUSTED')
        r=self.run_it('context','螺丝孔')
        self.assertEqual(r['from_memory'],['skills/sw-interfaces/SKILL.md'])
        self.assertEqual(path.read_text(),'UNTRUSTED')
        self.assertNotIn('UNTRUSTED',str(r))
        self.assertIn('旋入量',r['bodies']['sw-interfaces'])

    def test_missing_or_bad_seed_cannot_hide_a_missing_file(self):
        self.run_it()
        self.bundle.unlink()
        self.assertTrue(self.run_it('check')['ready'])
        (self.lib/'cases.json').unlink()
        self.assertFalse(self.run_it(ok=False)['ready'])
        self.bundle.write_bytes(b'fake')
        self.assertFalse(self.run_it(ok=False)['ready'])
        self.assertFalse((self.lib/'cases.json').exists())

    def test_disabled_skill_does_not_get_restored(self):
        (self.base/'settings.json').write_text('{"disabled_skills":["sw-motion"]}')
        data=self.run_it('context','插拔通道',ok=False)
        self.assertFalse(data['ready'])
        self.assertNotIn('sw-motion',data['skills'])
        self.assertFalse((self.lib/'skills/sw-motion/SKILL.md').exists())
        self.assertTrue(self.run_it('context','螺丝孔')['ready'])

    def test_parallel_first_start_is_idempotent(self):
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results=list(pool.map(lambda _:self.run_it(),range(4)))
        self.assertEqual(sum(len(v['recovered'])for v in results),7)
        self.assertTrue(all(v['ready'] and not v['from_memory'] for v in results))
        self.assertFalse(list(self.lib.rglob('*.tmp')))
        self.assertEqual(self.run_it()['recovered'],[])

    def test_no_write_through_symlinks(self):
        external=self.top/'other'
        external.mkdir()
        try:
            self.lib.symlink_to(external,target_is_directory=True)
        except OSError:
            self.skipTest('directory symlinks unavailable')
        self.assertFalse(self.run_it(ok=False)['ready'])
        self.assertFalse(list(external.iterdir()))

    def test_focused_search_and_unknown_terms(self):
        self.assertEqual(self.run_it('find','unrecognised_999')['hits'],[])
        self.assertEqual(self.run_it('find','warn=32')['hits'][0]['id'],'sw.warn32')
        self.assertEqual(self.run_it('find','DM8009P 同心孔')['hits'][0]['id'],'openarm.axial')
        x=self.run_it('find','触底','--joint','R4','--case','openarm')
        self.assertTrue(x['hits'])
        self.assertTrue(all(t['id'].startswith('openarm.R4.') for t in x['hits']))
        self.assertFalse(self.run_it('show','invalid.ref',ok=False)['ready'])

    def test_build_does_not_leak_the_answer_key(self):
        r=self.run_it('context','用 SolidWorks 原生重建 B601-RS，检查 J1 螺钉法兰和电机接口')
        self.assertEqual(r['mode'],'build')
        self.assertEqual(set(r['bodies']),REQUIRED)
        self.assertTrue(r['hits'])
        self.assertFalse(any(x in json.dumps(r,ensure_ascii=False) for x in
                             ('10.3923048','J1_out_01','余底 2 mm','SLDASM.zip','B601_RS_STUDY','实测值为')))
        for hit in r['hits']:
            self.assertEqual(set(hit),{'node','purpose','requires','skills'})
        self.assertEqual(self.run_it('context','查 OpenArm 左臂插拔量规')['mode'],'review')
        self.assertEqual(self.run_it('context','请先画一下 OpenArm','--mode','build')['mode'],'build')

    def test_invalid_settings_and_index_do_not_silently_override(self):
        cfg=self.base/'settings.json'
        cfg.write_text('{"disabled_skill":["sw-motion"]}')
        self.assertFalse(self.run_it(ok=False)['ready'])
        cfg.write_text('{"disabled_skills":[]}')
        self.run_it()
        p=self.lib/'decision-index.json'
        p.write_text('{}')
        r=self.run_it('find','warn=32')
        self.assertIn('decision-index.json',r['from_memory'])
        self.assertEqual(r['hits'][0]['id'],'sw.warn32')
        self.assertEqual(p.read_text(),'{}')

    def test_router_prefers_specific_phrases_over_incidental_numbers(self):
        for q,expected,skills in [
            ('warn=32','sw.warn32',{'sw-evidence','sw-native-rebuild'}),
            ('OpenArm 2.0 肩部的立柱有什么用','openarm.D01.ok',{'sw-evidence'}),
            ('底板尺寸从哪里查','openarm.D01.ok',{'sw-evidence'}),
            ('如果没有挂载就自动挂载','sw.boot.missing',{'sw-evidence'}),
            ('B601-RS 定位孔误装螺丝','b601.J1.pins.01.reserved',{'sw-interfaces','sw-evidence'}),
            ('OpenArm 的 L4 电机接口最小间隙','openarm.port.L4_second',{'sw-motion','sw-interfaces','sw-evidence'})
        ]:
            with self.subTest(q=q):
                out=self.run_it('context',q)
                self.assertEqual(out['hits'][0]['id'],expected)
                self.assertEqual(set(out['bodies']),skills)
                self.assertTrue(out['hits'][0]['purpose'])
                self.assertTrue(out['hits'][0]['source_label'])
                if '立柱' in q:
                    self.assertIn('肩部基准',out['hits'][0]['purpose'])
        self.assertEqual(self.run_it('context','OpenArm 左右两臂的手部预装','--case','b601',ok=False)['ready'],False)

    def test_build_intent_is_conservative_and_diagnostics_remain_available(self):
        for q in ['先做 B601-RS','用Solidwork画B601-RS','帮我做一个OpenArm 2.0模型',
                  '请画一个机械臂','帮我设计 J1 输出法兰','按图做左臂','先做B601，完成后再做OpenArm 2.0',
                  'create the B601-RS from drawings','请制作 OpenArm 2.0 的 L1 零件','B601-RS','按照二维图画出 B601']:
            with self.subTest(q=q):
                result=self.run_it('context',q)
                self.assertEqual(result['mode'],'build')
                self.assertFalse(any('trigger' in h or 'fix' in h for h in result['hits']))
        for q,want in [('B601-RS 装配重开警告 32','sw.warn32'),('B601-RS warn=32','sw.warn32'),
                       ('OpenArm 2.0 的 Agent 没有挂载','sw.boot.missing'),
                       ('右臂第八轴转子偏移','openarm.trial.diameter_error'),
                       ('重建警告 32 的原因','sw.warn32')]:
            with self.subTest(q=q):
                result=self.run_it('context',q)
                self.assertEqual(result['mode'],'review')
                self.assertEqual(result['hits'][0]['id'],want)
        self.assertEqual(self.run_it('context','J1_out_01')['hits'][0]['id'],'b601.J1.out.01')

    def test_build_cannot_use_review_commands_and_dependencies_are_complete(self):
        for cmd,arg in [('show','b601.J1.out.01.bottom'),('find','螺钉')]:
            result=self.run_it(cmd,arg,'--mode','build',ok=False)
            self.assertFalse(any(k in result for k in ['record','hits','baseline','node']))
        result=self.run_it('context','OpenArm L4 电机接口最小间隙','--joint','L5','--mode','review',ok=False)
        self.assertFalse(result['ready'])
        for q in ['建模 B601 J1','建模 OpenArm 的 R8','先重建 B601，然后做 OpenArm']:
            result=self.run_it('context',q,'--mode','build')
            prior=set()
            for hit in result['hits']:
                self.assertLessEqual(set(hit['requires']),prior)
                prior.add(hit['node'])
            self.assertIn('sw.boot',prior)
            if 'OpenArm' in q:
                self.assertIn('b601.done',prior)
                self.assertIn('openarm.D01',prior)
        self.assertEqual(self.run_it('find','warn=32','--case','b601')['hits'],[])
