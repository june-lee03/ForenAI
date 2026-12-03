# ForenAI VM(`forensic/`) & Autopsy MCP(`mcp_tools/`) 사용 가이드

이 문서는 ForenAI 프로젝트에서 **VirtualBox 기반 디지털 포렌식 증거 생성(`forensic/`)**과 **Autopsy 4.23+ MCP 원본 검증(`mcp_tools/`)**을 설치·설정·실행하는 전체 절차를 정리한 가이드입니다.

---

## 1. 사전 준비 환경

| 항목 | 권장 버전 | 비고 |
|---|---|---|
| OS (호스트) | Windows 10 / 11 (64-bit) | PowerShell 기준 |
| Python | 3.12 | `.venv` 가상환경 사용 |
| VirtualBox | 7.2 이상 | `VBoxManage.exe` 기본 내장 (`pyvbox` 불필요) |
| Autopsy | 4.23.0 / 4.23.1 이상 | 공식 내장 STDIO MCP 서버(`autopsy-mcp-stdio.exe`) 포함 |

### Python 환경 구성
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### `.env` 설정 (프로젝트 루트, Git 제외)
`.env.example`을 복사해 `.env`를 작성합니다.

```env
HAIGPT_API_KEY=
HAIGPT_BASE_URL=
HAIGPT_MODEL=
VM_NAME=base-001
VM_USERNAME=forensic
VM_PASSWORD=실습계정_비밀번호
VM_SNAPSHOT=clean-base
VBOXMANAGE_PATH="C:/Program Files/Oracle/VirtualBox/VBoxManage.exe"
OUTPUT_DIR=outputs
CONFIG_PATH=
```

- `VBOXMANAGE_PATH`: 비워 두어도 `VBOX_MSI_INSTALL_PATH` → 기본 설치 경로(`C:\Program Files\Oracle\VirtualBox\VBoxManage.exe`) → `PATH` 순으로 자동 탐색합니다.
- `CONFIG_PATH`: 비워 두면 기본 `./.config/`에 `vm_profiles.json`이 저장됩니다(`.gitignore` 등록됨).
- `VM_NAME` / `VM_USERNAME` / `VM_PASSWORD` / `VM_SNAPSHOT`: 프로파일(`.config/vm_profiles.json`)이 없을 때 사용되는 기본값(fallback)입니다.

---

## 2. 베이스 VM 준비 (2가지 방법 중 택 1)

ForenAI는 **원본 베이스 VM을 건드리지 않고**, 사건 실행마다 `clean-base` 스냅샷에서 Linked Clone을 찍어내 실행한 뒤 64MB 실습 전용 디스크만 `evidence.raw`로 추출하고 임시 VM을 자동 삭제합니다.

### 방법 A. 미리 만들어진 `.ova` 파일로 원클릭 설치 (가장 빠름 · 추천)
팀에서 공유한 `alpine-base.ova` 같은 베이스 `.ova` 파일이 있다면 Python 3줄로 바로 끝납니다.

```python
from forensic import VMController

ctrl = VMController()
info = ctrl.setup_base_from_ova(
    ova_path="outputs/alpine-base.ova",
    base_name="base-001",
    username="forensic",
    password="forensic1234",
    admin_username="root",
    admin_password="root",
)
print(info)
```

> 반대로 완성된 베이스 VM을 다른 팀원에게 배포하려면:
> ```python
> ctrl.export_base_to_ova(base_vm="base-001", ova_path="outputs/alpine-base.ova", overwrite=True)
> ```
> *(외부 입출력은 `.ova` 단일 포맷만 허용하며, `.ova` 파일은 용량이 크므로 Git에 올리지 말고 별도 공유합니다.)*

---

### 방법 B. 새 VM 직접 설치 후 베이스로 구성

