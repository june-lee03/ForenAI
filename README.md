
# ForenAI

### AI 기반 디지털 포렌식 실습 환경 자동 생성 및 평가 시스템

ForenAI는 AI를 활용하여 디지털 포렌식 실습 사건을 설계하고,
가상 머신(VM)에서 실제 분석 가능한 증거를 생성하는 교육용 프로그램입니다.

학습자는 Autopsy를 통해 원본 증거를 분석하고,
제출한 정답과 증거 근거를 바탕으로 자동 평가를 받을 수 있습니다.

---

## 1. 개발 목적

- 디지털 포렌식 실습 환경 구축 과정 자동화
- 학습 수준에 따른 맞춤형 실습 문제 제공
- 실제 파일 시스템 기반 증거 분석 환경 제공
- 정답 및 증거 근거 기반 자동 평가
- 교수자의 실습 자료 제작 부담 감소

## 2. 주요 기능

### AI 사건 설계
- HaiGPT API 기반 사건 시나리오 생성
- 사건 유형 및 난이도 선택
- 파일 생성·복사·이동·이름 변경·휴지통 이동 계획 생성
- 시나리오 및 실습 문제 자동 검증
- 생성 오류에 대한 재시도 및 안정화

### AI 질문 및 풀이 정확성 검증
- 하나의 문항에서 복수 정답을 요구하는 오류 방지
- 파일 작업 계보 기반 원본 및 복사본 구분
- 질문과 실제 파일 작업 간 의미 일치 검증
- AI 풀이 생성 시 대상 작업 및 파일 계보 정보 활용

### 포렌식 증거 생성
- VirtualBox 기반 실제 VM 실행
- 시나리오에 따른 파일 작업 수행
- RAW 디스크 이미지 생성
- SHA-256 기반 증거 무결성 검증
- 작업 결과 및 증거 메타데이터 저장

### 자동 정답 및 풀이 생성
- 실제 VM 실행 결과 기반 정답 생성
- 문제별 증거 참조 경로 제공
- AI 기반 단계별 풀이 생성
- 학습 목표 및 분석 한계 제공

### 자동 채점
- 정답 일치 여부 평가
- 증거 근거 일치 여부 평가
- 정답 70%, 증거 근거 30% 반영
- 문제별 점수 및 피드백 제공

### Autopsy 연동
- RAW 증거 이미지 자동 사건 등록
- Autopsy 사건 자동 열기
- MCP 서버 연결 상태 확인
- 원본 파일 및 휴지통 증거 조회
- Autopsy 사건 삭제 및 원본 증거 보존

### 실습 자료 관리
- 학생용 및 교수용 자료 분리
- ZIP 형식 다운로드
- 생성된 사건 이력 관리
- 실제 포렌식 모드 및 개발용 Mock 모드 제공

## 3. 지원 사건 유형

| 사건 유형 | 주요 실습 내용 |
| --- | --- |
| 내부정보 유출 | 기밀 문서 및 복사·이동 기록 분석 |
| 업무자료 삭제 | 삭제된 문서 및 휴지통 기록 분석 |
| 외부 사이트 반출 | 문서 및 합성 브라우저 기록 분석 |
| 메신저 자료 공유 | 문서 및 합성 메신저 기록 분석 |
| 자유 주제 | 사용자가 입력한 실습 목표 기반 사건 생성 |

## 4. 지원 증거 형식

| 형식 | 활용 |
| --- | --- |
| TXT | 업무 기록 및 일반 텍스트 |
| PDF | 보고서 및 기밀 문서 |
| DOCX | 업무 문서 및 계약서 |
| XLSX | 예산 및 업무 데이터 |
| SQLite DB | 합성 브라우저·메신저 기록 등 |

문서 및 데이터베이스는 실제 파일 형식으로 생성됩니다.
브라우저 및 메신저 데이터는 교육을 목적으로 생성된 합성 데이터입니다.

## 5. 난이도 구성

| 구분 | 생성 파일 수 | 전체 작업 수 | 문제 수 |
| --- | ---: | ---: | ---: |
| 초급 | 3개 | 4~5개 | 2개 |
| 중급 | 5개 | 8~10개 | 3개 |
| 고급 | 7개 | 13~15개 | 4개 |

- 초급: 단일 증거 탐색 및 기본 정보 확인
- 중급: 관련 파일 비교 및 작업 관계 추적
- 고급: 불필요한 증거 선별 및 복합 증거 분석

ForenAI의 시나리오 설계는 NIST SP 800-86의
포렌식 절차를 참고하며, 난이도 분류는
Bloom의 개정 교육목표 분류 체계와
디지털 포렌식 교육 관련 선행 연구를 참고하였습니다.

자세한 설계 기준과 자동 검증 방식은 아래 문서에서 확인할 수 있습니다.

