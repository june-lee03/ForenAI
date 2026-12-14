"""Build data-only launch requests; never include paths, commands or secrets."""
import hashlib
import io
import zipfile
from pathlib import Path

MAX_RAW = 512 * 1024 * 1024
TOOLS = Path(__file__).resolve().parents[1] / 'student_tools' / 'bridge'
INSTALLER_FILES = ('Install_ForenAI.cmd', 'Install_ForenAI.ps1', 'Launch_ForenAI.ps1', 'Uninstall_ForenAI.cmd', 'Uninstall_ForenAI.ps1', 'README.txt')


def launch_info(package):
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        if sorted(z.namelist()) != ['evidence.raw', 'student/questions.json']:
            raise ValueError('Invalid student package')
        if not 0 < z.getinfo('evidence.raw').file_size <= MAX_RAW:
            raise ValueError('Invalid evidence size')
        digest = hashlib.sha256()
        with z.open('evidence.raw') as raw:
            for chunk in iter(lambda: raw.read(1024 * 1024), b''):
                digest.update(chunk)
    sha = digest.hexdigest()
    return f'ForenAI_{sha[:16]}.zip', f'forenai-autopsy://open/{sha}'


def installer_package():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for name in INSTALLER_FILES:
            if name.endswith(".cmd"):
                # Windows batch files in the downloaded installer use CRLF.
                z.writestr(name, (TOOLS / name).read_text(encoding="ascii").replace("\n", "\r\n").encode("ascii"))
            else:
                z.write(TOOLS / name, name)
    return buf.getvalue()
