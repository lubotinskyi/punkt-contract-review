"""Run the browser suite against a fresh local database, never the user's workspace."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='punkt-browser-') as tmp:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        url = f'http://127.0.0.1:{port}'
        env = dict(os.environ, CONTRACT_DATA_DIR=tmp, PORT=str(port), BIND_HOST='127.0.0.1',
                   PUNKT_URL=url, GIGACHAT_CREDENTIALS='')
        with subprocess.Popen([sys.executable, 'run.py'], cwd=root, env=env) as server:
            try:
                for _ in range(120):
                    if server.poll() is not None:
                        raise RuntimeError('Test server stopped')
                    try:
                        with urlopen(url+'/api/bootstrap', timeout=1):
                            break
                    except OSError:
                        time.sleep(.2)
                else:
                    raise RuntimeError('Test server failed to start')
                subprocess.run(['node','tests/browser.cjs'],cwd=root,env=env,check=True,timeout=150)
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