- [시나리오 및 난이도 설계 근거](docs/design_rationale.md)

## 6. 시스템 동작 과정

```mermaid
flowchart TD
    A[실습 목표 및 난이도 선택] --> B[AI 사건 설계]
    B --> C[시나리오 및 문제 검증]
    C --> D[VirtualBox VM 실행]
    D --> E[파일 작업 및 증거 생성]
    E --> F[RAW 이미지 및 SHA-256 생성]
    F --> G[자동 정답 생성]
    G --> H[AI 단계별 풀이 생성]
    H --> I[학생용 및 교수용 자료 생성]
    I --> J[Autopsy 사건 등록 및 분석]
    J --> K[정답 및 증거 근거 제출]
    K --> L[자동 채점 및 MCP 원본 증거 조회]
```

## 7. 기술 스택

| 구분 | 기술 |
| --- | --- |
| Language | Python |
| Frontend | Streamlit |
| AI | HaiGPT API |
| Virtual Machine | Oracle VirtualBox |
| Digital Forensics | Autopsy |
| Integration | Model Context Protocol (MCP) |
| Data Format | JSON, SQLite |
| Document Generation | ReportLab, python-docx, openpyxl |
| Version Control | Git, GitHub |
| Testing | unittest |

## 8. 프로젝트 구조

```text
ForenAI/
├── ai/
│   ├── ai_generator.py
│   ├── action_planner.py
│   ├── question_planner.py
│   ├── difficulty_generator.py
│   ├── scenario_templates.py
│   ├── scenario_validator.py
│   ├── question_validator.py
│   ├── evidence_formats.py
│   ├── evidence_visibility_validator.py
│   ├── scenario_evidence_validator.py
│   └── solution_generator.py
├── forensic/
│   ├── classes.py
│   ├── vm_controller.py
│   ├── evidence_collector.py
│   ├── file_builders.py
│   ├── file_operations.py
│   └── scripts/
├── mcp_tools/
│   ├── autopsy_connector.py
│   └── mcp_client.py
├── service/
│   ├── answer_generator.py
│   ├── grading.py
│   ├── package_generator.py
│   ├── presenter.py
│   └── mock_backend.py
├── prompts/
├── schemas/
├── docs/
├── tests/
├── outputs/
├── app.py
├── requirements.txt
├── .env.example
└── README.md
```

## 9. 설치 방법

### 9.1 사전 준비

- Python
- Git
- Oracle VirtualBox
- 실습용 가상 머신 및 기준 스냅샷
- Autopsy 4.23 이상
- HaiGPT API 키

### 9.2 저장소 복제

```bash
git clone https://github.com/june-lee03/ForenAI.git
cd ForenAI
```

### 9.3 가상환경 생성 및 활성화

Windows PowerShell 기준:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 9.4 라이브러리 설치

```bash
python -m pip install -r requirements.txt
```

### 9.5 환경변수 설정

```powershell
Copy-Item .env.example .env
```

`.env` 파일에 사용자의 실행 환경에 맞는 값을 입력합니다.

```env
HAIGPT_API_KEY=YOUR_API_KEY
HAIGPT_BASE_URL=https://factchat-cloud.mindlogic.ai/v1/gateway
HAIGPT_MODEL=gpt-5.4-mini

VM_NAME=YOUR_VM_NAME
VM_USERNAME=YOUR_VM_USERNAME
VM_PASSWORD=YOUR_VM_PASSWORD
VM_SNAPSHOT=clean-base

VBOXMANAGE_PATH="C:/Program Files/Oracle/VirtualBox/VBoxManage.exe"

OUTPUT_DIR=outputs
CONFIG_PATH=
```

VM 이름, 계정, 스냅샷 및 모델 정보는 실제 환경에 맞게 설정해야 합니다.

API 키와 VM 비밀번호가 포함된 `.env` 파일은
GitHub에 업로드하지 않습니다.

포렌식 환경 및 Autopsy 설정 방법은 아래 문서를 참고합니다.

- [포렌식 및 Autopsy 사용자 가이드](docs/forensic_autopsy_user_guide.md)
- [포렌식 MCP UI 연동 가이드](docs/ui_handoff_forensic_mcp.md)

## 10. 실행 방법

```bash
python -m streamlit run app.py
```

### 사용 순서

1. 실제 포렌식 모드 선택
2. 사건 유형 및 난이도 선택
3. 실습 목표 입력
4. AI 사건 생성
5. VM 증거 생성 및 정답·풀이 생성
6. 학생용·교수용 자료 다운로드
7. Autopsy 사건 자동 등록
8. Autopsy 사건 열기 및 증거 분석
9. 실습 문제 정답 및 증거 근거 입력
10. 자동 채점 및 MCP 원본 증거 확인

