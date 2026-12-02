#!/usr/bin/env python3
"""PreToolUse 훅 — 파일을 지우는 Bash 명령을 판정한다.

판정은 세 가지다.
  allow — 안전하다고 확신하는 삭제만 묻지 않고 통과시킨다 (아래 「자동 허용 범위」).
  deny  — 재귀 삭제(`rm -r/-R/-rf/-fr`)인데 대상이 산출물 폴더도, git으로 복구 가능한 폴더도 아니면 차단한다.
          (settings.json의 deny 규칙은 예외를 둘 수 없어서 이 규칙을 훅으로 옮겼다.)
  ask   — 그 밖에 삭제로 보이는 명령은 사용자에게 묻는다.

삭제 여부는 명령을 shlex로 쪼개 "실제로 실행되는 명령"을 보고 판단한다.
따옴표 안의 글자(`git commit -m 'rm unused'`, `grep os.remove`)는 삭제로 보지 않는다.
쪼갤 수 없는 형태(heredoc, `$(…)`, 서브셸)는 예전처럼 문자열 전체를 훑어 보수적으로 ask 한다.
`bash -c`, `xargs`, `python -c` 같은 래퍼는 인자 안까지 훑는다.

rm·rmdir·unlink는 settings.json permissions.ask에 두지 않는다 — 훅의 allow가 settings의 ask 규칙을 이기지 못해,
여기서 허용한 삭제(.orchestrator/ 하위 등)도 다시 묻기 때문이다(2026-11-12 사용자 결정). 그래서 이 세 명령은 훅이 유일한 판정이고,
훅이 오류로 죽으면 묻지 않고 auto 모드 판단으로 넘어간다. 나머지 삭제 명령(shred·trash·find -delete·git clean·mv → .Trash)은
아직 settings.json의 ask 규칙에도 있어, 훅이 allow해도 settings가 묻는다.
ask 사유에는 `대상:` 줄(삭제 대상의 경로·종류·크기·수정일, 확정 못 하면 "해석 불가")이 붙는다. rm·rmdir·unlink·trash·shred·srm·git rm·mv → .Trash는 `~`·`$HOME`·글롭까지 풀어 보여주고, find -delete는 탐색 경로·조건을 보여준다(표시 전용, 판정과 무관).
"""
import fnmatch
import glob
import itertools
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import time

# 명령 경계(시작·공백·; & | ( ` ' " $ /) 뒤의 삭제 명령어. `docker run --rm`, `form` 같은 것은 제외된다.
DELETE_CMD = re.compile(r"""(?:^|[\s;&|(`'"$/])(?:rm|rmdir|unlink|shred|srm|trash)(?=$|[\s;&|)`'"])""")
OTHER_PATTERNS = [
    re.compile(r"(?:^|\s)-delete\b"),  # find … -delete
    re.compile(r"\bgit\s+clean\b"),
    re.compile(r"\.Trash\b"),  # mv … ~/.Trash
    re.compile(r"\bos\.(?:remove|unlink|rmdir|removedirs)\b"),
    re.compile(r"\bshutil\.rmtree\b"),
    re.compile(r"\.unlink\(|\b(?:rmSync|unlinkSync|rmdirSync)\b|\bfs(?:\.promises)?\.(?:rm|unlink|rmdir)\b"),
]

# --- 실제 실행되는 명령 기준의 삭제 판별 ---
DELETE_NAMES = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "rimraf"}
WRAPPER_NAMES = {
    "bash", "sh", "zsh", "dash", "ksh", "eval", "exec", "xargs", "sudo", "env", "nohup", "time", "command",
    "node", "deno", "bun", "ruby", "perl", "php", "osascript",
}

