"""Offline release-contract checks; no real engine or release is produced."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('package', Path(__file__).parents[1] / 'scripts/package-release.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class PackageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inputs = self.root / 'inputs'
        self.output = self.root / 'output'
        self.tag = 'skyrule-2026.12.30'
        self.name = 'Pikafish-PGO-SkyRule-20261230'
        self.source = self.root / 'source'
        self.source.mkdir()
        for file in ['AUTHORS', 'Copying.txt']:
            (self.source / file).write_text('fixture\n')
        for cmd in [['init', '-q'], ['add', '.'], ['-c', 'user.name=test', '-c', 'user.email=test@example.org',
                                            'commit', '-qm', 'test: source fixture']]:
            subprocess.run(['git', *cmd], cwd=self.source, check=True)
        overrides = patch.multiple(package, ROOT=self.source, NNUE=hashlib.sha256(b'test').hexdigest())
        overrides.start()
        self.addCleanup(overrides.stop)
        commit = package.git('rev-parse', 'HEAD')
        date = package.git('show', '-s', '--format=%cs', 'HEAD').replace('-', '')
        for platform, (binary, build) in package.PLATFORMS.items():
            folder = self.inputs / platform
            folder.mkdir(parents=True)
            (folder / binary).write_bytes(b'test binary')
            (folder / 'pikafish.nnue').write_bytes(b'test')
            (folder / 'build.txt').write_text(build)
            compiler = 'Apple clang version 21' if platform.startswith('macos') else 'g++.exe 11.2.0'
            (folder / 'compiler.txt').write_text(compiler)
            report = dict(passed=True, mode='full', starts=100, requested_starts=100, sky_chase=True,
                          engine_name=f'Pikafish dev-{date}-{commit[:8]}', nodes=2440046, nps=100,
                          sha256=package.digest(folder / binary), nnue_sha256=package.NNUE)
            (folder / 'verification.json').write_text(json.dumps(report))

    def test_package_and_hashes(self):
        package.assemble(self.inputs, self.output, self.tag)
        with tarfile.open(self.output / f'{self.name}.tar.gz') as archive:
            sums = archive.extractfile(f'{self.name}/SHA256SUMS').read().decode().splitlines()
            self.assertEqual(len(sums), 13)
            for line in sums:
                sha, path = line.split('  ')
                data = archive.extractfile(f'{self.name}/{path}').read()
                self.assertEqual(hashlib.sha256(data).hexdigest(), sha)
            self.assertTrue(archive.getmember(f'{self.name}/macos-arm64/pikafish').mode & 0o111)

    def test_rejects_stale_or_incomplete(self):
        for platform in package.PLATFORMS:
            report = self.inputs / platform / 'verification.json'
            saved = report.read_bytes()
            for change in [dict(mode='smoke'), dict(starts=99), dict(sky_chase=False), dict(nodes=2389347),
                           dict(engine_name='wrong commit'), dict(sha256='changed'), dict(nnue_sha256='changed')]:
                with self.subTest(platform=platform, change=change):
                    report.write_text(json.dumps({**json.loads(saved), **change}))
                    with self.assertRaises(ValueError):
                        package.assemble(self.inputs, self.output, self.tag)
            report.write_bytes(saved)
        self.assertFalse(self.output.exists())

    def test_invalid_tag(self):
        for tag in ['skyrule-2026.02.29', 'other-2026.12.30', 'skyrule-2026.12.30/../../']:
            with self.assertRaises(ValueError):
                package.version(tag)


if __name__ == '__main__':
    unittest.main()