#### B-1. Alpine Linux 게스트 (경량 · 추천)
1. **VirtualBox VM 생성 시 권장 하드웨어 설정**
   - OS 종류/버전: **Linux / Other Linux (64-bit)** (`Linux_64`)
   - 메모리: **512 MB 이상**
   - 그래픽 컨트롤러: **VMSVGA**, 비디오 메모리: **16 MB 이상**
   - 네트워크: **NAT**, 어댑터 종류: **Intel PRO/1000 MT Desktop (`82540EM`)**
   - PowerShell에서 NAT DNS 호스트 해석기 활성화(권장):
     ```powershell
     $vbox = Join-Path $env:VBOX_MSI_INSTALL_PATH "VBoxManage.exe"
     & $vbox modifyvm "test-alpine" --ostype Linux_64 --graphicscontroller vmsvga --vram 16 --memory 512 --nictype1 82540EM --natdnshostresolver1 on
     ```
2. **ISO 부팅 후 영구 디스크 설치 (`setup-alpine`)**
   - `root` 로그인 → `setup-alpine` 실행
   - 핵심 항목: `root` 비밀번호 설정(빈 비밀번호 불가), 디스크 `sda`, 사용 방식 **`sys`**(영구 설치), 포맷 `y`
   - 완료 후 `poweroff` → VirtualBox에서 설치 ISO 제거 후 재부팅
3. **게스트 내부 1회 세팅 (Python 설치 불필요)**
   - [guest_setup_alpine.sh](../forensic/scripts/setup/guest_setup_alpine.sh) 내용 실행 후 `poweroff`:
     ```sh
     VER=$(cut -d. -f1,2 /etc/alpine-release)
     printf 'https://dl-cdn.alpinelinux.org/alpine/v%s/main\nhttps://dl-cdn.alpinelinux.org/alpine/v%s/community\n' "$VER" "$VER" > /etc/apk/repositories
     rc-update add networking boot
     apk update && apk add virtualbox-guest-additions linux-pam e2fsprogs
     mkdir -p /etc/pam.d
     printf 'auth required pam_unix.so\naccount required pam_unix.so\npassword required pam_unix.so\nsession required pam_unix.so\n' > /etc/pam.d/other
     rc-update add virtualbox-guest-additions default
     rc-service virtualbox-guest-additions restart
     poweroff
     ```
4. **호스트에서 베이스 VM 자동 초기화 (64MB 디스크·`forensic` 계정·`clean-base` 스냅샷·프로파일 저장)**
   ```python
   from forensic import BaseSetupMode, VMController

   ctrl = VMController()
   ctrl.setup_base_from_existing(
       source_vm="test-alpine",
       base_name="base-001",
       mode=BaseSetupMode.COPY,  # 원본 보존: COPY / 원본 이름변경 승격(추가 용량 0): MOVE
       username="forensic",
       password="forensic1234",
       admin_username="root",
       admin_password="root",
   )
   ```

#### B-2. Windows 게스트
1. Windows VM 설치 후 VirtualBox 메뉴 **장치 → 게스트 확장 CD 이미지 삽입**으로 `VBoxWindowsAdditions.exe` 설치
2. 게스트 내 관리자 PowerShell에서 [guest_setup_windows.ps1](../forensic/scripts/setup/guest_setup_windows.ps1)로 `VBoxService` 및 `forensic` 계정 점검 후 정상 종료
3. 호스트에서 위 4번과 동일하게 `setup_base_from_existing(..., mode=BaseSetupMode.MOVE)` 실행 *(Windows는 용량이 크므로 `MOVE` 모드 권장)*

---

## 3. 포렌식 시나리오 실행 및 증거 생성

### Streamlit 서비스 실행
```powershell
.\.venv\Scripts\streamlit.exe run app.py
```

### Python 코드 직접 실행
```python
import json
from pathlib import Path
from forensic import VMController, execute_scenario

scenario = json.loads(Path("schemas/scenario_example.json").read_text(encoding="utf-8-sig"))

# 1) 명세서 기본 호출 (.env의 VM_NAME 또는 해당 프로파일 사용)
result = execute_scenario(scenario)

# 2) 특정 베이스 VM을 지정해 실행
ctrl = VMController()
result = ctrl.run_scenario(scenario, case_id="case-001-001", base_vm="base-001").to_dict()
print(json.dumps(result, ensure_ascii=False, indent=2))
```

