# /init-deep

Generate hierarchical CLAUDE.md files. Root + complexity-scored subdirectories.

## Usage

```
/init-deep                      # Update mode: modify existing + create new where warranted
/init-deep --create-new         # Read existing → remove all → regenerate from scratch
/init-deep --max-depth=2        # Limit directory depth (default: 3)
```

---

## Workflow (High-Level)

1. **Discovery + Analysis** — Measure scale, analyze structure, read existing CLAUDE.md. Use explore agents only for large, independent areas
2. **Score & Decide** — Determine CLAUDE.md locations from merged findings
3. **Generate** — Root first, then subdirs
4. **Review** — Deduplicate, trim, validate

---

## Phase 1: Discovery + Analysis

### Explore

먼저 아래 구조 분석으로 규모를 잰다. 파일 100개 이하이고 코드 2,000줄 이하면 에이전트 없이 Grep/Read로 직접 분석한다.

더 크면 서로 독립된 영역(패키지, 앱, 서버)마다 `Agent(subagent_type="Explore", run_in_background=true)`를 하나씩, 한 메시지에서 띄운다. 프롬프트에는 맡은 영역, 찾을 것(명령, 코드만 보면 틀리게 할 함정, 문서에 없는 규칙), 반환 형식을 쓴다. 에이전트에 맡긴 영역은 직접 다시 읽지 않는다.

### Main Session Analysis

#### 1. Bash Structural Analysis
```bash
# Directory depth + file counts
find . -type d -not -path '*/\.*' -not -path '*/node_modules/*' -not -path '*/venv/*' -not -path '*/dist/*' -not -path '*/build/*' | awk -F/ '{print NF-1}' | sort -n | uniq -c

# Files per directory (top 30)
find . -type f -not -path '*/\.*' -not -path '*/node_modules/*' | sed 's|/[^/]*$||' | sort | uniq -c | sort -rn | head -30

# Code concentration by extension
find . -type f \( -name "*.py" -o -name "*.ts" -o -name "*.tsx" -o -name "*.js" -o -name "*.jsx" -o -name "*.go" -o -name "*.rs" \) -not -path '*/node_modules/*' | sed 's|/[^/]*$||' | sort | uniq -c | sort -rn | head -20

# Existing CLAUDE.md files
find . -type f -name "CLAUDE.md" -not -path '*/node_modules/*' 2>/dev/null
```

#### 2. Read Existing CLAUDE.md
```
For each existing CLAUDE.md found:
  Read(file_path=file)
  Extract: key insights, conventions, anti-patterns
  Store in EXISTING_CLAUDE map
```

If `--create-new`: Read all existing first (preserve context) → then delete all → regenerate.

#### 3. Codebase Symbol Analysis

LSP 도구가 있으면 정의와 참조는 LSP로 찾고, 나머지는 Grep/Glob으로 찾는다:

```
# Find exports and public API surfaces
Grep(pattern="^export (default |)(class|function|const|interface|type) ", glob="*.{ts,tsx,js,jsx}")
Grep(pattern="^(class |def |func )", glob="*.{py,go,rs}")

# Find module boundaries
Glob(pattern="**/index.{ts,tsx,js,jsx}")
Glob(pattern="**/__init__.py")
Glob(pattern="**/mod.rs")

# Find configuration and entry points
Glob(pattern="**/package.json")
Glob(pattern="**/Cargo.toml")
Glob(pattern="**/go.mod")
Glob(pattern="**/pyproject.toml")
```

### Collect Background Results

에이전트를 띄웠으면 결과는 완료 알림으로 온다. 폴링하지 않는다.

**Merge**: bash + symbol analysis + existing + explore findings (있을 때).

---

## Phase 2: Scoring & Location Decision

### Scoring Matrix

| Factor | Weight | High Threshold | Source |
|--------|--------|----------------|--------|
| File count | 3x | >20 | bash |
| Subdir count | 2x | >5 | bash |
| Code ratio | 2x | >70% | bash |
| Unique patterns | 1x | Has own config | explore |
| Module boundary | 2x | Has index.ts/__init__.py | bash |
| Symbol density | 2x | >30 exports/classes | Grep |
| Cross-references | 3x | Imported by >10 files | Grep |

### Decision Rules

| Score | Action |
|-------|--------|
| **Root (.)** | ALWAYS create |
| **>15** | Create CLAUDE.md |
| **8-15** | Create if distinct domain |
| **<8** | Skip (parent covers) |

### Max Depth

Default max depth is 3. Respect `--max-depth=N` if provided.

### Output
```
CLAUDE_LOCATIONS = [
  { path: ".", type: "root" },
  { path: "src/hooks", score: 18, reason: "high complexity" },
  { path: "src/api", score: 12, reason: "distinct domain" }
]
```

---

## Phase 3: Generate CLAUDE.md

### Root CLAUDE.md

쓰기 전에 `Skill("claude-md-writing")`을 부르고 그 판별 질문, 파일 구조, 문장 기본형을 따른다. 폴더 트리, 개요, 코드에서 알 수 있는 내용은 넣지 않는다.

### Subdirectory CLAUDE.md

루트를 쓴 뒤 직접 쓴다. Phase 1에서 에이전트에 맡길 만큼 큰 독립 영역이 여럿일 때만 영역마다 에이전트를 하나씩 띄운다:

```
Agent(subagent_type="general-purpose", run_in_background=true, prompt=`
  Generate CLAUDE.md for directory: ${loc.path}
  Reason for creation: ${loc.reason}

  Rules:
  - 먼저 Skill("claude-md-writing")을 부르고 그 기준을 따른다
  - 루트 CLAUDE.md에 있는 내용은 반복하지 않는다
  - 이 폴더에서만 필요한 명령, 함정, 결정만 쓴다. 없으면 파일을 만들지 않고 그렇게 보고한다

  Context from root CLAUDE.md:
  ${ROOT_CLAUDE_CONTENT}

  Findings about this directory:
  ${RELEVANT_FINDINGS}
`)
```

---

## Phase 4: Review & Deduplicate

For each generated file:
1. **Remove generic advice** — Anything that applies to ALL projects of this type
2. **Remove parent duplicates** — Child must never repeat parent content
3. **Trim** — `claude-md-writing`의 판별 질문을 통과하지 못한 줄을 지운다

---

## Final Report

After all phases complete, output a summary:

```
=== init-deep Complete ===

Mode: {update | create-new}
Max Depth: {N}

Files:
  [OK] ./CLAUDE.md (root, {N} lines)
  [OK] ./src/hooks/CLAUDE.md ({N} lines, score: {S})
  [SKIP] ./src/utils (score: {S}, below threshold)

Dirs Analyzed: {N}
CLAUDE.md Created: {N}
CLAUDE.md Updated: {N}

Hierarchy:
  ./CLAUDE.md
  └── src/hooks/CLAUDE.md
```

---

## Anti-Patterns

- **Agents on small projects**: 직접 읽어 끝낼 수 있으면 에이전트를 띄우지 않는다
- **Ignoring existing**: ALWAYS read existing first, even with --create-new
- **Over-documenting**: Not every dir needs CLAUDE.md — use scoring
- **Redundancy**: Child never repeats parent
- **Generic content**: Remove anything that applies to ALL projects
- **Exceeding depth**: Respect --max-depth flag
