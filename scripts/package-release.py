#!/usr/bin/env python3
"""Assemble two verified native artifacts from this exact Git checkout."""

import argparse
import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NNUE = '071aefc0730e124876a97609a4a75624d62fa5d3155858c9646a1a8272e9e458'
PLATFORMS = {
    'macos-arm64': ('pikafish', 'Native macOS apple-silicon Clang PGO=yes LTO=yes -DPIKAFISH_M4'),
    'windows-x86-64-avx2': ('pikafish.exe', 'Native Windows x86-64-avx2 GCC PGO=yes LTO=yes'),
}


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def version(tag):
    if not re.fullmatch(r'skyrule-\d{4}\.\d{2}\.\d{2}', tag):
        raise ValueError('Expected skyrule-YYYY.MM.DD')
    return datetime.date.fromisoformat(tag[8:].replace('.', '-')).isoformat()


def verify_native(folder, platform, engine_name):
    binary, target = PLATFORMS[platform]
    report = json.loads((folder / 'verification.json').read_text(encoding='utf-8'))
    build = (folder / 'build.txt').read_text(encoding='utf-8').strip()
    compiler = (folder / 'compiler.txt').read_text(encoding='utf-8').splitlines()[0]
    if build != target or not compiler.strip():
        raise ValueError(f'{platform}: unexpected build: {build} / {compiler}')
    if platform.startswith('windows') and not compiler.endswith(' 11.2.0'):
        raise ValueError(f'{platform}: unapproved compiler: {compiler}')
    if platform.startswith('macos') and not compiler.startswith('Apple clang version '):
        raise ValueError(f'{platform}: expected Apple clang: {compiler}')
    if not (report['passed'] is True and report['mode'] == 'full'
            and report['starts'] == report['requested_starts'] >= 100
            and report['engine_name'] == engine_name and report['sky_chase'] is True
            and report['nodes'] == 2538463 and report['nps'] > 0
            and report['sha256'] == digest(folder / binary)
            and report['nnue_sha256'] == NNUE == digest(folder / 'pikafish.nnue')):
        raise ValueError(f'{platform}: verification failed or stale report')
    info = {'compiler': compiler, 'build': build}
    if platform == 'macos-arm64':
        info['minimumSystemVersion'] = '26.0'
    return info


def archive_mode(entry):
    # Windows staging files do not have POSIX execute bits.
    if entry.isfile():
        entry.mode = 0o755 if Path(entry.name).name in ('pikafish', 'pikafish.exe') else 0o644
    return entry


def assemble(inputs, output, tag):
    date = version(tag)
    name = 'Pikafish-PGO-SkyRule-' + date.replace('-', '')
    if git('status', '--porcelain', '--untracked-files=no'):
        raise ValueError('Refusing to package a modified Git checkout')
    commit = git('rev-parse', 'HEAD')
    stamp = git('show', '-s', '--format=%cs', 'HEAD').replace('-', '')
    engine_name = f'Pikafish dev-{stamp}-{commit[:8]}'
    platforms = {p: verify_native(inputs / p, p, engine_name) for p in PLATFORMS}
    info = {'schema': 1, 'package': name, 'version': date, 'commit': commit,
            'engineVersion': engine_name, 'platforms': platforms}
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        folder = Path(tmp) / name
        folder.mkdir()
        source = f'{name}-source.tar.gz'
        git('archive', '--format=tar.gz', f'--prefix={name}-source/',
            f'--output={folder.resolve() / source}', commit)
        lines = [f'# {name}', '', f'{engine_name} / Git {commit}', '',
                 f'Corresponding source (GPLv3): `{source}`. See Copying.txt and AUTHORS.',
                 'Upstream: https://github.com/official-pikafish/Pikafish. Local changes include native builds',
                 'and repetition handling adapted from https://github.com/apolloae/Pikafish-SkyRule-Lab.',
                 'See README.md for rule assumptions. Check NNUE redistribution terms separately.',
                 f'NNUE: `pikafish.nnue` SHA-256 `{NNUE}`.',
                 'https://github.com/official-pikafish/Networks/releases/download/master-net/pikafish.nnue', '',
                 'Extract the source, open a native shell at its root, and set:', '', '```sh',
                 f'export GIT_SHA={commit[:8]} GIT_DATE={stamp}',
                 'export NNUE_FILE=/absolute/path/to/the/bundled/pikafish.nnue', '```', '',
                 'Run the matching command below. See SKYRULE-RELEASE.md for prerequisites.', '']
        for platform, (binary, build) in PLATFORMS.items():
            dest = folder / platform
            dest.mkdir()
            for item in ('AUTHORS', 'Copying.txt'):
                shutil.copyfile(ROOT / item, dest / item)
            for item in (binary, 'pikafish.nnue', 'verification.json'):
                shutil.copyfile(inputs / platform / item, dest / item)
            (dest / binary).chmod(0o755)
            script = 'build-m4.sh' if platform == 'macos-arm64' else 'build-windows.sh'
            lines.extend([f'## {platform}', '', build, '', platforms[platform]['compiler'], '',
                          f'`bash scripts/{script}`', '',
                          'Native PGO and full regression checks; see verification.json.', ''])
        (folder / 'SOURCE.md').write_text('\n'.join(lines), encoding='utf-8', newline='\n')
        (folder / 'build-info.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8', newline='\n')
        sums = folder / 'SHA256SUMS'
        sums.write_text(''.join(f'{digest(p)}  {p.relative_to(folder).as_posix()}\n'
                                for p in sorted(folder.rglob('*')) if p.is_file()),
                        encoding='ascii', newline='\n')
        archive = Path(tmp) / f'{name}.tar.gz'
        with tarfile.open(archive, 'w:gz', compresslevel=1) as tar:
            tar.add(folder, arcname=name, filter=archive_mode)
        archive.replace(output / archive.name)
        pin = digest(sums)
        print(f'{name}: SHA256SUMS SHA-256 `{pin}`')
        print(f'{archive.name}: SHA-256 `{digest(output / archive.name)}`')
        return pin


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('tag')
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args()
    pin = assemble(args.inputs, args.output, args.tag)
    if args.github_output:
        with args.github_output.open('a', encoding='utf-8') as out:
            print(f'pin={pin}', file=out)
