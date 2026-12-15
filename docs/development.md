# 밀키웨이 봇 개발 및 배포 규칙

## 일반 변경

1. 최신 `dev`에서 주제별 작업 브랜치를 만든다. 다른 작업의 미커밋 변경이 있으면 섞지 않는다.
2. [작업 지침](../AGENTS.md)에 따라 관련 테스트, 변경한 Python 파일의 Pyright, UTF-8 검사와 `git diff --check`를 실행한다. 오버레이 JavaScript를 변경했다면 `node --test tests/overlay_runtime.test.js`도 실행한다.
3. `dev` 대상 PR에 변경 이유, 검증 결과, 빠진 검사와 위험을 기록한다. 최종 커밋과 병합 기준, 리뷰, 충돌, 아래 검사를 확인한 뒤 병합한다.
4. `dev` push의 CI 결과를 확인한다. `dev` 병합은 운영 서버에 배포되지 않는다.

## 자동 검사와 수동 확인

| 대상 | 자동 검사 |
| --- | --- |
| 작업 브랜치 push | PR을 열기 전에는 실행하지 않음 |
| `dev`, `main` 대상 PR 전체 | `policy`가 출발 브랜치와 릴리스 제목을 확인하고 `dependencies`가 pip-audit으로 Python 의존성의 신규 취약점을 검사함 |
| 모든 PR과 코드가 바뀐 두 브랜치의 push | `security`가 기준 커밋 이후 들어온 커밋을 Gitleaks로 검사함. 검출값은 가림 |
| 코드 또는 설정이 바뀐 PR과 병합 후 push | `test`가 lint, UTF-8, Pyright, PostgreSQL과 Chromium을 포함한 pytest, 오버레이 JS 테스트를 실행함 |
| Markdown 또는 `docs/`만 변경 | PR에서 정책·의존성·비밀값 검사와 `ci-required`는 실행함. 전체 테스트와 병합 후 자동 배포는 생략함 |

같은 PR의 새 커밋과 제목·본문·대상 편집은 이전 실행을 대체한다. PR의 병합 결과와 기준 커밋을 비교해 문서 전용 여부를 판정한다. 판정 실패, 필수 작업의 실패·취소·예상 밖 생략은 `ci-required`에서 실패로 처리한다. 병합 전 최종 SHA의 검사와 변경 범위를 확인한다.

GitHub의 `Protect main and dev` 규칙에서 `Require status checks to pass`를 켜고 GitHub Actions의 `ci-required`만 필수 검사로 지정한다. 첫 PR에서 검사 이름과 결과를 먼저 확인한다. `test`는 문서 전용 변경에서 생략된다. 영구 브랜치 삭제와 강제 push 제한, PR 의무화를 유지한다.

의존성 검사는 기준 커밋과 병합 결과의 `requirements.txt`, `requirements-test.txt`를 각각 해석해 전이 의존성까지 검사한다. 패키지와 취약점 ID의 조합이 새로 추가되거나 검사에 실패하면 병합을 막는다. 기존 취약점은 별도로 추적한다. 버전을 고정하지 않은 패키지는 검사 시점의 의존성 해석 결과를 사용한다. 비밀값이 검출되면 공개 PR에 원문을 올리지 않고 발급처에서 폐기·교체 여부를 확인한다. PR 중간 커밋도 검사하므로 최종 파일에서 값만 지워서는 해결되지 않는다.

Dependabot은 매주 Python과 GitHub Actions 업데이트를 생태계별로 묶어 `dev`에 제안한다. 호환성, 보안 영향, 의존성 충돌을 검토한다. 여러 PR을 통합할 경우 최신 `dev`에서 `deps/<주제>`를 만들고 검토한 변경만 포함한다. 병합 뒤 실제 반영된 항목만 중복 정리한다.

## 운영 릴리스

1. `git fetch origin` 후 `git rev-parse origin/dev`로 검증한 SHA를 기록한다. `git diff --stat origin/main...origin/dev`와 실제 변경을 검토하고 사용자와 릴리스 버전을 확정한다.
2. 기록한 SHA에서 `release/vX.Y.Z`를 생성한다. 이 저장소의 `main` 대상 PR 제목을 `Release vX.Y.Z`로 지정한다. 변경 요약, 마이그레이션·환경 변수 영향, 검증 결과, 장애 시 복구 계획을 작성한다. 브랜치와 제목 검사는 서비스 버전을 자동 변경하지 않는다.
3. PR head가 기록한 SHA인지, 기준이 바뀌지 않았는지, 릴리스 전체 변경에 대한 검사가 성공했는지 확인한다. 사용자 승인 후 merge commit으로 병합한다. 운영 변경을 포함한 `main` push는 CI 성공 후 자동 배포된다.
4. CD는 운영 배포를 직렬화한다. 이미지 게시 전과 서버 체크아웃 전에 대상이 최신 `main`의 조상이거나 동일한 커밋이고 문서를 제외한 파일이 같은지 확인한다. 더 최신 코드가 있거나 확인에 실패하면 중단한다. 수동 실행은 `main` 전용이며 자동 CI 성공 조건을 거치지 않으므로 해당 SHA의 검사 결과와 운영 승인을 먼저 확인한다.
5. 병합 후 CI와 CD, 실행 중인 이미지 SHA, Compose 상태, Nginx 설정과 `/health` 응답을 확인한다. 복구 시 [서버 작업 주의사항](db-access.md)을 확인한다. `main`과 `dev`가 남아 있는지 확인하고 병합된 임시 브랜치만 정리한다. 운영 전용 변경을 개발에 반영할 때는 `main`에서 별도 `sync/<주제>`를 만들어 `dev` 대상 PR을 연다.
