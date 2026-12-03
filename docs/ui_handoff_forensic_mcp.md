# ForenAI B파트(`forensic/`, `mcp_tools/`) → C파트(`app.py`) UI 연동 가이드

> 기준 브랜치: `feature/autopsy`  
> 명세서 5~8쪽 공통 계약(`execute_scenario`, `collect_evidence`, `query_evidence`)은 100% 유지하면서, UI 편의성과 자동화를 위한 API를 추가했습니다.

---

## 1. 현재 `app.py`에 이미 연결된 기본 계약 (수정 없이 동작)

| 모듈 | 함수 | 현재 `app.py` 사용 위치 |
|---|---|---|
| `forensic.vm_controller` | `execute_scenario(scenario)` | 사건 생성 파이프라인 (`run_pipeline`, 내부에서 `collect_evidence` 호출) |
| `mcp_tools.autopsy_connector` | `query_evidence(case_id, path, timestamp=None)` | 채점 화면 원본 근거 조회 (`verify_with_mcp`) |

---

## 2. 아직 UI에서 미연결된 `forensic/` 기능 목록

```python
from forensic import (
    ActionType,
    BaseSetupMode,
    EvidenceType,
    ForensicError,
    OSFamily,
    Status,
    VMConfig,
    VMController,
    VMProfile,
    VMProfileStore,
)
```

### 2-1. 제공 API
| 함수 / 메서드 | 설명 | 주요 반환값 |
|---|---|---|
| `ctrl.list_available_vms()` | 호스트 VirtualBox VM 목록 조회 (드롭다운용) | `[{"name", "uuid", "os_type", "state"}, ...]` |
| `ctrl.list_base_profiles()` | `.config/vm_profiles.json`에 등록된 베이스 VM 목록 (**비밀번호 자동 제외**) | `[{"vm_name", "username", "snapshot", "os_family", "source_vm", "mode", "lab_disk"}, ...]` |
| `ctrl.setup_base_from_existing(source_vm, base_name=None, mode=BaseSetupMode.COPY, os_family=None, username=None, password=None, admin_username=None, admin_password=None)` | 기존 VM을 선택해 **원본 보존(`copy`) 또는 승격(`move`)** 후 64MB 실습 디스크·내부 패키지·`clean-base` 스냅샷·프로파일 자동 구성 | `{"status": "ready", "vm_name", "uuid", "os_family", "snapshot", "lab_disk", "profile_file"}` |
| `ctrl.prepare_existing_vm(vm_name=None, ...)` | 기존 VM 이름 그대로 `clean-base` 구성 (`mode="move"` 단축) | 위와 동일 |
| `ctrl.setup_base_from_ova(ova_path, base_name=None, ...)` | `.ova` 단일 파일 원클릭 Import → 베이스 VM 자동 구성 (`.ova` 외 확장자 거부) | 위와 동일 |
| `ctrl.export_base_to_ova(base_vm=None, ova_path="alpine-base.ova", overwrite=False)` | 완성된 베이스 VM을 배포용 `.ova` 파일로 내보내기 (`.ova` 외 확장자 거부) | `{"status": "exported", "vm_name", "ova_path", "size_bytes"}` |
| `ctrl.run_scenario(scenario, case_id=None, base_vm=None, os_family=None).to_dict()` | 선택한 베이스 VM(`base-001` 등)으로 사건 실행. `VMConfig(headless=False)` 지정 시 실행 중 VM 창 표시 가능 | 명세서 5쪽 `execution_result` dict |
| `ctrl.profiles.remove(vm_name)` | 저장된 베이스 VM 프로파일 목록에서 항목 제거 | `bool` |

> **게스트 초기 1회 세팅 안내용 스크립트 위치** (UI "VM 준비 가이드" 탭/접이식 안내 추천):
> - Alpine Linux: `forensic/scripts/setup/guest_setup_alpine.sh`
> - Windows: `forensic/scripts/setup/guest_setup_windows.ps1`
> - 상세 설치/운영 가이드: `docs/forensic_autopsy_user_guide.md`

