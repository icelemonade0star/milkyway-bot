# AGENTS.md

## 작업 범위와 보고

- 작업 전 현재 브랜치, 기존 변경, 관련 문서와 영향 범위를 확인한다. 확정된 요구사항과 제안을 구분하고, 결과를 바꿀 만한 모호함은 사용자에게 확인한다. 사용자가 작업 중인 변경은 보존한다.
- 개발·테스트·운영의 DB와 인증 정보를 분리한다. 테스트에는 실제 사용자 데이터를 쓰지 않고 채팅 본문, 개인정보, 토큰을 로그와 검증 산출물에 불필요하게 남기지 않는다.
- 운영 배포, 비밀값·권한 변경, 데이터 파기, CI 기준 완화는 사용자 승인 후 진행한다. 정확성과 복잡성을 각각 검토하고, 변경 내용과 검사 결과, 미검증 항목, 남은 위험을 한국어로 보고한다.
- 문서는 관련 코드와 함께 변경하고 병합 후의 동작을 설명한다. 임시 진행 상태를 저장소 문서에 기록하지 않는다.

## 브랜치와 병합

- `dev`는 개발, `main`은 운영 영구 브랜치다. 삭제하거나 직접 push하지 않고 PR의 출발 브랜치로도 쓰지 않는다. 일반 변경은 최신 `dev`에서 별도 작업 브랜치를 만들어 `dev` 대상 PR로 병합한다.
- PR을 열기 전에 관련 검사를 로컬에서 실행한다. PR을 연 후에는 수정 사항을 모아서 push한다. 충돌 해결이나 필요한 의존 변경 없이 CI 재실행만을 위해 기준 브랜치를 합치지 않는다. 실패한 검사는 원인을 확인하고 일시적 장애인 경우 근거를 남긴 뒤 재실행한다.
- 병합 직전에 head와 base SHA, 변경 범위, 충돌, 리뷰와 해당 커밋의 검사 결과를 확인한다. 기준이 달라졌으면 병합 결과를 다시 검증한다. 실패·진행 중·누락된 검사는 통과로 간주하지 않는다. 문서 전용 예외와 세부 절차는 [개발 및 배포 규칙](docs/development.md)을 따른다.
- 운영 릴리스는 승인된 버전과 검증된 `dev` SHA에서 만든 `release/vX.Y.Z` → `main` PR을 사용한다. 제목은 `Release vX.Y.Z`로 맞춘다. 운영 배포 승인을 받은 뒤 merge commit 방식으로 병합한다. `dev` 검증으로 릴리스 PR 검사를 대체하지 않는다.

## Encoding

- Treat repository text files as UTF-8 with LF line endings.
- On Windows PowerShell, mojibake in command output is not proof that a file is corrupted.
- Before reporting broken Korean text, verify the file bytes with a UTF-8-aware read.
- Prefer one of these checks when Korean text appears garbled:
  - `Get-Content -Encoding UTF8 -Path <file>`
  - `python -B -c "from pathlib import Path; print(Path('<file>').read_text(encoding='utf-8-sig'))"`
  - `[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); $OutputEncoding = [System.Text.UTF8Encoding]::new($false)`
- Do not rewrite Korean strings solely to fix apparent encoding unless UTF-8 decoding confirms actual file corruption.

## Logging

- Logger call strings (`logger.info`, `logger.error`, `logger.warning`, `logger.debug`, etc.) should be written in Korean.
- Keep code identifiers, external API field names, protocol names, service names, and placeholder labels in their original spelling when that is clearer.
  - Examples: `accessToken`, `data`, `platform`, `status`, `Redis`, `Discord`, `HTTP 401`
  - Wrong: `logger.error("Failed to connect to database")`
  - Correct: `logger.error("데이터베이스 연결 실패")`
  - Correct: `logger.warning("토큰 갱신 실패: accessToken 없음, data=%s", data)`

## Verification

- Run `python scripts/check_utf8.py` after changing text files that may contain Korean.
- After creating or modifying Python files, including tests, run Pyright on the changed files with the project's virtual environment: `.venv/Scripts/python.exe -m pyright <changed-python-files> --pythonpath .venv/Scripts/python.exe`.
- Resolve newly introduced type errors before reporting completion. Passing runtime tests alone does not replace type checking.
- Handle optional values explicitly. When a third-party library has inaccurate synchronous/asynchronous type declarations, verify the actual client and return type before using a narrowly scoped `cast`; do not hide errors with blanket type-checking suppression.

## 테스트 설계 원칙

- 중요한 동작이나 계약이 깨질 때 실패하는 테스트만 작성한다. 기존 테스트로 잡을 수 있으면 재사용하고, 실패·경계 조건은 실제 위험에 맞춰 고른다. 버그를 재현할 수 있으면 회귀 테스트가 수정 전에는 실패하고 수정 후에는 통과하는지 확인한다.
- 결함을 잡을 수 있는 가장 단순한 계층에서 검증한다. 브라우저나 DB 통합 테스트는 해당 환경에서만 드러나는 결함을 확인할 때 쓴다.
- 요구사항과 입력을 기준으로 반환값, 저장 상태, 사용자 동작 등 관찰 가능한 결과를 검증한다. 문구나 스타일은 그 값 자체가 요구사항일 때만 검증한다.
- 테스트 상태를 격리하고 관찰 가능한 완료 조건을 기다린다. mock은 제어가 필요한 경계에 쓴다.
- 실패 원인을 확인한 뒤 검증을 수정하거나 제거한다. 완료 보고에 실행 결과와 미실행 사유를 남긴다.

## Temporary artifacts

- Keep temporary test and verification output in Git-ignored locations such as `artifacts/` or the system temporary directory.
- Before reporting completion, delete temporary artifacts created during the task, including screenshots, test output directories, logs, and one-off verification scripts, unless the user explicitly asks to keep them. Adding files to `.gitignore` does not replace cleanup.
- Delete only files and directories verified to be temporary artifacts. Preserve source files, test fixtures, user files, and requested deliverables; do not delete pre-existing files solely because they are untracked or ignored by Git.
- If cleanup fails, report the remaining paths and the reason instead of claiming that cleanup is complete.

## 보안 변경 검토

AI와 작업자는 PR에서 인증·권한, 입력 검증, 비밀값 노출, 의존성, 로그에 미치는 영향을 확인한다. 권한 경계가 바뀌면 허용과 거부를 모두 테스트하고, 검증하지 못한 동작과 복구 방법을 기록한다. 관리자 설정은 Notion의 ‘밀키웨이 봇·챗 보안 설정 및 점검 이력’의 확인일과 근거를 먼저 확인한다. 주간 갱신 PR만으로 상시 경고가 활성화됐다고 판단하지 않는다.

긴급 운영 보안 패치는 일반 릴리스 출발점의 예외다. 최신 main에서 [긴급 보안 패치 절차](docs/development.md#긴급-보안-패치)를 따르고, 버전·운영 승인과 전체 CI를 유지한다.