# --- 자동 허용 범위 ---
# 0) .orchestrator/ 하위는 이름·종류(.env·lock 등 포함)와 무관하게 허용한다. 대상이 전부 글자로 `.orchestrator/<하위>`면
#    변수(`$X`·`${X}`)·`~`·cd·파이프가 끼어도 허용한다(`..`가 끼면 제외). find의 탐색 경로도 같다(2026-11-11 사용자 결정)
#    `cd <.orchestrator 하위> && … && rm out`처럼 `&&`로만 이어진 cd 뒤의 상대 경로(`/`·`~`·`$`·`{}`·`..` 없음)도
#    그 아래로 보고 허용한다(2026-11-18 사용자 결정, _orch_chain_ok). 여러 줄·heredoc·`$(…)` 명령은 쪼개지 못해 여전히 묻는다
# 1) AI 산출물(.orchestrator/)과 /tmp(= /private/tmp) 하위 — 파일·폴더 모두, 확장자 무관(_tmp_ok)
#    단 /tmp에서 실행 중인 프로그램의 소켓·잠금(TMP_RUNTIME_GLOBS·소켓·FIFO), 내 소유가 아닌 것,
#    Claude 세션 임시 폴더의 뿌리(claude-<uid>)와 프로젝트별 폴더는 자동 허용하지 않는다
# 2) 프로젝트(cwd) 안의 일반 코드 파일(CODE_EXT)과 쓰레기 파일(JUNK_GLOBS) — git 추적 여부 무관
# 3) 프로젝트(cwd) 안의 재생성 가능한 산출물 폴더(BUILD_DIRS) — 재귀 삭제 허용
# 4) 프로젝트(cwd) 안에서 git에 커밋돼 있고 수정 중이 아닌 파일·폴더 — `git checkout`으로 되살릴 수 있다
#    (폴더는 안에 추적되지 않은·ignore된·수정 중인 파일이 하나도 없어야 한다)
# 5) IGNORED_OK_DIRS(build, out, .venv, venv) — 폴더가 통째로 gitignore돼 있으면 산출물로 본다
# 6) `git rm`(옵션 -q·-r·--만, 글롭·pathspec 매직 없이) — 대상이 위 1)~4)와 같은 기준이면 허용한다(judge_git_rm)
#    git rm은 커밋 안 한 수정이 있는 파일을 스스로 거부하므로 같은 대상이면 rm보다 안전하다. -f·--cached 등은 묻는다
# 7) `rmdir`(옵션 -v·--만) — 빈 폴더만 지우므로 1)의 경로나 프로젝트(cwd) 안의 폴더면 허용한다(judge_rmdir). -p 등은 묻는다
#    같은 명령에 cd가 있으면(상대 경로를 믿을 수 없음) rm·git rm·rmdir 모두 묻는다
# 단, NEVER_FILE_GLOBS(비밀값·키·로컬 DB·lock 파일)와 보호 디렉터리 안은 위 규칙과 무관하게 자동 허용하지 않는다.
# rm 인자의 글롭(`*.log`)은 실제 파일 목록으로 펼쳐 하나하나 판정한다.
SAFE_DIR_NAMES = {".orchestrator"}
TMP_ROOTS = tuple(sorted({os.path.realpath("/tmp"), "/private/tmp", "/tmp"}))
# /tmp 바로 아래에서 실행 중인 프로그램이 쓰는 것(소켓·잠금·세션 상태) — 지우면 그 프로그램이 끊긴다. 안쪽까지 자동 허용하지 않는다
TMP_RUNTIME_GLOBS = (
    "cc-socks", "ccd-ssh.*", "tmux-*", "com.apple.*", "claude-mcp-browser-bridge-*", "cmux-*", "powerlog",
    ".X*-lock", ".X11-unix", ".ICE-unix", "*.sock", "*.pid", "*.lock",
)
TMP_SESSION_ROOT_GLOB = "claude-[0-9]*"  # Claude Code 세션 임시 폴더 — 이 폴더와 그 바로 아래(프로젝트별)는 다른 세션 것까지 지우므로 묻는다
TMP_SOCKET_SCAN_LIMIT = 2000  # 폴더를 지울 때 소켓을 찾아볼 항목 수 상한(두 단계까지)
CODE_EXT = {
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".scss", ".less",
    ".html", ".vue", ".svelte", ".py", ".php",
}  # .md·.mdx는 커밋 전 계획 문서일 수 있어 4)의 git 조건으로만 허용한다
JUNK_GLOBS = (
    "*.log", "*.tmp", "*.bak", "*.orig", "*.rej", "*.swp", "*.swo", ".DS_Store", "*.pyc",
    "*.tsbuildinfo", ".eslintcache", "*.snap",
)
BUILD_DIRS = {
    "dist", ".next", ".turbo", ".vercel", "coverage", "node_modules",
    ".cache", ".parcel-cache", ".svelte-kit", ".nuxt", ".output", ".expo", "storybook-static",
    "playwright-report", "test-results", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
}
IGNORED_OK_DIRS = {"build", "out", ".venv", "venv"}
PROTECTED_DIR_NAMES = {".git", ".claude", ".github", ".husky", ".vscode", "config", "migrations"}  # 폴더·파일 공통
FILE_PROTECTED_DIR_NAMES = {"node_modules"}  # 폴더째 지우는 건 허용, 그 안의 개별 파일은 건드리지 않는다
NEVER_FILE_GLOBS = (  # scratchpad 안이어도, git에 커밋돼 있어도 묻는다
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "id_rsa*", "id_ed25519*",
    "id_ecdsa*", "*.sqlite", "*.sqlite3", "*.db", "*.db-*",
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb", "tsconfig*.json",
)
PROTECTED_FILE_GLOBS = (
    "*.config.*", ".eslintrc*", ".prettierrc*", "CLAUDE.md", "AGENTS.md", "next-env.d.ts", "*.d.ts",
    "wp-config*.php",
)
RAW_META = re.compile(r"[`\n]|\$\(|\$\{")
SIMPLE_BRACE_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
SEPARATORS = {"&&", ";", "||", "|", "&", "|&"}
SIMPLE_SEPARATORS = {"&&", ";"}
UNRESOLVABLE_CHARS = set("{}~$")  # 브레이스 확장·홈·변수 — 펼치지 않고 묻는다
GLOB_CHARS = set("*?[")
MAX_GLOB_MATCHES = 200
GIT_TIMEOUT = 3

