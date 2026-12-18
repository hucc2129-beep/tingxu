"""Start both local services; Ctrl+C stops only the processes started here."""
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parent.parent
os.chdir(root)

def port_open(port):
    with socket.socket() as client:
        client.settimeout(.3)
        return client.connect_ex(('127.0.0.1', port)) == 0

def main():
    node = shutil.which('node')
    vite = root / 'node_modules/vite/bin/vite.js'
    if not node or not vite.is_file():
        print('Node.js / frontend dependencies missing. Run npm ci in the project directory.')
        return 1
    if not (root / '.env').is_file():
        print('Missing .env: copy .env.example to .env first.')
        return 1
    try:
        import uvicorn  # noqa: F401
    except ImportError:
        print('Backend dependencies missing. Run this interpreter with -m pip install -r backend/requirements.txt')
        return 1
    if port_open(8000) or port_open(5173):
        print('Port 8000 or 5173 is already in use. If this is Tingxu, open http://127.0.0.1:5173/ .')
        print('Otherwise stop the process using that port and run again.')
        return 1
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
    jobs = []
    try:
        jobs.append(subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--app-dir', 'backend', '--host', '127.0.0.1', '--port', '8000', '--no-access-log'], creationflags=flags))
        jobs.append(subprocess.Popen([node, str(vite), '--host', '127.0.0.1', '--port', '5173', '--strictPort'], creationflags=flags))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(60):
            if any(job.poll() is not None for job in jobs):
                raise RuntimeError('A local service exited. Read its error above.')
            try:
                with opener.open('http://127.0.0.1:8000/api/health', timeout=1) as response:
                    healthy = response.status == 200
                if healthy and port_open(5173):
                    break
            except OSError:
                pass
            time.sleep(.5)
        else:
            raise RuntimeError('Local services did not become ready within 30 seconds.')
        print('\nTingxu is ready: http://127.0.0.1:5173/\nKeep this window open. Press Ctrl+C to stop both services.\n', flush=True)
        while all(job.poll() is None for job in jobs):
            time.sleep(.5)
    except KeyboardInterrupt:
        print('\nStopping local services...')
    finally:
        for job in reversed(jobs):
            if job.poll() is None:
                try:
                    job.send_signal(signal.CTRL_BREAK_EVENT) if os.name == 'nt' else job.terminate()
                    job.wait(timeout=8)
                except (OSError, subprocess.TimeoutExpired):
                    job.kill()
                    job.wait()
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
