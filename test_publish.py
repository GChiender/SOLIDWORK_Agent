"""Exercise the real publisher against a local Git remote and fake Windows status."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
URL = "https://github.com/GChiender/SOLIDWORK_Agent.git"
FIELDS = "sshd_installed sshd_running ssh_listening codex_cli codex_logged_in solidworks_registered autocad_registered linux_reachable".split()


class Publish(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.remote = self.root / 'remote.git'
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        # No network connections even if the uploader regresses.
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_COUNT="1",
                        GIT_CONFIG_KEY_0=f"url.{self.remote.as_uri()}.insteadOf",
                        GIT_CONFIG_VALUE_0=URL)
        self.git('init', '-q', '--bare', '-b', 'main', self.remote)
        self.values = dict.fromkeys(FIELDS, "unknown")
        self.values["sshd_running"] = "no"
        (self.root / "private.txt").write_text("do-not-export", encoding="utf8")

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, env=self.env, text=True).strip()

    def publish(self, *options, ok=True, real=False):
        script = ROOT / 'publish.ps1'
        self.assertTrue(script.is_file(), 'Missing the publish.ps1 command')
        shutil.copyfile(script, self.root / script.name)
        collector = self.root / 'check-windows.ps1'
        if real:
            shutil.copyfile(ROOT / collector.name, collector)
        else:
            collector.write_text("param([string]$Peer)\n'" + json.dumps(self.values) + "'\n")
        r = subprocess.run([os.getenv('PWSH','pwsh'), '-NoProfile', '-NonInteractive',
                            '-File', script.name, *options], env=self.env, cwd=self.root,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode == 0, ok, r.stderr + r.stdout)
        return r.stdout

    def remote_git(self, *args):
        return self.git('--git-dir', self.remote, *args)

    def test_only_status_updates_and_duplicate_has_no_new_commit(self):
        self.publish()
        self.assertEqual(self.remote_git("ls-tree","-r","--name-only","main"), "results/windows.json")
        self.assertEqual(json.loads(self.remote_git("show","main:results/windows.json")), self.values)
        first = self.remote_git("rev-parse","main")
        self.assertIn(first, self.publish())
        self.assertEqual(first, self.remote_git("rev-parse","main"))
        self.values["sshd_running"] = "yes"
        self.assertIn("published", self.publish())
        self.assertEqual(self.remote_git("rev-list","--count","main"), "2")

    def test_sha256_remote_with_existing_main(self):
        self.remote = self.root / 'remote256.git'
        self.env['GIT_CONFIG_KEY_0'] = f"url.{self.remote.as_uri()}.insteadOf"
        self.git('init', '-q', '--bare', '--object-format=sha256', '-b', 'main', self.remote)
        # Seed an independently initialized SHA-256 repo before invoking the agent.
        self.git('init', '-q', '--object-format=sha256', '-b', 'main')
        self.git('-c','user.name=Test','-c','user.email=test@example.invalid',
                 'commit','--allow-empty','-qm','seed')
        self.git('push','-q',URL,'main')
        self.publish()
        main = self.remote_git('rev-parse','main')
        self.assertEqual(len(main),64)
        self.assertIn(main,self.publish())
        self.assertEqual(json.loads(self.remote_git('show','main:results/windows.json')), self.values)

    def test_publish_does_not_use_private_git_author_or_clock_offset(self):
        settings = {'author.name':'Private', 'committer.name':'Private2',
                    'author.email':'personal@example.org', 'committer.email':'private@example.org'}
        for n, (k, v) in enumerate(settings.items(), 1):
            self.env[f'GIT_CONFIG_KEY_{n}'] = k
            self.env[f'GIT_CONFIG_VALUE_{n}'] = v
        self.env['GIT_CONFIG_COUNT'] = '5'
        self.env['TZ'] = 'Asia/Shanghai'
        self.publish()
        line = self.remote_git("log", "-1", "--format=%an|%ae|%cn|%ce|%ai|%ci", "main")
        parts = line.split('|')
        self.assertEqual(parts[:4],["CAD Result Agent", "cad-result-agent@example.invalid"] * 2)
        self.assertEqual([t[-5:] for t in parts[4:]], ['+0000'] * 2)

    def test_preserves_files_and_pending_work(self):
        self.git('init', '-q', '-b', 'main')
        self.git('add', 'private.txt')
        self.git('-c', 'user.name=Demo', '-c','user.email=demo@example.invalid',
                 'commit', '-qm','seed')
        self.git('push', '-q', URL, 'main')
        (self.root / 'private.txt').write_text('NEVER SHARE')
        self.git('add','private.txt')
        self.publish()
        self.assertEqual(self.remote_git('show','main:private.txt'), 'do-not-export')
        self.assertEqual(self.git('show',':private.txt'), 'NEVER SHARE')

    def test_invalid_data_fails_before_upload(self):
        for key, value in [('machine','private'),('codex_cli','private'),('sshd_running',['yes'])]:
            with self.subTest(key=key):
                original = self.values.copy()
                self.values[key] = value
                self.publish(ok=False)
                self.values = original
        del self.values['codex_cli']
        self.publish(ok=False)
        self.assertEqual(self.remote_git('branch'),'')

    def test_server_rejects_push_without_false_success(self):
        self.publish()
        first = self.remote_git('rev-parse', 'main')
        self.remote_git('config','receive.denyCurrentBranch','refuse')
        self.remote_git('config','core.bare','false')
        self.values['codex_cli'] = 'yes'
        self.assertNotIn('published', self.publish(ok=False))
        self.assertEqual(first, self.remote_git('rev-parse', 'main'))

    def test_preview_is_offline(self):
        self.assertEqual(json.loads(self.publish('-CheckOnly')), self.values)
        self.assertEqual(self.remote_git('branch'),'')

    @unittest.skipUnless(os.name == 'nt', 'Windows only')
    def test_real_windows_preview(self):
        report = json.loads(self.publish('-CheckOnly', real=True))
        self.assertEqual(set(report), set(FIELDS))
        self.assertTrue(set(report.values()) <= {'yes', 'no', 'unknown'})
        self.assertEqual(self.remote_git('branch'), '')

    @unittest.skipIf(os.name == 'nt', 'Linux guard')
    def test_non_windows_cannot_supply_a_real_windows_report(self):
        self.publish(real=True,ok=False)
        self.assertEqual(self.remote_git('branch'),'')


if __name__ == '__main__':
    unittest.main()