# --- ask 사유의 `대상:` 표시용 (판정과 무관) ---
PLAIN_DELETE_NAMES = {"rm", "rmdir", "unlink", "trash", "shred", "srm"}  # 위치 인자가 곧 대상인 명령
VALUE_FLAGS = {"shred": {"-n", "-s", "--iterations", "--size", "--random-source"}}  # 다음 토큰을 값으로 먹는 옵션
MAX_DISPLAY_GLOB = 1000  # 표시용 글롭 펼침 상한
FIND_PATH_OPTS = {"-H", "-L", "-P"}
FIND_COND_MAX = 120


def matches_delete(text):
    return bool(DELETE_CMD.search(text)) or any(p.search(text) for p in OTHER_PATTERNS)


def find_delete(cmd):
    """문자열 전체 기준(보수적)으로 삭제로 보이는 첫 매치의 텍스트. 없으면 None."""
    for pattern in (DELETE_CMD, *OTHER_PATTERNS):
        m = pattern.search(cmd)
        if m:
            return m.group(0).strip(" ;&|(`'\"$/") or m.group(0)
    return None


def build_reason(matched, target, description):
    parts = [f"삭제 명령으로 보여 확인을 요청합니다 (감지: {matched})", f"대상: {target}"]
    if isinstance(description, str) and description.strip():
        parts.append(f"설명: {description.strip()}")
    else:
        parts.append("설명 없음")
    parts.append("~/.claude/hooks/ask-before-delete.py")
    return "\n  ".join(parts)  # 첫 줄 아래로 항목마다 줄바꿈 + 들여쓰기


def split_segments(cmd):
    """(구간 목록, 단순 여부, 이음 목록). 서브셸·heredoc·`$(…)` 등 쪼갤 수 없으면 None.

    단순 = `&&`·`;`로만 이었고 파이프·리다이렉트·백그라운드가 없다. 단순하지 않은 명령은 자동 허용하지 않는다.
    이음 목록[i] = 구간 i 앞의 구분자(첫 구간은 None). 사이에 빈 구간이 끼면 `&&`만 이어졌을 때만 `&&`다.
    """
    if RAW_META.search(cmd):
        return None
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return None
    segments, joins, current, simple = [], [], [], True
    join, pending = None, None  # join: 지금 구간 앞의 구분자, pending: 빈 구간을 건너며 모은 구분자

    def flush():
        if current:
            segments.append(current)
            joins.append(join)

    for tok in tokens:
        if tok in SEPARATORS:
            flush()
            if current or not segments:
                pending = tok
            else:  # 빈 구간(`a && ; b` 등) — 모두 `&&`일 때만 `&&`로 본다
                pending = "&&" if pending == "&&" and tok == "&&" else tok
            join, current = pending, []
            simple = simple and tok in SIMPLE_SEPARATORS
        elif tok and set(tok) <= set("();<>|&"):
            if "(" in tok or ")" in tok:
                return None
            simple = False  # 리다이렉트 등: 토큰 자체는 버린다
        elif "(" in tok or ")" in tok:
            return None
        else:
            current.append(tok)
    flush()
    if joins:
        joins[0] = None
    return segments, simple, joins


def delete_label(seg):
    """이 구간이 실제로 삭제를 실행하면 사유 라벨을, 아니면 None."""
    name = os.path.basename(seg[0])
    args = seg[1:]
    if name in DELETE_NAMES:
        return name
    for tok in args:  # find -delete, git rm, docker rm, xargs rm 처럼 토큰 자체가 삭제 명령인 경우
        if tok in DELETE_NAMES or tok == "-delete":
            return tok
    if name == "git" and "clean" in args:
        return "git clean"
    if name == "mv" and any(".Trash" in t for t in args):
        return "mv → .Trash"
    if (name in WRAPPER_NAMES or name.startswith("python")) and matches_delete(" ".join(seg)):
        return f"{name} 안의 삭제"
    return None


def _resolve(raw, cwd):
    """rm 인자 하나를 실제 경로 목록으로. 판단할 수 없으면 None (→ 자동 허용하지 않는다)."""
    if UNRESOLVABLE_CHARS & set(raw):
        return None
    if os.path.isabs(raw):
        path = raw
    elif os.path.isabs(cwd or ""):
        path = os.path.join(cwd, raw)
    else:
        return None
    if GLOB_CHARS & set(raw):
        matches = glob.glob(path, recursive=True)
        if not matches or len(matches) > MAX_GLOB_MATCHES:
            return None
        return [os.path.realpath(m) for m in matches]
    return [os.path.realpath(path)]


def _fmt_size(n):
    if n < 1024:
        return f"{n}B"
    size = float(n)
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f}{unit}"


