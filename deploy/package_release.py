"""Create an explicit-allowlist archive, excluding credentials and local state."""
import argparse
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

parser = argparse.ArgumentParser()
parser.add_argument('--with-dist', action='store_true', help='Include the built frontend for low-memory ECS deployment')
args = parser.parse_args()
root = Path(__file__).resolve().parent.parent
files = ['README.md', 'PROJECT_BRIEF.md', 'PRODUCT_REQUIREMENTS.md', '.env.example', '.gitignore', '.dockerignore',
         'package.json', 'package-lock.json', 'tsconfig.json', 'vite.config.ts', 'index.html', 'Dockerfile',
         'compose.yaml', 'compose.prebuilt.yaml', 'compose.ip.yaml', 'start-local.cmd', 'backend/Dockerfile', 'backend/.dockerignore',
         'backend/requirements.txt', 'backend/requirements-dev.txt']
directories = ['src', 'public', 'backend/app', 'backend/tests', 'docs', 'tests']
if args.with_dist:
    if not (root / 'dist/index.html').is_file():
        parser.error('dist/index.html not found; run npm run build first')
    directories.append('dist')
for directory in directories:
    files.extend(str(path.relative_to(root)).replace('\\', '/') for path in (root / directory).rglob('*')
                 if path.is_file() and '__pycache__' not in path.parts and path.suffix not in ('.pyc', '.db'))
files.extend('deploy/' + name for name in (
    'nginx.conf.template', 'nginx.http.conf.template', 'ram-policy.json', 'oss-cors.xml', 'oss-cors-ip.xml', 'backup.py', 'package_release.py', 'run_local.py', 'setup-ubuntu.sh',
    'Dockerfile.prebuilt', 'Dockerfile.prebuilt.dockerignore', 'prepare_speaker_model.py', 'prepare_denoise_model.py'))
target = root / 'release/tingxu-release.zip'
target.parent.mkdir(exist_ok=True)
with ZipFile(target, 'w', ZIP_DEFLATED) as archive:
    for relative in sorted(set(files)):
        archive.write(root / relative, relative)
print(f'Created {target.name}: {target.stat().st_size:,} bytes, {len(set(files))} files')
