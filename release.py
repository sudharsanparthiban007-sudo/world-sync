"""Package only explicit source inputs. Never walk user data or build caches."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib

paths = [Path(x) for x in """README.md API.md RECOVERY.md TESTS.md
.env.example .gitignore .vercelignore .dockerignore requirements.txt setup_agent.py
build.ps1 release.py inventory.py vercel.json""".split()]
for folder in ('agent','api','web','cloud','tests'):
    paths.extend(x for x in Path(folder).iterdir() if x.is_file() and
                 (x.suffix in {'.py','.css','.js','.cjs','.html','.svg','.json','.txt','.sql','.lock'}
                  or x.name=='Dockerfile'))
out=Path('dist')
installer=out/'WorldSyncSetup.exe'
archive=out/'WorldSync-V2-source.zip'
with ZipFile(archive,'w',ZIP_DEFLATED) as z:
    for p in sorted(paths):
        if p.is_symlink() or not p.resolve().is_relative_to(Path.cwd()):raise ValueError(p)
        z.write(p,p.as_posix())
with ZipFile(archive) as z:
    assert z.testzip() is None
    assert all(z.read(p.as_posix())==p.read_bytes() for p in paths)
    print('Verified',len(paths),'source files')
    print(z.namelist())
with (out/'SHA256SUMS.txt').open('w') as sums:
    for p in [installer,archive]:
        with p.open('rb') as f:
            sums.write(hashlib.file_digest(f,'sha256').hexdigest()+'  '+p.name+'\n')
