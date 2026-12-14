"""Teacher-process-owned student server and Quick Tunnel, never expose app.py."""
import atexit
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
PORT = 8502
URL = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com\b', re.I)

class PublicServer:
    def __init__(self):
        self.lock = threading.RLock()
        self.student = self.tunnel = None
        self.origin = None

    def _healthy(self):
        try:
            with urlopen(f'http://127.0.0.1:{PORT}/_stcore/health', timeout=1) as r:
                return r.status == 200 and r.read(32).strip() == b'ok'
        except OSError:
            return False

    def _public_healthy(self, origin):
        try:
            with urlopen(origin + "/_stcore/health", timeout=3) as response:
                return response.status == 200 and response.read(32).strip() == b"ok"
        except OSError:
            return False

    def current(self):
        with self.lock:
            if (self.origin and self.student and self.tunnel and
                    self.student.poll() is None and self.tunnel.poll() is None and self._healthy()):
                return self.origin
            return None

    def stop(self):
        with self.lock:
            self.origin = None
            for proc in (self.tunnel, self.student):
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill(); proc.wait(timeout=5)
            self.student = self.tunnel = None

    def start(self):
        with self.lock:
            existing = self.current()
            if existing:
                return existing
            self.stop()
            exe = shutil.which('cloudflared')
            if not exe:
                raise RuntimeError('cloudflared 미설치: winget install --id Cloudflare.cloudflared -e 후 VS Code를 다시 실행하세요.')
            # Never attach a public tunnel to an unknown pre-existing server.
            with socket.socket() as sock:
                try:
                    sock.bind(('127.0.0.1', PORT))
                except OSError as exc:
                    raise RuntimeError('8502 포트가 사용 중입니다. 이전 학생 서버를 종료한 뒤 다시 시도하세요.') from exc
            opts = dict(cwd=str(ROOT), stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            try:
                self.student = subprocess.Popen([sys.executable, '-m', 'streamlit', 'run', str(ROOT/'student_app.py'), '--server.address', '127.0.0.1', '--server.port', str(PORT), '--server.headless', 'true', '--server.enableStaticServing', 'false', '--server.enableCORS', 'true', '--server.enableXsrfProtection', 'true'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **opts)
                deadline = time.monotonic()+45
                while time.monotonic()<deadline:
                    if self.student.poll() is not None:
                        raise RuntimeError('학생 서버 실행 실패: Streamlit 설치 및 포트 상태를 확인하세요.')
                    if self._healthy():
                        break
                    time.sleep(.25)
                else:
                    raise RuntimeError('학생 서버 준비 시간 초과')
                # Recheck owned child after startup, before opening the tunnel.
                if self.student.poll() is not None:
                    raise RuntimeError('학생 서버가 종료되었습니다.')
                self.tunnel = subprocess.Popen([exe, 'tunnel', '--no-autoupdate', '--url', f'http://127.0.0.1:{PORT}'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **opts)
                # Drain output continuously; keep only recent lines in memory.
                from collections import deque
                lines = deque(maxlen=256)
                def drain(pipe):
                    with pipe:
                        for line in iter(pipe.readline, b''):
                            lines.append(line.decode('utf-8', errors='replace'))
                threading.Thread(target=drain, args=(self.tunnel.stdout,), daemon=True).start()
                deadline = time.monotonic()+120
                found = None
                while time.monotonic()<deadline:
                    if self.tunnel.poll() is not None or self.student.poll() is not None:
                        raise RuntimeError('터널 또는 학생 서버가 종료되었습니다. Cloudflare 설정과 네트워크를 확인하세요.')
                    content = ''.join(lines.copy())
                    match = URL.search(content)
                    if match:
                        found = match.group(0).lower()
                    if found and 'Registered tunnel connection' in content and self._public_healthy(found):
                        self.origin = found
                        return self.origin
                    time.sleep(.3)
                raise RuntimeError('외부 주소 발급 시간 초과. 인터넷 연결 또는 Cloudflare 설정을 확인하세요.')
            except BaseException:
                self.stop()
                raise

SERVER = PublicServer()
atexit.register(SERVER.stop)


def publish_case(root):
    """Use existing active assignment for a case or publish one after tunnel startup."""
    from service.classroom import publish, active_token_for_case
    from service.public_links import assignment_url
    with SERVER.lock:
        origin = SERVER.start()
        token = active_token_for_case(Path(root).name)
        if token is None:
            token = publish(root)
        return token, assignment_url(origin, token)