def _expand_home(raw):
    """표시 전용: 맨 앞의 `~`·`~/…`·`$HOME`·`${HOME}`만 홈 경로로 푼다. 그 밖의 토큰은 그대로."""
    if raw == "~" or raw.startswith("~/"):
        expanded = os.path.expanduser(raw)
        return raw if expanded.startswith("~") else expanded
    for prefix in ("${HOME}", "$HOME"):
        if raw.startswith(prefix) and raw[len(prefix):len(prefix) + 1] in ("", "/"):
            home = os.path.expanduser("~")
            return raw if home.startswith("~") else home + raw[len(prefix):]
    return raw


def _abs_display(raw, cwd):
    """실존 여부를 보지 않고 절대경로 문구만 만든다 (mv 목적지·find 탐색 경로용). 못 풀면 원문."""
    raw = _expand_home(raw)
    if (UNRESOLVABLE_CHARS | GLOB_CHARS) & set(raw):
        return raw
    if os.path.isabs(raw):
        return os.path.normpath(raw)
    if os.path.isabs(cwd or ""):
        return os.path.normpath(os.path.join(cwd, raw))
    return raw


def _describe_glob(raw, cwd, limit):
    """`*`·`?`·`[]` 글롭 토큰을 cwd 기준으로 펼쳐 개수와 앞부분 이름을 보여준다. 이름만 보고 lstat은 하지 않는다."""
    if os.path.isabs(raw):
        search = raw
    elif os.path.isabs(cwd or ""):
        search = os.path.join(glob.escape(cwd), raw)  # cwd 자체에 든 글롭 문자는 이스케이프
    else:
        return f"해석 불가 (cwd 불명 {raw})"
    shown = os.path.normpath(search if os.path.isabs(raw) else os.path.join(cwd, raw))
    try:
        matches = sorted(itertools.islice(glob.iglob(search), MAX_DISPLAY_GLOB + 1))
    except (OSError, ValueError):
        return f"{shown} (정보 조회 실패)"
    if not matches:
        return f"{shown} → 일치 없음"
    capped = len(matches) > MAX_DISPLAY_GLOB
    static = []  # 글롭 문자가 처음 나오기 전까지의 폴더 — 이름을 이 기준 상대 경로로 보여준다
    for part in search.split(os.sep):
        if GLOB_CHARS & set(part):
            break
        static.append(part)
    base = os.sep.join(static) or os.sep
    names = "; ".join(os.path.relpath(m, base) for m in matches[:limit])
    count = f"{MAX_DISPLAY_GLOB}개 이상" if capped else f"{len(matches)}개"
    if capped:
        names += " 외 다수"
    elif len(matches) > limit:
        names += f" 외 {len(matches) - limit}개"
    return f"{shown} → {count} ({names})"


def _describe_path(raw, cwd, limit=5, expand_glob=True):
    """삭제 대상 한 개의 표시 문구. 내용은 읽지 않고 lstat·직계 자식 수만 본다."""
    raw = _expand_home(raw)
    if UNRESOLVABLE_CHARS & set(raw) or "**" in raw:
        kind = "셸 확장" if set(raw) & set("~$") else "글롭"
        return f"해석 불가 ({kind} {raw})"
    if GLOB_CHARS & set(raw):
        return _describe_glob(raw, cwd, limit) if expand_glob else f"해석 불가 (글롭 {raw})"
    if os.path.isabs(raw):
        absolute = os.path.normpath(raw)
    elif os.path.isabs(cwd or ""):
        absolute = os.path.normpath(os.path.join(cwd, raw))
    else:
        return f"해석 불가 (cwd 불명 {raw})"
    path = absolute
    try:
        parent, base = os.path.split(absolute)
        path = os.path.join(os.path.realpath(parent), base)  # 마지막 구성요소는 따라가지 않는다(심볼릭 링크 감지)
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return f"{path} (심볼릭 링크 → {os.readlink(path)})"
        mtime = time.strftime("%m-%d", time.localtime(st.st_mtime))
        if stat.S_ISDIR(st.st_mode):
            with os.scandir(path) as it:
                count = sum(1 for _ in it)  # 재귀 없이 바로 아래 항목만 센다
            return f"{path} (폴더, 항목 {count}개, 수정 {mtime})"
        return f"{path} (파일, {_fmt_size(st.st_size)}, 수정 {mtime})"
    except (FileNotFoundError, NotADirectoryError):
        return f"{path} (없음)"
    except (OSError, ValueError):
        return f"{path} (정보 조회 실패)"


def _positional(args, value_flags=()):
    """옵션(`-…`)을 뺀 위치 인자. judge_rm()과 같은 규칙으로 `--` 이후는 모두 대상."""
    out, past_opts, skip = [], False, False
    for tok in args:
        if skip:
            skip = False
        elif not past_opts and tok == "--":
            past_opts = True
        elif not past_opts and tok in value_flags:
            skip = True
        elif past_opts or not tok.startswith("-"):
            out.append(tok)
    return out


def _describe_targets(targets, cwd, limit, expand_glob=True):
    if not targets:
        return "해석 불가 (대상 없음)"
    text = "; ".join(_describe_path(t, cwd, limit, expand_glob) for t in targets[:limit])
    if len(targets) > limit:
        text += f" 외 {len(targets) - limit}개"
    return text


