# 고치기 전후 예시

각 예시 끝의 번호는 SKILL.md 1절 판별 질문 번호다. 경로·이유는 형태를 보여주기 위한 가상 예시이고 실제 저장소 사실이 아니다.

## 지울 줄

| 전 | 판단 |
|---|---|
| `This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.` | 1. 결과를 바꾸지 않는 `/init` 기본 문구 |
| 앱 8개의 경로·용도 표, 모듈 디렉터리 구조 설명 | 2. 폴더를 열면 보인다 |
| `Next.js가 server-only를 내장 처리하므로 설치하지 않는다` | 1. Claude가 이미 안다 |
| `공통 규칙은 상위 CLAUDE.md에 있다` | 5. 상위 파일은 자동 로드된다 |

## 남기되 고칠 줄

전:
```
- IMPORTANT: 절대로 커밋하지 마세요!! 이건 정말 중요합니다.
```
후:
```
- 커밋은 사용자가 요청할 때만 한다. 작업 중 상태가 원격에 남지 않게 하기 위함.
```
강조어를 빼고, 이유를 한 구절 붙였다. 정말 예외가 없어야 하면 훅으로 옮긴다(3).

전:
```
- 프론트 작업할 때는 디자인 시스템을 잘 활용해 주세요.
```
후:
```
- `apps/web/` 화면을 만들 때는 `packages/ui`의 컴포넌트를 먼저 찾고, 없을 때만 새로 만든다. 디자인 토큰이 `packages/ui`에만 연결돼 있기 때문.
```
조건을 경로로, "잘 활용"을 확인 가능한 행동으로 바꿨다.

전:
```
- LegacyApiClient를 쓰지 마세요.
```
후:
```
- API 호출은 `src/lib/http.ts`의 `http`로 한다. `LegacyApiClient`는 import 경로만 남고 서버 쪽이 내려갔다.
```
금지 대신 대안을 앞에 두고, 코드만 보면 틀리게 할 함정임을 이유로 남겼다.

## 옮길 줄

| 내용 | 옮길 곳 |
|---|---|
| PR 생성 6단계 절차 | skill (여러 단계 절차, 4) |
| `apps/admin/`에서만 쓰는 테이블 컴포넌트 규칙 | `apps/admin/CLAUDE.md` 또는 `.claude/rules/admin.md`(`paths: apps/admin/**`) (4) |
| `.env` 파일을 읽지 않는다 | permission deny 또는 훅 (3) |
| 팀원 온보딩용 배경 설명 | README·노션. CLAUDE.md에는 위치 한 줄 (4절 표 마지막 행) |
