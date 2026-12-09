"""CI-only integration rehearsal of exact task snapshots. No remote writes."""
import json
import hashlib
import zipfile
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def main():
    spec = json.loads((ROOT / 'tests/integration-preview.json').read_text())
    base = spec['base']
    acceptance = git(ROOT, 'rev-parse', 'HEAD')
    for pr in spec['tasks']:
        ref = 'refs/heads/' + pr['branch']
        git(ROOT, 'fetch', '--no-tags', 'origin', ref)
        if git(ROOT, 'rev-parse', 'FETCH_HEAD') != pr['sha']:
            raise RuntimeError(f"PR #{pr['number']} head changed; refresh reviewed pins")
    git(ROOT, 'fetch', '--no-tags', 'origin', 'refs/heads/version/v1.0.0')
    if git(ROOT, 'rev-parse', 'FETCH_HEAD') != base:
        raise RuntimeError('Version base changed; refresh integration snapshot')
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / 'candidate'
        git(ROOT, 'worktree', 'add', '--detach', str(work), base)
        try:
            git(work, 'config', 'user.name', 'Integration rehearsal')
            git(work, 'config', 'user.email', 'integration@example.invalid')
            for pr in [*spec['tasks'], {'number': 18, 'sha': acceptance}]:
                print(f"Rehearsing PR #{pr['number']} at {pr['sha']}", flush=True)
                subprocess.run(['git', '-C', str(work), '-c', 'commit.gpgsign=false',
                                'merge', '--no-ff', '--no-edit', pr['sha']], check=True)
            print('Synthetic candidate:', git(work, 'rev-parse', 'HEAD'), flush=True)
            subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'],
                           cwd=work, check=True)
            candidate=git(work,'rev-parse','HEAD')
            bundle=Path(tmp)/'candidate.zip'
            result=json.loads(subprocess.check_output([sys.executable,str(work/'build_bundle.py'),
                '--repo',str(work),'--version','v1.0.0-preview','--head-sha',candidate,
                '--output',str(bundle)],cwd=work,text=True))
            if hashlib.sha256(bundle.read_bytes()).hexdigest()!=result['sha256']:
                raise RuntimeError('Bundle checksum mismatch')
            distribution=Path(tmp)/'distribution'
            with zipfile.ZipFile(bundle) as archive:
                manifest=json.loads(archive.read('BUNDLE-MANIFEST.json'))
                if manifest['source_sha']!=candidate or set(archive.namelist())!=set(manifest['files'])|{'BUNDLE-MANIFEST.json'}:
                    raise RuntimeError('Bundle manifest mismatch')
                for name,digest in manifest['files'].items():
                    if hashlib.sha256(archive.read(name)).hexdigest()!=digest:
                        raise RuntimeError('Bundle file checksum mismatch: '+name)
                archive.extractall(distribution)
            # Exercise upgrade from the actual version baseline, not a fabricated old file.
            legacy=Path(tmp)/'legacy'
            git(ROOT,'worktree','add','--detach',str(legacy),base)
            try:
                project=Path(tmp)/'upgrade-project'
                project.mkdir()
                git(project,'init','-q')
                subprocess.run([sys.executable,str(legacy/'install.py'),'--repo',str(project)],check=True)
                sentinel=project/'unmanaged.txt'
                sentinel.write_text('preserve project data')
                installer=[sys.executable,str(distribution/'install.py'),'--repo',str(project)]
                subprocess.run([*installer,'--upgrade','--dry-run'],check=True)
                subprocess.run([*installer,'--upgrade'],check=True)
                upgraded=json.loads((project/'.engineering/install-manifest.json').read_text())['files']
                for name,digest in upgraded.items():
                    if hashlib.sha256((project/name).read_bytes()).hexdigest()!=digest:
                        raise RuntimeError('Upgrade manifest mismatch: '+name)
                subprocess.run([*installer,'--upgrade'],check=True)
                subprocess.run([*installer,'--uninstall'],check=True)
                if sentinel.read_text()!='preserve project data' or any((project/name).exists() for name in upgraded):
                    raise RuntimeError('Upgrade/uninstall did not preserve ownership boundary')
            finally:
                git(ROOT,'worktree','remove','--force',str(legacy))
            project=Path(tmp)/'installed-project'
            project.mkdir()
            git(project,'init','-q')
            subprocess.run([sys.executable,str(distribution/'install.py'),'--repo',str(project)],check=True)
            manifest=json.loads((project/'.engineering/install-manifest.json').read_text())['files']
            for name in ('eng.py','workspace.py','release_plan.py','upstream_verify.py','upstream-lock.json'):
                relative='.engineering/bin/'+name
                if relative not in manifest or not (project/relative).is_file():
                    raise RuntimeError(f'Incomplete integrated distribution: {relative}')
                if name.endswith('.py'):
                    subprocess.run([sys.executable,str(project/relative),'--help'],cwd=project,check=True)
            subprocess.run([sys.executable,str(distribution/'install.py'),'--repo',str(project),'--uninstall'],check=True)
            if any((project/path).exists() for path in manifest):
                raise RuntimeError('Managed files remained after uninstall')
        finally:
            # Disposable worktree only, not the checked-out task or version refs.
            git(ROOT, 'worktree', 'remove', '--force', str(work))


if __name__ == '__main__':
    main()