def _describe_git_rm(args, cwd, limit):
    """`git rm` 뒤의 인자. git 경로 패턴은 셸 글롭과 의미가 달라(`*`가 `/`도 넘는다) 펼치지 않는다."""
    targets, cached, dry_run, past_opts = [], False, False, False
    for tok in args:
        if past_opts:
            targets.append(tok)
        elif tok == "--":
            past_opts = True
        elif tok.startswith("--pathspec-from-file"):
            return "해석 불가 (git pathspec 파일)"
        elif tok == "--cached":
            cached = True
        elif tok == "--dry-run":
            dry_run = True
        elif tok.startswith("-"):
            dry_run = dry_run or (not tok.startswith("--") and "n" in tok[1:])
        else:
            targets.append(tok)
    text = _describe_targets(targets, cwd, limit, expand_glob=False)
    if cached:
        text += " [--cached: 작업 폴더 파일은 그대로, 인덱스에서만 제거]"
    if dry_run:
        text += " [dry-run: 실제 삭제 안 함]"
    return text


def _describe_mv_trash(args, cwd, limit):
    """`mv … ~/.Trash/` — 목적지(마지막 위치 인자 또는 `-t <dir>`)를 뺀 나머지가 대상."""
    dest, sources, past_opts, i = None, [], False, 0
    while i < len(args):
        tok, i = args[i], i + 1
        if past_opts:
            sources.append(tok)
        elif tok == "--":
            past_opts = True
        elif tok.startswith("--target-directory="):
            dest = tok.split("=", 1)[1]
        elif tok == "--target-directory" or (tok.startswith("-") and not tok.startswith("--") and tok.endswith("t")):
            if i < len(args):
                dest, i = args[i], i + 1
        elif not tok.startswith("-"):
            sources.append(tok)
    if dest is None and sources:
        dest = sources.pop()  # -t가 없으면 마지막 위치 인자가 목적지
    if dest is None or not sources:
        return "해석 불가 (대상 없음)"
    return f"{_describe_targets(sources, cwd, limit)} → {_abs_display(dest, cwd)}"


def _describe_find(args, cwd):
    """`find <경로…> <조건…> -delete` — 실행하지 않고 탐색 경로와 조건만 보여준다."""
    i = 0
    while i < len(args) and args[i] in FIND_PATH_OPTS:
        i += 1
    roots = []
    while i < len(args) and not args[i].startswith(("-", "(", "!")):
        roots.append(args[i])
        i += 1
    where = " ".join(_abs_display(r, cwd) for r in roots) if roots else _abs_display(".", cwd)
    conds = " ".join(shlex.quote(t) for t in args[i:] if t != "-delete")
    if not conds:
        cond_text = "조건 없음 — 탐색 경로 하위 전부"
    else:
        cond_text = f"조건 {conds[:FIND_COND_MAX]}" + ("…" if len(conds) > FIND_COND_MAX else "")
    return f"find 탐색 {where} · {cond_text} (일치 파일은 실행해야 확정)"


def describe_target(seg, label, cwd, limit=5):
    """ask 사유의 `대상:` 문구. 대상을 확정할 수 없으면 `해석 불가 (이유)`."""
    name = os.path.basename(seg[0])
    args = seg[1:]
    if name in PLAIN_DELETE_NAMES:
        return _describe_targets(_positional(args, VALUE_FLAGS.get(name, ())), cwd, limit)
    if name == "git" and label == "rm":
        if args and args[0].startswith("-"):
            return "해석 불가 (git 전역 옵션)"
        if args and args[0] == "rm":
            return _describe_git_rm(args[1:], cwd, limit)
    elif name == "mv" and label == "mv → .Trash":
        return _describe_mv_trash(args, cwd, limit)
    elif name == "find" and label == "-delete":
        return _describe_find(args, cwd)
    reason = label if label == name or label.startswith(name) else f"{name} {label}"
    return f"해석 불가 ({reason})"


def _inside_project(real, cwd):
    root = os.path.realpath(cwd)
    return root != os.sep and real != root and os.path.commonpath([root, real]) == root


def _matches(name, globs):
    return any(fnmatch.fnmatch(name, g) for g in globs)


