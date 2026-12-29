# Git Workflow

> 핵심 메시지: **"커밋은 코드 히스토리가 아니라 의사결정 히스토리다."**

## 목차

- [1. 브랜치 전략](#1-브랜치-전략) — 기본값 GitHub Flow, 브랜치 네이밍
- [2. 커밋 메시지 (Conventional Commits)](#2-커밋-메시지-conventional-commits)
- [3. PR 작성](#3-pr-작성)
- [4. 코드 리뷰](#4-코드-리뷰)
- [5. Rebase vs Merge](#5-rebase-vs-merge)
- [❌ 안티패턴](#-안티패턴)

***

## 1. 브랜치 전략

프로젝트에 정해진 브랜치 전략이 있으면 그것을 따른다. `CLAUDE.md`·`README`, CI 설정, 최근 PR의 base 브랜치로 확인한다. 없으면 GitHub Flow를 쓴다.

### 기본값 — GitHub Flow

> 참조: [GitHub Docs · GitHub flow](https://docs.github.com/en/get-started/using-github/github-flow) · [GitHub Flow 원문](https://githubflow.github.io/) (배포·긴급 수정)

```
main에서 브랜치 생성 → 커밋·push → PR → 리뷰·CI → main 머지 → 브랜치 삭제
```

* **`main`은 항상 배포 가능한 상태** — 오래 유지하는 브랜치는 `main` 하나다
* **머지하면 바로 배포** — 머지 전 확인은 preview 배포로 한다
* **긴급 수정도 같은 흐름** — `main`에서 `hotfix/` 브랜치를 만들어 PR로 합친다

**PR 크기** (GitHub Flow가 정한 것이 아니라 이 스킬의 기준):

* **브랜치는 짧게** — 길어지면 PR을 나눈다
* **PR 300-400줄** — 리뷰어가 집중할 수 있는 범위 ([code-review.md](code-review.md) 참조)
* **수직 슬라이싱** — 큰 기능은 4단계로 쪼갠다 — (1) 데이터 레이어 (2) UI 컴포넌트 (3) 페이지 통합 (4) 테스트·접근성

### 브랜치 네이밍

```
feat/기능명       # 새 기능
fix/버그명        # 버그 수정
refactor/대상     # 리팩토링
perf/대상         # 성능 개선
chore/작업명      # 의존성, 설정 등
docs/문서명       # 문서만 수정
hotfix/대상       # 긴급 프로덕션 수정
```

***

## 2. 커밋 메시지 (Conventional Commits)

`commit-convention` 스킬을 따른다.

***

## 3. PR 작성

```markdown
## 변경 사항
- 사용자 프로필 페이지 추가
- 프로필 수정 API 연동

## 스크린샷 (UI 변경 시 필수)
![프로필 페이지](./screenshot.png)

## 테스트
- [ ] 로컬에서 빌드 확인
- [ ] 타입 체크 통과
- [ ] 기존 테스트 통과

## 관련 이슈
Closes #123
```

***

## 4. 코드 리뷰

> 전체 체크리스트·코멘트 컨벤션·리뷰 흐름은 [code-review.md](code-review.md) 참조.

**빠른 요약**:

* **작성자**: self-review → CI 통과 → PR 생성 → 리뷰어 지정
* **리뷰어**: 24시간 이내 1차 리뷰
* **코멘트 prefix**: `[blocker]` · `[suggestion]` · `[question]` · `[nit]` · `[praise]`
* **PR 크기**: 300-400줄 이내 (초과 시 분할)

***

## 5. Rebase vs Merge

프로젝트에 정해진 머지 방식이 없으면 아래를 따른다.

| 상황          | 방법           | 이유                    |
| ----------- | ------------ | --------------------- |
| 작업 브랜치(`hotfix/` 포함) → main | Squash Merge | 히스토리 깔끔 (1 PR = 1 커밋) |
| main → feat | Rebase       | 선형 히스토리 유지            |

```bash
# main 최신 변경사항 가져오기
git checkout feat/my-feature
git fetch origin main
git rebase origin/main

# 충돌 해결 후
git add .
git rebase --continue
git push --force-with-lease  # force-with-lease 사용
```

***

## ❌ 안티패턴

* **"WIP" 커밋 그대로 PR**: rebase로 정리 후 올리기
* **main에 직접 push**: 반드시 PR 거치기
* **PR 1000줄+**: 리뷰 불가능. 작게 나누기
* **커밋 메시지 "fix"**: 무엇을 고쳤는지 명확히
* **force push (--force)**: `--force-with-lease` 사용 (안전)

***

> 📎 관련: [ci-cd.md](ci-cd.md) · [code-quality.md](code-quality.md)