### 2-2. Streamlit 연결 예시 (베이스 VM 선택 · 생성 · OVA 입출력)
```python
import streamlit as st
from forensic import BaseSetupMode, OSFamily, VMConfig, VMController

ctrl = VMController()

# 1) 사건 생성 화면: 등록된 베이스 VM 선택 & 화면 표시 옵션
profiles = ctrl.list_base_profiles()
base_names = [p["vm_name"] for p in profiles]
selected_base = st.selectbox("사용할 베이스 VM", base_names) if base_names else None
show_vm_window = st.checkbox("실행 중 VM 화면 표시", value=False)

# 사건 실행 시:
# run_ctrl = VMController(VMConfig(headless=not show_vm_window))
# result = run_ctrl.run_scenario(scenario, base_vm=selected_base).to_dict()

# 2) VM 관리 화면: 기존 VirtualBox VM에서 베이스 생성 (copy / move)
host_vms = [v["name"] for v in ctrl.list_available_vms()]
src_vm = st.selectbox("원본 VirtualBox VM", host_vms)
new_base_name = st.text_input("새 베이스 VM 이름", value="base-001")
mode = st.radio(
    "베이스 생성 방식",
    [BaseSetupMode.COPY, BaseSetupMode.MOVE],
    format_func=lambda m: "원본 보존 (복사)" if m == BaseSetupMode.COPY else "원본 이동 (추가 용량 0)",
)
# ctrl.setup_base_from_existing(
#     source_vm=src_vm,
#     base_name=new_base_name,
#     mode=mode,
#     username="forensic",
#     password=guest_pw,
#     admin_password=root_pw,
# )

# 3) OVA 원클릭 Import / Export
# ctrl.setup_base_from_ova(ova_path, base_name=new_base_name, username="forensic", password=guest_pw, admin_password=root_pw)
# ctrl.export_base_to_ova(base_vm=selected_base, ova_path="outputs/alpine-base.ova", overwrite=True)
```

---

## 3. 아직 UI에서 미연결된 `mcp_tools/` 기능 목록

```python
from mcp_tools import (
    check_autopsy_status,
    create_autopsy_case,
    delete_autopsy_case,
    enable_autopsy_mcp,
    is_autopsy_mcp_enabled,
    open_autopsy_case,
    query_evidence,
)
```

### 3-1. 제공 API
| 함수 | 설명 | 주요 반환값 |
|---|---|---|
| `check_autopsy_status()` | Autopsy 설치·MCP 설정·서버 실행·열린 사건명 종합 진단 | `{"installed", "autopsy_exe", "mcp_exe", "mcp_config_enabled", "server_running", "case_open", "open_case_name", "error"}` |
| `is_autopsy_mcp_enabled()` | `core.properties`의 `MCP_SERVER_ENABLED=true` 여부 확인 | `bool` |
| `enable_autopsy_mcp()` | `MCP_SERVER_ENABLED=true` 자동 기록 (기존 설정 보존) | `Path` |
| `create_autopsy_case(case_id, evidence_path, case_base_dir=None, run_ingest=False)` | `autopsy64.exe` CLI로 사건 자동 생성 + `evidence.raw` 추가 | `{"status": "created", "case_id", "case_base_dir", "aut_path"}` |
| `open_autopsy_case(case_path_or_aut, auto_enable_mcp=False)` | Autopsy 데스크톱 앱으로 `.aut` 사건 바로 열기 (비차단) | `{"status": "launched", "pid", "aut_path", "mcp_config_enabled"}` |
| `delete_autopsy_case(case_path_or_aut, *, confirm=False)` | **유저가 명시적으로 삭제를 확인(`confirm=True`)한 경우에만** 닫혀 있는 Autopsy 사건 폴더 안전 삭제 | `{"status": "deleted", "case_name", "deleted_path"}` |

> **삭제 안전장치**: `confirm=False`이거나, `.aut`가 없는 일반 폴더이거나, 현재 Autopsy에 열려 있는 사건이면 예외를 발생시켜 삭제를 차단합니다.