def _git(real, *args):
    """real이 속한 저장소에서 git 실행. 실패·타임아웃이면 None."""
    where = real if os.path.isdir(real) else os.path.dirname(real)
    try:
        proc = subprocess.run(
            ["git", "-C", where, *args, "--", real],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc if proc.returncode == 0 else None


def _git_recoverable(real):
    """커밋돼 있고, 수정·스테이징·미추적·ignore된 파일이 하나도 없으면 True (git checkout으로 복구 가능)."""
    tracked = _git(real, "ls-files")
    if tracked is None or not tracked.stdout.strip():
        return False
    status = _git(real, "status", "--porcelain", "--ignored", "--untracked-files=all")
    return status is not None and not status.stdout.strip()


def _git_ignored(real):
    return _git(real, "check-ignore", "-q") is not None


def _has_socket(top):
    """폴더 두 단계 안에 소켓·FIFO가 있으면 True(실행 중인 프로그램의 통신 파일). 읽을 수 없으면 True."""
    stack, seen = [(top, 0)], 0
    while stack:
        path, depth = stack.pop()
        try:
            entries = list(os.scandir(path))
        except OSError:
            return True
        for e in entries:
            seen += 1
            if seen > TMP_SOCKET_SCAN_LIMIT:
                return False
            try:
                mode = e.stat(follow_symlinks=False).st_mode
            except OSError:
                continue
            if stat.S_ISSOCK(mode) or stat.S_ISFIFO(mode):
                return True
            if depth < 1 and stat.S_ISDIR(mode):
                stack.append((e.path, depth + 1))
    return False


def _tmp_ok(real):
    """/tmp(= /private/tmp) 아래의 지워도 되는 임시 파일·폴더면 True.

    묻는 것: /tmp 자체, 실행 중인 프로그램의 소켓·잠금 폴더(TMP_RUNTIME_GLOBS)와 그 안,
    Claude 세션 임시 폴더의 뿌리(claude-<uid>)와 프로젝트별 폴더, 소켓·FIFO, 내 소유가 아닌 것, 소켓이 든 폴더.
    """
    root = next((r for r in TMP_ROOTS if real.startswith(r + os.sep)), None)
    if root is None:
        return False
    rel = real[len(root) + 1:].split(os.sep)
    if fnmatch.fnmatch(rel[0], TMP_SESSION_ROOT_GLOB):
        if len(rel) <= 2:
            return False
    elif _matches(rel[0], TMP_RUNTIME_GLOBS):
        return False
    try:
        st = os.lstat(real)
    except FileNotFoundError:
        return True  # 없는 경로 — rm -f 는 아무것도 지우지 않는다
    except OSError:
        return False
    if stat.S_ISSOCK(st.st_mode) or stat.S_ISFIFO(st.st_mode) or st.st_uid != os.getuid():
        return False
    if stat.S_ISDIR(st.st_mode) and _has_socket(real):
        return False
    return True


def _in_orchestrator(real):
    """`.orchestrator/` 폴더 안(그 폴더 자체가 아닌 하위)의 파일·폴더면 True — 종류·이름과 무관하게 자동 허용(2026-11-11 사용자 결정)."""
    parts = real.split(os.sep)
    return any(p in SAFE_DIR_NAMES for p in parts[:-1])


def _orch_raw_ok(raw):
    """해석할 수 없는 인자(변수·`~`·글롭 실패)라도 글자로 `.orchestrator/<하위>`를 가리키면 True.

    `..`가 끼면 밖으로 나갈 수 있어 False. 변수가 비어도 `/.orchestrator/…`가 되어 밖을 지우지 않는다.
    """
    comps = [c for c in raw.split("/") if c not in ("", ".")]
    if ".." in comps or any(" " in c for c in comps):
        return False
    return any(c in SAFE_DIR_NAMES for c in comps[:-1])


def _is_safe_file(real, cwd):
    parts = set(real.split(os.sep))
    name = os.path.basename(real)
    if _in_orchestrator(real):
        return True
    if parts & (PROTECTED_DIR_NAMES | FILE_PROTECTED_DIR_NAMES) or _matches(name, NEVER_FILE_GLOBS):
        return False
    if _tmp_ok(real) or parts & SAFE_DIR_NAMES:
        return True
    if _matches(name, PROTECTED_FILE_GLOBS) or not _inside_project(real, cwd):
        return False
    if _matches(name, JUNK_GLOBS) or os.path.splitext(name)[1] in CODE_EXT:
        return True
    return _git_recoverable(real)


def _is_safe_dir(real, cwd):
    parts = set(real.split(os.sep))
    if _in_orchestrator(real):
        return True
    if parts & PROTECTED_DIR_NAMES:
        return False
    if _tmp_ok(real) or parts & SAFE_DIR_NAMES:
        return True
    if not _inside_project(real, cwd):
        return False
    if os.path.isfile(real) or os.path.islink(real):  # rm -rf <파일> — 파일 기준으로 판정
        return _is_safe_file(real, cwd)
    rel = os.path.relpath(real, os.path.realpath(cwd))
    if set(rel.split(os.sep)) & BUILD_DIRS:
        return True
    if os.path.basename(real) in IGNORED_OK_DIRS and _git_ignored(real):
        return True
    return _git_recoverable(real)


def _all_safe(raw_targets, cwd, check):
    for raw in raw_targets:
        paths = _resolve(raw, cwd)
        if paths is None:
            if _orch_raw_ok(raw):
                continue
            return False
        if not all(check(p, cwd) for p in paths):
            return False
    return True


def _rel_under_ok(raw):
    """`cd <.orchestrator 하위>` 뒤의 상대 경로가 그 폴더 밖으로 나갈 수 없으면 True.

    절대 경로·`~`·변수·`$(…)`·브레이스 확장(`{/,x}`)·`..`는 밖을 가리킬 수 있어 False. `.`만 있으면(폴더 자체) False.
    """
    if not raw or raw.startswith(("/", "~", "-")) or set(raw) & set("$`{}\\ "):
        return False
    comps = [c for c in raw.split("/") if c not in ("", ".")]
    return bool(comps) and ".." not in comps


def _orch_cd(seg, base):
    """`cd` 구간이 옮겨 가는 곳이 글자로 `.orchestrator/` 안(그 폴더 자체 포함)이면 그 경로, 아니면 None."""
    args = [a for a in seg[1:] if a not in ("-P", "-L", "--")]
    if seg[0] != "cd" or len(args) != 1:
        return None  # pushd·popd·`cd`(홈)·`cd -`·옵션 섞인 형태는 위치를 믿지 않는다
    d = args[0]
    if _orch_raw_ok(d.rstrip("/") + "/x") or (base is not None and _rel_under_ok(d)):
        return d
    return None


def _orch_only(seg, base=None):
    """이 삭제 구간의 대상이 전부 `.orchestrator/<하위>`이면 True — cd·파이프가 끼어도 허용하는 근거.

    대상 글자에 `.orchestrator/<하위>`가 있거나, base(`&&`로만 이어진 앞의 `cd <.orchestrator 하위>`)가 있고
    대상이 그 아래의 상대 경로(_rel_under_ok)면 하위로 본다.
    """
    def ok(raw):
        return _orch_raw_ok(raw) or (base is not None and _rel_under_ok(raw))

    name = os.path.basename(seg[0])
    args = seg[1:]
    if name == "find":
        roots, i = [], 0
        while i < len(args) and args[i] in FIND_PATH_OPTS:
            i += 1
        while i < len(args) and not args[i].startswith(("-", "(", "!")):
            roots.append(args[i])
            i += 1
        return bool(roots) and all(ok(r.rstrip("/") + "/x") for r in roots)
    if name == "git" and args[:1] == ["rm"]:
        args = args[1:]
    elif name not in PLAIN_DELETE_NAMES:
        return False
    targets = [t for t in args if not t.startswith("-")]
    return bool(targets) and all(ok(t) for t in targets)


def _orch_chain_ok(segments, joins):
    """삭제 구간이 하나 이상이고 전부 _orch_only면 True.

    `cd <.orchestrator 하위>`의 위치는 그 뒤가 `&&`로만 이어질 때만 믿는다 — `;`·`||`·`|`·`&`가 끼면
    cd가 실패하거나 다른 셸에서 돌아도 삭제가 원래 cwd에서 실행될 수 있다.
    """
    base, found = None, False
    for seg, join in zip(segments, joins):
        if join is not None and join != "&&":
            base = None
        if seg[0] in ("cd", "pushd", "popd"):
            base = _orch_cd(seg, base)
        elif delete_label(seg):
            if not _orch_only(seg, base):
                return False
            found = True
    return found


def judge_rm(tokens, cwd):
    """`rm …` 한 구간의 판정: "allow" | "deny" | "ask"."""
    recursive, targets, past_opts = False, [], False
    for tok in tokens[1:]:
        if not past_opts and tok == "--":
            past_opts = True
        elif not past_opts and tok.startswith("-"):
            if tok.startswith("--") or not set(tok[1:]) <= set("fivrR"):
                return "ask"
            recursive = recursive or bool(set(tok[1:]) & set("rR"))
        else:
            targets.append(tok)
    if not targets:
        return "ask"
    if recursive:
        return "allow" if _all_safe(targets, cwd, _is_safe_dir) else "deny"
    return "allow" if _all_safe(targets, cwd, _is_safe_file) else "ask"


GIT_RM_PATHSPEC_CHARS = set("*?[:")  # git 글롭·pathspec 매직 — 셸 글롭과 뜻이 달라 펼치지 않고 묻는다


def judge_git_rm(tokens, cwd):
    """`git rm …` 한 구간의 판정: "allow" | "ask".

    `rm`과 같은 기준(프로젝트 안, 커밋돼 있고 수정 중이 아님 등 — _is_safe_file/_is_safe_dir)으로 자동 허용한다.
    git rm은 커밋 안 한 수정이 있는 파일을 스스로 거부하므로 같은 대상이면 rm보다 안전하다.
    옵션은 -q·-r(--quiet·-r 묶음)·--만 받는다. -f(강제)·--cached·-n 등 그 밖은 묻는다.
    git 전역 옵션(`git -C … rm`)처럼 `git` 바로 뒤가 `rm`이 아니면 묻는다.
    """
    if len(tokens) < 2 or tokens[1] != "rm":
        return "ask"
    recursive, targets, past_opts = False, [], False
    for tok in tokens[2:]:
        if not past_opts and tok == "--":
            past_opts = True
        elif not past_opts and tok == "--quiet":
            continue
        elif not past_opts and tok.startswith("-"):
            if tok.startswith("--") or not set(tok[1:]) <= set("qr"):
                return "ask"
            recursive = recursive or "r" in tok[1:]
        else:
            if GIT_RM_PATHSPEC_CHARS & set(tok):
                return "ask"
            targets.append(tok)
    if not targets:
        return "ask"
    for raw in targets:
        paths = _resolve(raw, cwd)
        if paths is None:
            return "ask"
        for real in paths:
            if os.path.isdir(real) and not os.path.islink(real):
                if not recursive or not _is_safe_dir(real, cwd):
                    return "ask"
            elif not _is_safe_file(real, cwd):
                return "ask"
    return "allow"


def judge_rmdir(tokens, cwd):
    """`rmdir …` 한 구간의 판정: "allow" | "ask".

    rmdir은 빈 폴더만 지운다(비어 있지 않으면 스스로 실패하고 아무것도 지우지 않는다).
    그래서 대상이 AI 산출물·임시 경로(1) 또는 프로젝트(cwd) 안의 실제 폴더이고 보호 디렉터리가 아니면 허용한다.
    옵션은 -v·--만 받는다. -p(빈 부모까지 거슬러 지움) 등 그 밖은 묻는다.
    """
    targets, past_opts = [], False
    for tok in tokens[1:]:
        if not past_opts and tok == "--":
            past_opts = True
        elif not past_opts and tok.startswith("-"):
            if tok not in ("-v", "--verbose"):
                return "ask"
        else:
            targets.append(tok)
    if not targets:
        return "ask"
    for raw in targets:
        paths = _resolve(raw, cwd)
        if paths is None:
            return "ask"
        for real in paths:
            parts = set(real.split(os.sep))
            if not os.path.isdir(real) or parts & PROTECTED_DIR_NAMES:
                return "ask"
            if not (_tmp_ok(real) or parts & SAFE_DIR_NAMES or _inside_project(real, cwd)):
                return "ask"
    return "allow"


def judge(segments, simple, cwd, joins):
    if _orch_chain_ok(segments, joins):
        return "allow"  # 대상이 전부 .orchestrator/ 하위 — cd·파이프·변수와 무관하게 묻지 않는다(2026-11-11 사용자 결정)
    verdicts, cd_seen = [], False
    for seg in segments:
        if seg[0] == "rm":
            verdicts.append(judge_rm(seg, cwd))
        elif seg[0] == "rmdir":
            verdicts.append(judge_rmdir(seg, cwd))
        elif seg[0] == "git" and len(seg) > 1 and seg[1] == "rm":
            verdicts.append(judge_git_rm(seg, cwd))
        elif seg[0] in ("cd", "pushd", "popd"):
            cd_seen = True
        elif delete_label(seg):
            verdicts.append("ask")
    if "deny" in verdicts:
        return "deny"
    if cd_seen or not simple or not verdicts or "ask" in verdicts:
        return "ask"  # cd 뒤의 상대경로, 파이프·리다이렉트가 낀 명령은 신뢰하지 않는다
    return "allow"


def emit(decision, reason):
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        },
        sys.stdout,
        ensure_ascii=False,
    )


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if data.get("tool_name") != "Bash":
        return
    tool_input = data.get("tool_input") or {}
    cmd = tool_input.get("command")
    if not isinstance(cmd, str):
        return
    description = tool_input.get("description")

    parsed = split_segments(cmd)
    if parsed is None and SIMPLE_BRACE_VAR.search(cmd):
        # `${S}` 같은 단순 변수 참조만 있으면 `$S`로 바꿔 다시 쪼갠다(대상은 여전히 해석 불가 — .orchestrator 글자 규칙으로만 허용)
        parsed = split_segments(SIMPLE_BRACE_VAR.sub(lambda m: "$" + m.group(1), cmd))
    if parsed is None:  # 쪼갤 수 없는 형태 — 문자열 전체를 보수적으로 훑는다
        matched = find_delete(cmd)
        if matched is not None:
            emit("ask", build_reason(matched, "해석 불가 (명령 형태가 복잡함)", description))
        return

    segments, simple, joins = parsed
    hits = [(seg, lbl) for seg, lbl in ((seg, delete_label(seg)) for seg in segments) if lbl]
    if not hits:
        return
    cwd = data.get("cwd")
    verdict = judge(segments, simple, cwd, joins)
    if verdict == "allow":
        emit(
            "allow",
            "코드·쓰레기 파일, 산출물 폴더, AI 산출물, git으로 복구 가능한 파일 삭제 — 자동 허용 "
            "(~/.claude/hooks/ask-before-delete.py)",
        )
    elif verdict == "deny":
        emit(
            "deny",
            "재귀 삭제(rm -r/-R/-rf/-fr)는 산출물 폴더나 git으로 복구 가능한 폴더(커밋돼 있고 수정·미추적 파일 없음) "
            "외에는 차단됩니다. 폴더는 mv로 ~/.Trash에 옮기세요 (~/.claude/hooks/ask-before-delete.py)",
        )
    else:
        seg, label = hits[0]
        emit("ask", build_reason(label, describe_target(seg, label, cwd), description))


if __name__ == "__main__":
    main()