Autopsy 사건 자동 등록 전에는 실행 중인 Autopsy를 종료합니다.
자동 등록 시 기본 Ingest 모듈은 실행하지 않습니다.

## 11. 생성 결과

사건별 결과는 기본적으로 `outputs/` 폴더에 저장됩니다.

```text
outputs/
└── case_id/
    ├── evidence.raw
    ├── execution_result.json
    ├── scenario.json
    ├── student/
    │   └── questions.json
    ├── teacher/
    │   └── answers.json
    ├── student_case.zip
    ├── teacher_answer.zip
    └── autopsy_cases/
```

`autopsy_cases/`는 Autopsy 사건 등록 시 생성됩니다.

- evidence.raw: 원본 증거 이미지
- execution_result.json: VM 실행 결과 및 SHA-256
- scenario.json: AI 사건 설계 정보
- questions.json: 학생용 실습 문제
- answers.json: 정답 및 증거 근거, 단계별 풀이
- student_case.zip: 학생용 실습 패키지
- teacher_answer.zip: 교수용 평가 패키지
- autopsy_cases: Autopsy 분석용 사건 데이터

## 12. 테스트

### 전체 단위 테스트 실행

```bash
python -m unittest discover -s tests -v
```

### 테스트 결과

2026년 12월 14일 개발 환경 기준:

| 테스트 항목 | 결과 |
| --- | --- |
| 전체 단위 테스트 | 235개 통과 |
| 실제 VM 증거 생성 | 성공 |
| SHA-256 무결성 검증 | 성공 |
| Autopsy CLI 자동 사건 등록 | 성공 |
| Autopsy 자동 사건 열기 | 성공 |
| MCP 원본 증거 조회 | 성공 |
| 존재하지 않는 증거 조회 | not_found 확인 |
| Autopsy 백엔드 사건 삭제 | 성공 |
| 삭제 후 원본 증거 보존 | 성공 |
| Streamlit 자동 채점 | 100/100점 확인 |
| Streamlit MCP 증거 조회 | 성공 |

실제 환경 테스트는 대표 실습 사건을 대상으로 수행하였습니다.

## 13. 개발 역할

| 담당 | 주요 역할 |
| --- | --- |
| AI | 사건 설계, 난이도 분류, 문제 검증, AI 풀이 생성 |
| 포렌식 | VM 실행, 증거 생성, 무결성 검증, Autopsy MCP |
| 서비스 | Streamlit UI, 정답 생성, 자동 채점, 자료 패키징 |

## 14. 한계점 및 향후 개선 방향

- AI 생성 결과의 지속적인 안정성 개선
- 지원하는 디지털 포렌식 증거 유형 확대
- 문제별 독립적인 MCP 원본 증거 검증
- 브라우저 및 메신저 DB 내용 기반 자동 채점
- Autopsy Ingest 자동화 검증 및 개선
- 추가 실습 사례 및 난이도별 교육 효과 검증

본 프로그램은 교육용 디지털 포렌식 실습 시스템이며,
실제 수사 및 법적 증거 분석 시스템을 대체하지 않습니다.

## 15. 참고 문서

- [시나리오 및 난이도 설계 근거](docs/design_rationale.md)
- [포렌식 및 Autopsy 사용자 가이드](docs/forensic_autopsy_user_guide.md)
- [포렌식 MCP UI 연동 가이드](docs/ui_handoff_forensic_mcp.md)
- [시나리오 데이터 명세](schemas/scenario_spec.md)

### 학생용 웹 실습 및 외부 배포

- 사건 생성 후 학생용 웹 서버 자동 실행
- Cloudflare Tunnel 기반 외부 HTTPS 링크 자동 발급
- 별도의 개발 환경 없이 웹 브라우저로 실습 참여
- 학생용 증거 이미지 및 문제지 다운로드
- 학생 PC의 Autopsy 자동 등록 및 실행 지원
- 최초 1회 Autopsy 연결 도구 설치 필요
- 학번 및 이름 기반 답안 제출
- 제출 후 자동 채점 및 문항별 AI 풀이 제공

### 교수자 과제 및 성적 관리

- 사건별 학생용 과제 링크 생성
- SQLite 기반 학생 제출 및 성적 데이터 저장
- 제출 인원 및 평균 점수 조회
- 학번, 이름, 점수 및 제출 내역 확인
- Excel 성적표 다운로드
- 동일 학번 중복 제출 방지
- 과제 마감 및 외부 서버 관리

### 외부 배포 환경 및 제한사항

- 교수자 웹은 로컬 환경에서만 운영
- 학생용 웹만 외부 인터넷에 공개
- 교수자 PC와 외부 터널이 실행 중이어야 접속 가능
- 임시 터널 재시작 시 배포 주소 변경 가능
- 학생 본인 인증은 향후 개선 사항
- 현재 제출 직후 정답 및 풀이를 제공하는 학습용 구조