### 3-2. Streamlit 연결 예시 (MCP 자동 활성화 · 사건 열기 · 선택 삭제)
```python
from pathlib import Path
import streamlit as st
from mcp_tools import (
    check_autopsy_status,
    create_autopsy_case,
    delete_autopsy_case,
    enable_autopsy_mcp,
    open_autopsy_case,
)

autopsy_st = check_autopsy_status()

# 1) MCP 설정이 false면 유저에게 자동으로 true로 바꿀지 질문
if autopsy_st["installed"] and not autopsy_st["mcp_config_enabled"]:
    st.warning("Autopsy MCP 서버가 비활성화되어 있습니다.")
    if st.button("Autopsy MCP 자동으로 켜기"):
        enable_autopsy_mcp()
        st.success("MCP_SERVER_ENABLED=true 설정 완료. Autopsy가 켜져 있었다면 재시작해 주세요.")

# 2) 사건별 Autopsy 생성 및 열기 버튼
case_root = Path(OUTPUT_DIR) / case_id
aut_dir = case_root / "autopsy_cases"
aut_candidates = sorted(aut_dir.rglob("*.aut")) if aut_dir.exists() else []

if autopsy_st["installed"] and st.button("Autopsy에서 이 사건 열기"):
    if aut_candidates:
        open_autopsy_case(aut_candidates[-1], auto_enable_mcp=True)
        st.info("Autopsy를 실행했습니다. 로딩 완료(약 15~20초) 후 채점 시 MCP 검증이 동작합니다.")
    elif autopsy_st["server_running"]:
        st.warning("새 Autopsy 사건을 자동 생성하려면 먼저 현재 실행 중인 Autopsy를 닫아주세요.")
    else:
        created = create_autopsy_case(case_id, case_root / "evidence.raw")
        if created["aut_path"]:
            open_autopsy_case(created["aut_path"], auto_enable_mcp=True)
            st.success("Autopsy 사건 생성 및 실행을 시작했습니다.")

# 3) 유저 선택 시 Autopsy 사건 삭제 (열려 있으면 자동 차단)
if aut_candidates:
    confirm_del = st.checkbox("이 사건의 Autopsy 분석 폴더를 삭제합니다", key=f"del_{case_id}")
    if st.button("Autopsy 사건 삭제", disabled=not confirm_del):
        try:
            delete_autopsy_case(aut_candidates[-1], confirm=True)
            st.success("Autopsy 사건 폴더를 삭제했습니다.")
        except Exception as exc:
            st.error(f"삭제 실패: {exc}")
```

---

## 4. `app.py` 연동 시 주의점 3가지

1. **`.env`의 `VM_NAME` vs 베이스 VM 선택**
   - 현재 `app.py`는 1인자 `execute_scenario(scenario)`만 호출하므로, UI에서 `base_vm` 선택을 붙이기 전까지는 `.env`의 `VM_NAME`이 실제 생성된 베이스 이름(예: `base-001`)과 일치해야 합니다.
   - `.env`의 `VM_*` 항목은 `.config/vm_profiles.json`에 일치하는 프로파일이 없을 때의 기본값(fallback)으로 동작합니다.
2. **`verify_with_mcp` 다중 문제(`medium`/`hard`) 조회 개선 권장**
   - 현재 `app.py`의 `verify_with_mcp()`는 전체 문제 중 첫 번째 `filename`/`filepath`와 첫 번째 `timestamp`를 뽑아 `query_evidence()`를 1회 호출합니다.
   - `medium`/`hard`에서 서로 다른 `action_id`의 경로와 시각이 조합되면 불일치(`not_found`)가 발생할 수 있으므로, `answer["answers"]`의 `action_id`(또는 문제별) 기준으로 `query_evidence()`를 호출하는 것을 권장합니다.
3. **Autopsy CLI 사건 생성 시 기존 창 종료 필요**
   - `create_autopsy_case()`는 `autopsy64.exe` CLI를 호출하므로 이미 다른 Autopsy 창이 실행 중이면 충돌할 수 있습니다. `check_autopsy_status()["server_running"]`으로 사전 안내 후 생성하는 흐름을 권장합니다.

---

## 5. 통합 테스트 명령어
```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_mcp tests.test_forensic tests.test_service -v
```
*(현재 45/45 통과 확인)*
