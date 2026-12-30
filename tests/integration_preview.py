"""Local integration rehearsal of exact task snapshots. No remote writes."""
import json
import re
import hashlib
import zipfile
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def select_integration_base(repo, spec, actual_version, acceptance):
    """Only accept the explicitly pinned integrated base or current version HEAD."""
    pinned = spec['integration_base']
    refs = [spec['base'], pinned, actual_version, acceptance,
            *(task['sha'] for task in spec['tasks'])]
    for sha in refs:
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{40}', sha):
            raise RuntimeError('Full pinned commit SHA required')
        if git(repo, 'rev-parse', '--verify', sha + '^{commit}') != sha:
            raise RuntimeError('Commit pin does not identify a commit')
    if actual_version not in (pinned, acceptance):
        raise RuntimeError('Version base changed; refresh integration snapshot')

    def ancestor(left, right):
        return subprocess.run(['git', '-C', str(repo), 'merge-base',
                               '--is-ancestor', left, right]).returncode == 0

    if not ancestor(spec['base'], pinned) or not ancestor(pinned, actual_version):
        raise RuntimeError('Version base changed; refresh integration snapshot')
    for task in spec['tasks']:
        if not ancestor(task['sha'], pinned):
            raise RuntimeError(f"PR #{task['number']} not integrated in pinned version")
    return actual_version


def main():
    spec = json.loads((ROOT / 'tests/integration-preview.json').read_text())
    base = spec['base']  # Original manifest-free installer, retained for migration tests.
    acceptance = git(ROOT, 'rev-parse', 'HEAD')
    git(ROOT, 'fetch', '--no-tags', 'origin', 'refs/heads/version/v1.0.0')
    current = git(ROOT, 'rev-parse', 'FETCH_HEAD')
    integration_base = select_integration_base(ROOT, spec, current, acceptance)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / 'candidate'
        git(ROOT, 'worktree', 'add', '--detach', str(work), integration_base)
        try:
            for pr in [{'number': 18, 'sha': acceptance}]:
                print(f"Rehearsing PR #{pr['number']} at {pr['sha']}", flush=True)
                subprocess.run(['git', '-C', str(work), '-c', 'commit.gpgsign=false',
                                '-c', 'user.name=Integration rehearsal',
                                '-c', 'user.email=integration@example.invalid',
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
                installed=json.loads(subprocess.check_output(
                    [sys.executable,str(legacy/'install.py'),'--repo',str(project)],text=True))
                names=installed['created']
                if not names or len(set(names))!=len(names):
                    raise RuntimeError('Legacy installer did not report distinct installed files')
                original={name:(project/name).read_bytes() for name in names}
                manifest_path=project/'.engineering/install-manifest.json'
                if manifest_path.exists():
                    raise RuntimeError('Expected manifest-free legacy baseline')
                sentinel=project/'unmanaged.txt'
                sentinel.write_text('preserve project data')
                installer=[sys.executable,str(distribution/'install.py'),'--repo',str(project)]

                def reject_without_adoption(args, expected):
                    result=subprocess.run([*installer,*args],capture_output=True,text=True)
                    if result.returncode!=1 or expected not in result.stderr:
                        raise RuntimeError('Expected safe refusal: '+result.stderr)
                    if manifest_path.exists():
                        raise RuntimeError('Refused operation created an ownership manifest')

                # Never silently claim or overwrite a legacy installation.
                reject_without_adoption(['--upgrade','--dry-run'],'Existing file differs')
                if any((project/name).read_bytes()!=data for name,data in original.items()):
                    raise RuntimeError('Refused upgrade changed legacy files')
                adopt=['--adopt-legacy',str(legacy)]
                for name in names:
                    adopt.extend(['--adopt-file',name])

                # A modified legacy file must block the entire attestation.
                changed=project/names[-1]
                changed.write_bytes(original[names[-1]]+b'\\nuser modification')
                reject_without_adoption(adopt,'Legacy file missing or differs')
                if changed.read_bytes()!=original[names[-1]]+b'\\nuser modification':
                    raise RuntimeError('Refused adoption modified a user file')
                changed.write_bytes(original[names[-1]])

                preview=json.loads(subprocess.check_output([*installer,*adopt,'--dry-run'],text=True))
                if set(preview['adopted'])!=set(names) or manifest_path.exists():
                    raise RuntimeError('Legacy adoption preview is incomplete or mutated state')
                subprocess.run([*installer,*adopt],check=True)
                owned=json.loads(manifest_path.read_text())['files']
                expected={name:hashlib.sha256(data).hexdigest() for name,data in original.items()}
                if owned!=expected or any((project/name).read_bytes()!=data for name,data in original.items()):
                    raise RuntimeError('Legacy adoption changed files or claimed unintended paths')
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
