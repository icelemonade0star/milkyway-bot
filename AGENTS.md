# AGENTS.md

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