실행이 성공하면:
- `outputs/<case_id>/evidence.raw` (64MB 실습 디스크 RAW 이미지)가 생성되고 실제 64자리 `sha256`이 반환됩니다.
- 임시 클론 VM은 성공·실패 여부와 무관하게 자동 삭제됩니다.
- 실행 중 VM 화면을 실시간으로 보고 싶다면 `.env`에 `VM_HEADLESS=false`를 설정하거나 `VMController(VMConfig(headless=False))`를 사용하세요.

---

## 4. Autopsy 4.23+ MCP 연동 및 원본 검증

Autopsy 4.23 이상은 공식 읽기 전용 STDIO MCP 서버(`autopsy-mcp-stdio.exe`)를 기본 내장하고 있습니다. 별도의 `mcp` 외부 패키지나 `.claude.json` 수정은 필요 없습니다.

### 4-1. MCP 서버 활성화 (자동 또는 수동 1회)
- **자동 활성화 (추천)**:
  ```python
  from mcp_tools import enable_autopsy_mcp
  enable_autopsy_mcp()  # %APPDATA%\autopsy\...\core.properties에 MCP_SERVER_ENABLED=true 기록
  ```
- **수동 활성화**: Autopsy 실행 → `Tools → Options → AI: MCP Server` 체크 → OK

### 4-2. Autopsy 사건 생성 → 열기 → MCP 원본 조회 → 선택 삭제
```python
from mcp_tools import (
    check_autopsy_status,
    create_autopsy_case,
    delete_autopsy_case,
    open_autopsy_case,
    query_evidence,
)

# 1) 상태 점검
print(check_autopsy_status())

# 2) 사건 자동 생성 (주의: 이미 Autopsy가 켜져 있으면 먼저 닫기)
created = create_autopsy_case("case-001-001", "outputs/case-001-001/evidence.raw")

# 3) Autopsy 데스크톱 앱으로 자동 열기 (로딩 약 15~20초)
open_autopsy_case(created["aut_path"], auto_enable_mcp=True)

# 4) 열린 사건에서 원본 근거 조회 (명세서 8쪽 계약 — KST/UTC ±1초 허용)
res = query_evidence("case-001-001", "secret.txt", "2026-11-29T21:15:42+09:00")
print(res)  # {"status": "verified", "records": [...], "error": None}

# 5) 분석 완료 후 유저가 원할 때만 삭제 (Autopsy에서 사건을 닫은 뒤 confirm=True 필요)
# delete_autopsy_case(created["aut_path"], confirm=True)
```

---

## 5. 자주 발생하는 문제 해결 (트러블슈팅)

| 증상 | 원인 | 해결 방법 |
|---|---|---|
| Alpine에서 `apk update` 시 `DNS: transient error` | 기본 NIC가 구형 `Am79C973`이거나 NAT DNS 프록시 미설정 | VM 종료 후 `VBoxManage modifyvm <vm> --nictype1 82540EM --natdnshostresolver1 on` |
| Alpine 재부팅 시 설치한 패키지가 다 사라짐 | `setup-alpine`에서 디스크(`sda`, `sys`) 설치 없이 라이브 ISO로만 부팅됨 | `setup-alpine`에서 `sda` / `sys` 선택 후 설치 ISO 제거 |
| `VBoxManage guestcontrol`에서 `not able to logon on guest` | Alpine에 `linux-pam`·`/etc/pam.d/other` 누락 또는 빈 비밀번호 | `guest_setup_alpine.sh` 실행 + 비어 있지 않은 비밀번호 설정 |
| VirtualBox GUI에서 Linux 전환 시 "잘못된 설정" 경고 | 그래픽 컨트롤러가 `VBoxVGA`이고 VRAM이 16MB 미만 | `VMSVGA` + VRAM `16 MB` 이상 + RAM `512 MB` 이상으로 변경 |
| `query_evidence`가 `unavailable` 반환 | Autopsy 미실행, 사건 미열림, 또는 `MCP_SERVER_ENABLED=false` | `check_autopsy_status()` 확인 → `enable_autopsy_mcp()` 후 Autopsy에서 사건 열기 |
| `query_evidence`가 `not_found` 반환 | Autopsy에 열려 있는 사건 이름(`caseName`)이 `case_id`와 다르거나 시각 오차가 ±1초 초과 | `error` 메시지에서 열린 사건명 확인 후 해당 `case_id` 사건 열기 |
