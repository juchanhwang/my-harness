#!/usr/bin/env python3
"""PreToolUse 훅 — 파일을 지우는 Bash 명령을 판정한다.

파일 삭제가 아니어도 DB 삭제(DROP·TRUNCATE·dropdb·초기화 명령), WHERE 없는 DELETE·UPDATE, Docker 볼륨 삭제, 외부 서비스 삭제
(gh·클라우드·kubectl·terraform·git push --force), 디스크·키체인·crontab 삭제, 임시 폴더 밖의 rsync --delete, 비밀값·키·DB 파일을 옮기거나 덮어쓰는 명령은
반드시 묻는다(danger_label, 2026-12-31 사용자 결정).

git reset --hard·worktree remove --force·브랜치 삭제는 자주 써서 묻지 않기로 했다(같은 날 사용자 결정).

원칙: 위험한 것(비밀값·키·DB·lock·.git·Claude 설정)과 되돌릴 수 없는 삭제만 사용자에게 묻는다(2026-12-31 사용자 결정).

판정은 네 가지다.
  allow — 안전하다고 확신하는 삭제만 묻지 않고 통과시킨다 (아래 「자동 허용 범위」).
  (출력 없음) — 삭제가 없거나, 삭제는 안전한데 여러 줄·heredoc·`$(…)`·cd·파이프가 섞였다. 훅은 묻지 않고 auto 모드의
          자동 판정에 맡긴다. allow로 답하면 함께 묶인 다른 명령까지 자동 판정을 건너뛸 수 있어서다(2026-12-31).
  deny  — 자동 허용 범위 밖의 `rm`은 묻지 않고 차단하며 휴지통으로 옮기라고 Claude에게 알려 준다.
          위험한 파일의 `rm`과 휴지통 비우기는 차단하지 않고 묻는다(_rm_fallback).
          휴지통에 같은 이름이 이미 있는 `mv … ~/.Trash`도 차단한다(덮어쓰면 먼저 옮긴 것을 잃는다).
  ask   — 그 밖에 삭제로 보이는 명령은 사용자에게 묻는다.

삭제 여부는 명령을 parse()로 쪼개 "실제로 실행되는 명령"을 보고 판단한다. 따옴표 안의 글자, 주석, 문서로 쓰이는 heredoc 본문은
삭제로 보지 않는다. `$(…)`·백틱·서브셸 안의 명령은 꺼내서 따로 판정한다. 셸이 받는 heredoc·`bash -c`·`xargs`는 글자까지 훑고,
바로 실행하는 python·node 코드는 삭제 함수(os.remove·rmSync 등)가 있거나 셸 실행과 rm이 같이 있을 때만 삭제로 본다.
파일로 쓰기만 하는 스크립트는 묻지 않는다(Write 도구로 쓰면 어차피 묻지 않는다). 셸 스크립트를 쓰고 같은 명령에서 실행하면 묻는다.
쪼갤 수 없는 형태(`$'…'`, 닫히지 않은 따옴표 등)는 문자열 전체를 훑어 보수적으로 ask 한다.
`docker rm`은 컨테이너만 지우므로 삭제로 보지 않는다. 볼륨까지 지우는 `-v`와 `$(…)`로 고른 대상은 묻는다(2026-12-31 사용자 결정).

rm·rmdir·unlink·mv → .Trash·find -delete는 settings.json permissions.ask에 두지 않는다 — 훅의 allow가 settings의 ask 규칙을 이기지 못해,
여기서 허용한 삭제도 다시 묻기 때문이다(2026-11-12, mv는 2026-12-31 사용자 결정). 그래서 이 명령들은 훅이 유일한 판정이고,
판정 중 오류가 나면 삭제·위험 명령으로 보이는 글자가 있을 때 묻는다(main의 예외 처리). 나머지 삭제 명령(shred·trash·git clean)은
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
CODE_PATTERNS = [*OTHER_PATTERNS[3:], re.compile(r"\brmtree\(|\.rmdir\(|\bfsp?\.rm\(")]  # python·node 코드 안의 삭제
SHELL_OUT = re.compile(r"\b(?:subprocess|os\.system|os\.popen|pty\.spawn|child_process|execSync|execFileSync|spawnSync|execa)\b")

# --- 실제 실행되는 명령 기준의 삭제 판별 ---
DELETE_NAMES = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "rimraf"}
WRAPPER_NAMES = {
    "bash", "sh", "zsh", "dash", "ksh", "eval", "exec", "xargs", "sudo", "env", "nohup", "time", "command",
    "node", "deno", "bun", "ruby", "perl", "php", "osascript",
}
SHELL_NAMES = {"bash", "sh", "zsh", "dash", "ksh"}
TEXT_ONLY_NAMES = {"grep", "egrep", "fgrep", "rg", "echo", "printf", "which", "type"}  # 인자의 rm은 글자일 뿐이다
CONTROL_WORDS = {
    "if", "then", "elif", "else", "fi", "for", "while", "until", "do", "done", "case", "esac", "select", "function",
    "{", "}", "!",
}
STRIP_WORDS = {"if", "then", "elif", "else", "while", "until", "do", "{", "!"}  # 바로 뒤에 명령이 오는 말
REASSIGN_WORDS = {"read", "unset", "eval", "source", ".", "mapfile", "readarray", "getopts"}  # 변수를 몰래 바꿀 수 있는 명령

# --- 자동 허용 범위 ---
# 0) .orchestrator/ 하위는 이름·종류(.env·lock 등 포함)와 무관하게 허용한다. 대상이 전부 글자로 `.orchestrator/<하위>`면
#    변수(`$X`·`${X}`)·`~`·cd·파이프가 끼어도 허용한다(`..`가 끼면 제외). find의 탐색 경로도 같다(2026-11-11 사용자 결정)
#    `cd <.orchestrator 하위> && … && rm out`처럼 `&&`로만 이어진 cd 뒤의 상대 경로(`/`·`~`·`$`·`{}`·`..` 없음)도
#    그 아래로 보고 허용한다(2026-11-18 사용자 결정, _orch_chain_ok). `$(…)`가 든 대상은 묻는다
#    단 `.orchestrator/wt*`(worktree)는 이 예외가 아니다. 프로젝트 안의 파일로 보고 2)~5)로 판정한다. `.orchestrator` 자체와
#    `.orchestrator/*`처럼 worktree가 섞일 수 있는 대상도 마찬가지다(2026-12-31 사용자 결정)
# 1) AI 산출물(.orchestrator/)과 /tmp(= /private/tmp) 하위 — 파일·폴더 모두, 확장자 무관(_tmp_ok)
#    단 /tmp에서 실행 중인 프로그램의 소켓·잠금(TMP_RUNTIME_GLOBS·소켓·FIFO), 내 소유가 아닌 것,
#    Claude 세션 임시 폴더의 뿌리(claude-<uid>)와 프로젝트별 폴더는 자동 허용하지 않는다
# 2) 프로젝트(cwd) 안의 일반 코드 파일(CODE_EXT)과 쓰레기 파일(JUNK_GLOBS) — git 추적 여부 무관
# 3) 프로젝트(cwd) 안의 재생성 가능한 산출물 폴더(BUILD_DIRS) — 재귀 삭제 허용
# 4) 프로젝트(cwd) 안에서 git에 커밋돼 있고 수정 중이 아닌 파일·폴더 — `git checkout`으로 되살릴 수 있다
#    (폴더는 안에 추적되지 않은·ignore된·수정 중인 파일이 하나도 없어야 한다)
# 5) IGNORED_OK_DIRS(build, out, .venv, venv, vendor) — 폴더가 통째로 gitignore돼 있으면 산출물로 본다
# 6) `git rm`(옵션 -q·-r·--만, 글롭·pathspec 매직 없이) — 보호 파일이 아니면 허용한다(judge_git_rm)
#    git rm은 커밋 안 한 수정이 있는 파일을 스스로 거부하므로 같은 대상이면 rm보다 안전하다. -f·--cached 등은 묻는다
# 6-1) `mv … ~/.Trash/` — 되돌릴 수 있으므로 git 조건 없이 허용한다(_trash_source_ok, 2026-12-31 사용자 결정)
#    홈 바로 아래 항목, 숨김 폴더·Library, Claude 설정·훅, .git, NEVER_FILE_GLOBS(폴더면 그 안의 비밀값·키·DB)는 묻는다
# 7) `rmdir` — 빈 폴더만 지우므로 어디서든 허용한다
# 8) `find … -delete` — 탐색 경로가 전부 1)의 임시 경로면 허용한다(judge_find)
# cd 뒤의 상대 경로는 `&&`로만 이어졌을 때 옮겨 간 폴더를 기준으로 판정하고, 그 밖에는 위치를 모르는 것으로 본다
# 같은 명령에서 한 번만, 조건 없이 대입한 변수(`S=/private/tmp/…`, `X=$(mktemp)`)는 값으로 바꿔 판정한다(_assigned)
# 단, NEVER_FILE_GLOBS(비밀값·키·로컬 DB·lock 파일)와 보호 디렉터리 안은 위 규칙과 무관하게 자동 허용하지 않는다.
# rm 인자의 글롭(`*.log`)은 실제 파일 목록으로 펼쳐 하나하나 판정한다.
SAFE_DIR_NAMES = {".orchestrator"}
WORKTREE_GLOB = "wt*"  # .orchestrator/wt*/ — 실제 코드가 든 worktree라 예외에서 뺀다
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
IGNORED_OK_DIRS = {"build", "out", ".venv", "venv", "vendor"}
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
SECRET_ENTRY_GLOBS = (  # 폴더째 휴지통으로 옮길 때 안에 있으면 묻는 것 — NEVER_FILE_GLOBS에서 lock·설정 파일을 뺀 나머지
    *(g for g in NEVER_FILE_GLOBS if not g.endswith((".json", ".yaml", ".lock", ".lockb"))), ".git",
)
TRASH_SCAN_LIMIT = 20000
DB_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3", "mongosh", "mongo", "redis-cli", "cockroach", "duckdb"}
DB_DESTROY = re.compile(r"(?i)\bdrop\s+(?:database|schema|table|owned)\b|\btruncate\b|\bdropDatabase\b|\bflush(?:all|db)\b")
DB_RESET = re.compile(r"\bmigrate(?::|\s+)(?:reset|fresh)\b|\bdb:(?:reset|drop|wipe)\b|\bschema:drop\b|--force-reset\b|--accept-data-loss\b|\bdrizzle-kit\s+push\b.*--force\b")
RUNNERS = {"npm", "pnpm", "yarn", "npx", "bunx", "bun", "prisma", "drizzle-kit", "typeorm", "php", "artisan", "rails", "rake", "make"}
REMOTE_TOOLS = {
    "gh", "git", "gcloud", "gsutil", "aws", "vercel", "supabase", "firebase", "kubectl", "terraform", "helm", "npm", "pnpm", "yarn",
}
SYSTEM_TOOLS = {"diskutil", "security", "crontab", "tmutil"}
VOLUME_DESTROY = re.compile(r"\bvolume\s+(?:rm|remove|prune)\b|\bsystem\s+prune\b.*--volumes\b|\bdown\b.*\s(?:-v|--volumes)(?:\s|$)")
DB_CLIENT_TEXT = re.compile(rf"\b(?:{'|'.join(sorted(DB_CLIENTS))})\b")
SQL_WRITE = re.compile(r"(?i)\bdelete\s+from\s+\S|\bupdate\s+\S+\s+set\b")
REMOTE_DESTROY = re.compile(
    r"\bgh\s+(?:repo|release|secret|variable|gist|issue|project|cache)\s+delete\b|\bgh\s+api\b.*(?:-X|--method)[ =]?DELETE\b"
    r"|\bgcloud\b.*\sdelete\b|\b(?:gsutil|gcloud\s+storage)\b.*\s(?:rm|rb)\b|\baws\b.*\s(?:rm|rb|delete-\S+|terminate-\S+)(?:\s|$)"
    r"|\bvercel\s+(?:\S+\s+)?(?:rm|remove)\b|\bsupabase\b.*\s(?:delete|reset)\b|\bfirebase\b.*(?::delete|:disable)\b"
    r"|\bkubectl\b.*\sdelete\b|\bterraform\b.*\sdestroy\b|\bterraform\s+apply\b.*-destroy\b|\bhelm\s+(?:uninstall|delete)\b"
    r"|\b(?:npm|pnpm|yarn)\s+unpublish\b|\bgit\b[^\n;&|]*\spush\b[^\n;&|]*\s(?:--force(?=\s|$)|--mirror\b|-[a-z]*f[a-z]*(?=\s|$)|\+\S)"
)
SYSTEM_DESTROY = re.compile(
    r"\bdiskutil\s+(?:\S*erase\S*|partitionDisk|apfs\s+delete\S*)|\bsecurity\s+delete-\S+|\bcrontab\s+(?:-u\s+\S+\s+)?-r\b|\btmutil\s+delete\S*"
)
DANGER_TEXT = re.compile(rf"{REMOTE_DESTROY.pattern}|{SYSTEM_DESTROY.pattern}|\bdropdb\b|{VOLUME_DESTROY.pattern}|{DB_RESET.pattern}|(?i:\bdrop\s+(?:database|schema|table)\b)")
VAR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
VAR_REF = re.compile(r"\$\x00(\w+)\x00|\$([A-Za-z_]\w*)")  # parse()는 `${X}`를 `$\\0X\\0`으로 적는다
ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(\+?)=(.*)", re.S)
SUB_MARK = re.compile(r"\$\(#(\d+)\)")  # parse()는 `$(…)`를 `$(#번호)`로 적고 안쪽 명령을 subs에 둔다
MKTEMP_PATH = "/private/tmp/.mktemp-result"  # `X=$(mktemp)`의 X를 판정할 때 쓰는 대역 경로
REDIRECT = re.compile(r"&>>?|<<<|<<-|<<|<>|<&|>>|>\||>&|<|>")
SEPARATOR = re.compile(r";;&|;;|;&|&&|\|\||\|&|[;&|]")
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


class Unparsable(Exception):
    """parse()가 다루지 않는 셸 문법."""


class Prog:
    """쪼갠 명령.

    segments[i] = 토큰 목록, joins[i] = 그 앞의 구분자(첫 구간은 None, 서브셸이 닫힌 뒤는 ")"),
    outs[i] = 출력 리다이렉트 대상, docs[i] = heredoc 본문, subs = 안쪽 명령(`$(…)`·백틱·`<(…)`)의 Prog,
    raws = 따옴표 없는 heredoc 본문처럼 셸이 다시 펼치는 글자,
    simple = 한 줄이고 `&&`·`;`로만 이었다, plain = 한 줄이고 `$(…)`·서브셸이 없다(파이프·리다이렉트는 있을 수 있다).
    """

    def __init__(self):
        self.segments, self.joins, self.outs, self.docs = [], [], [], []
        self.subs, self.raws, self.simple, self.plain = [], [], True, True


def _heredoc_bodies(cmd, i, pending, prog):
    """줄 시작(i)부터 heredoc 본문들을 차례로 읽고, 닫는 줄 다음 줄의 위치를 돌려준다."""
    for delim, quoted, dash, docs in pending:
        lines = []
        while True:
            if i >= len(cmd):
                raise Unparsable("닫히지 않은 heredoc")
            j = cmd.find("\n", i)
            j = len(cmd) if j < 0 else j
            line, i = cmd[i:j], j + 1
            if (line.lstrip("\t") if dash else line) == delim:
                break
            lines.append(line)
        body = "\n".join(lines)
        docs.append(body)
        if not quoted and ("$(" in body or "`" in body):
            prog.raws.append(body)
    return min(i, len(cmd))


def parse(cmd, i=0, closer=None):
    """(Prog, 끝난 위치). closer가 ")"면 짝이 맞는 `)` 다음에서 멈춘다. 해석하지 못하면 Unparsable."""
    prog, n = Prog(), len(cmd)
    seg, outs, docs = [], [], []
    word, quoted = None, False  # 모으는 중인 단어, 따옴표가 낀 단어인지
    redirect, join, pending, depth = None, None, [], 0

    def end_word():
        nonlocal word, quoted, redirect
        if word is None:
            return
        if redirect is None:
            seg.append(word)
        elif redirect in ("<<", "<<-"):
            pending.append((word, quoted, redirect == "<<-", docs))
        elif ">" in redirect:
            outs.append(word)
        word, quoted, redirect = None, False, None

    def end_segment(sep):
        nonlocal seg, outs, docs, join
        end_word()
        if seg or outs or any(p[3] is docs for p in pending):
            prog.segments.append(seg)
            prog.joins.append(join)
            prog.outs.append(outs)
            prog.docs.append(docs)
            seg, outs, docs, join = [], [], [], sep
        elif join != sep:  # 빈 구간(`a && ; b`, `a; (b)`) — 구분자가 섞이면 약한 쪽으로 본다
            join = ")" if ")" in (join, sep) else ";"

    def nested(text, start, end_char):
        inner, end = parse(text, start, end_char)
        prog.subs.append(inner)
        prog.simple = prog.plain = False
        return f"$(#{len(prog.subs) - 1})", end

    def dollar(i):
        if cmd.startswith("$((", i):
            j = cmd.find("))", i)
            if j < 0 or "$(" in cmd[i + 3:j] or "`" in cmd[i + 3:j]:
                raise Unparsable("산술식")
            return "$((…))", j + 2
        if cmd.startswith("$(", i):
            return nested(cmd, i + 2, ")")
        if cmd.startswith("${", i):
            j = cmd.find("}", i)
            body = cmd[i + 2:j]
            if j < 0 or "$(" in body or "`" in body or "${" in body or "\n" in body:
                raise Unparsable("변수 확장")
            return (f"$\x00{body}\x00" if VAR_NAME.fullmatch(body) else "${" + body + "}"), j + 1
        return "$", i + 1

    def backtick(i):
        j = i + 1
        while j < n and cmd[j] != "`":
            j += 2 if cmd[j] == "\\" else 1
        if j >= n:
            raise Unparsable("백틱")
        return nested(cmd[i + 1:j].replace("\\`", "`"), 0, None)[0], j + 1

    while i < n:
        c = cmd[i]
        if c == "\\":
            if cmd.startswith("\n", i + 1):
                i += 2
                continue
            word, quoted = (word or "") + cmd[i + 1:i + 2], True
            i += 2
        elif c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                raise Unparsable("작은따옴표")
            word, quoted, i = (word or "") + cmd[i + 1:j], True, j + 1
        elif c == '"':
            word, quoted, i = word or "", True, i + 1
            while not cmd.startswith('"', i):
                if i >= n:
                    raise Unparsable("큰따옴표")
                c = cmd[i]
                if c == "\\" and i + 1 < n:
                    follow = cmd[i + 1]
                    word += follow if follow in '"\\$`' else "" if follow == "\n" else c + follow
                    i += 2
                elif c in "$`":
                    text, i = dollar(i) if c == "$" else backtick(i)
                    word += text
                else:
                    word, i = word + c, i + 1
            i += 1
        elif c in "$`":
            if cmd.startswith("$'", i):
                raise Unparsable("ANSI-C 따옴표")
            if cmd.startswith('$"', i):
                i += 1
                continue
            text, i = dollar(i) if c == "$" else backtick(i)
            word = (word or "") + text
        elif c == "#" and word is None:
            j = cmd.find("\n", i)
            i = n if j < 0 else j
        elif c in " \t\r":
            end_word()
            i += 1
        elif c == "\n":
            end_word()
            if seg or outs or any(p[3] is docs for p in pending):  # `&&` 바로 뒤의 줄바꿈은 구분자가 아니다
                end_segment(";")
            if cmd[i:].strip():
                prog.simple = prog.plain = False
            i += 1
            if pending:
                i, pending = _heredoc_bodies(cmd, i, pending, prog), []
        elif c in "<>" and cmd.startswith("(", i + 1):
            text, i = nested(cmd, i + 2, ")")
            word = (word or "") + text
        elif c in "<>" or cmd.startswith("&>", i):
            if word is not None and word.isdigit() and not quoted:
                word = None  # `2>`의 2는 인자가 아니다
            end_word()
            redirect = REDIRECT.match(cmd, i).group(0)
            i += len(redirect)
            prog.simple = False
        elif c in ";&|":
            sep = SEPARATOR.match(cmd, i).group(0)
            i += len(sep)
            sep = ";" if sep.startswith(";") else sep
            end_segment(sep)
            prog.simple = prog.simple and sep in ("&&", ";")
        elif c == "(":
            end_segment(";")
            prog.simple = prog.plain = False
            depth, i = depth + 1, i + 1
        elif c == ")":
            if depth == 0 and closer == ")":
                end_segment(";")
                if pending:
                    raise Unparsable("heredoc")
                closer = None
                i += 1
                break
            end_segment(")")
            prog.simple = prog.plain = False
            depth, i = max(depth - 1, 0), i + 1
        else:
            word, i = (word or "") + c, i + 1
    if closer:
        raise Unparsable("닫는 괄호")
    end_segment(";")
    if pending:
        raise Unparsable("heredoc")
    if prog.joins:
        prog.joins[0] = None
    return prog, i


def code_deletes(text):
    """python·node 코드가 파일을 지우는지: 삭제 함수가 있거나, 셸을 실행하면서 삭제 명령이 있다."""
    return any(p.search(text) for p in CODE_PATTERNS) or bool(SHELL_OUT.search(text) and matches_delete(text))


def doc_label(seg, outs, body, later):
    """heredoc 본문이 이 명령에서 삭제를 실행하면 사유 라벨. later = 뒤에 나오는 토큰들의 파일 이름."""
    names = {os.path.basename(tok) for tok in seg}
    if names & (SHELL_NAMES | {"ssh", "eval", "xargs"}):
        return "셸 heredoc 안의 삭제" if matches_delete(body) else None
    if names & {"cat", "tee"}:  # 글이나 스크립트를 쓰기만 한다. 셸 스크립트를 이어서 실행하면 삭제로 본다
        written = {os.path.basename(o) for o in [*outs, *(seg[1:] if "tee" in names else [])]}
        is_shell = any(o.endswith((".sh", ".bash", ".zsh", ".command")) for o in written) or re.match(r"#!.*sh\b", body)
        runs = written & later or (SHELL_NAMES & later)
        return "셸 스크립트 안의 삭제" if runs and (is_shell or SHELL_NAMES & later) and matches_delete(body) else None
    return "스크립트 안의 삭제" if code_deletes(body) else None


def _runs(pattern, line, tool):
    """pattern이 다른 도구 이름(커밋 메시지 속 글자 등)이 아니라 tool 자신의 명령에 맞으면 True."""
    return any(m.group(0).split()[0] == tool for m in pattern.finditer(line))


def _sql_unbounded(text):
    """WHERE 없는 DELETE·UPDATE 문이 있으면 True."""
    for statement in text.split(";"):
        m = SQL_WRITE.search(statement)
        if m and not re.search(r"(?i)\bwhere\b", statement[m.end():]):
            return True
    return False


def _rsync_deletes(seg, cwd):
    """`rsync --delete`가 임시 폴더·AI 산출물 밖을 지울 수 있으면 True. 미리보기(-n)는 False."""
    flags = [a for a in seg[1:] if a.startswith("-")]
    if not any(a.startswith("--del") for a in flags):
        return False
    if "--dry-run" in flags or any("n" in a for a in flags if not a.startswith("--")):
        return False
    paths = _resolve(seg[-1], cwd)
    return paths is None or not all(_tmp_ok(p) or _in_orchestrator(p) for p in paths)


def danger_label(seg, outs, text, cwd):
    """파일 삭제 명령이 아니어도 되돌릴 수 없거나 건드리면 안 되는 것을 바꾸는 구간이면 사유 라벨.

    text = 이 구간이 입력으로 받는 글자(heredoc 본문, 파이프 앞 명령).
    """
    names = {os.path.basename(tok) for tok in seg}
    line = " ".join(seg)
    head = os.path.basename(seg[0]) if seg else ""
    if head in ("npx", "bunx", "env", "command", "exec", "time", "nohup") or ASSIGN.fullmatch(head):
        tool = next((os.path.basename(a) for a in seg[1:] if not a.startswith("-") and not ASSIGN.fullmatch(a)), "")
    else:
        tool = head
    if tool in REMOTE_TOOLS and _runs(REMOTE_DESTROY, line, tool) and (tool != "git" or "push" in seg):
        return "위험: 외부 서비스 삭제·강제 푸시"
    if tool in SYSTEM_TOOLS and _runs(SYSTEM_DESTROY, line, tool):
        return "위험: 시스템 삭제"
    if tool == "rsync" and _rsync_deletes(seg, cwd):
        return "위험: rsync --delete"
    if seg and head not in TEXT_ONLY_NAMES | {"git", "gh", "man", "brew"}:
        sql = line + "\n" + text
        if "dropdb" in names or (DB_CLIENT_TEXT.search(line) and DB_DESTROY.search(sql)):
            return "위험: DB 삭제"
        if DB_CLIENT_TEXT.search(line) and (_sql_unbounded(line) or _sql_unbounded(text)):
            return "위험: WHERE 없는 DB 변경"
        if names & RUNNERS and DB_RESET.search(line):
            return "위험: DB 초기화"
        if names & {"docker", "podman", "docker-compose"} and VOLUME_DESTROY.search(line):
            return "위험: Docker 볼륨 삭제"
        if names & (SHELL_NAMES | {"ssh", "eval"}) and DANGER_TEXT.search(line + "\n" + text):
            return "위험: DB·볼륨 삭제"
    touched = list(outs)
    if seg and seg[0] == "mv":
        touched += _positional(seg[1:])
    elif seg and seg[0] in ("cp", "tee", "truncate", "ln", "install"):
        args = _positional(seg[1:])
        touched += args if seg[0] in ("tee", "truncate") else args[-1:]
    for raw in touched:
        temp = raw.startswith(("/tmp/", "/private/tmp/")) or _orch_raw_ok(raw)
        if not temp and _matches(os.path.basename(raw), SECRET_ENTRY_GLOBS):
            return "위험: 비밀값·키·DB 파일 변경"
    return None


def _docker_label(args):
    """`docker rm`(컨테이너)이면 (True, 물어야 할 라벨 또는 None). 그 밖의 docker 명령은 (False, None)."""
    if "rm" not in args:
        return False, None
    i = args.index("rm")
    if not (i == 0 or args[:i] == ["container"] or (args[0] == "compose" and not {"exec", "run"} & set(args[:i]))):
        return False, None
    rest = args[i + 1:]
    if any(a == "--volumes" or (a.startswith("-") and not a.startswith("--") and "v" in a) for a in rest):
        return True, "docker rm -v"
    if any("$(" in a for a in rest):
        return True, "docker rm $(…)"
    return True, None


def delete_label(seg):
    """이 구간이 실제로 삭제를 실행하면 사유 라벨을, 아니면 None."""
    name = os.path.basename(seg[0])
    args = seg[1:]
    if name in DELETE_NAMES:
        return name
    if name in TEXT_ONLY_NAMES:
        return None
    if name in ("docker", "podman"):
        is_container_rm, label = _docker_label(args)
        if is_container_rm:
            return label
    for tok in args:  # find -delete, git rm, docker rm, xargs rm 처럼 토큰 자체가 삭제 명령인 경우
        if tok in DELETE_NAMES or tok == "-delete":
            return tok
    if name == "git" and "clean" in args:
        return "git clean"
    if name == "mv" and any(".Trash" in t for t in args):
        return "mv → .Trash"
    if name.startswith("python") or name in ("node", "deno", "bun"):
        return f"{name} 안의 삭제" if code_deletes(" ".join(args)) else None
    if name in WRAPPER_NAMES and matches_delete(" ".join(seg)):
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
    if label.startswith("위험"):
        return "위 명령의 대상을 확인하세요 (되돌릴 수 없거나 보호 대상)"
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
    if _orch_child(real.split(os.sep)) == "worktree":
        return True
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
        if len(rel) == 1 or (len(rel) == 2 and os.path.isdir(real)):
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
    return _orch_child(real.split(os.sep)) == "output"


def _orch_child(parts):
    """경로 조각에서 마지막 `.orchestrator` 바로 아래가 무엇인지: "output"(산출물) | "worktree" | None(그 하위가 아님)."""
    at = [i for i, p in enumerate(parts[:-1]) if p in SAFE_DIR_NAMES]
    if not at:
        return None
    return "worktree" if fnmatch.fnmatch(parts[at[-1] + 1], WORKTREE_GLOB) else "output"


def _orch_raw_ok(raw):
    """해석할 수 없는 인자(변수·`~`·글롭 실패)라도 글자로 `.orchestrator/<하위>`를 가리키면 True.

    `..`가 끼면 밖으로 나갈 수 있어 False. 변수가 비어도 `/.orchestrator/…`가 되어 밖을 지우지 않는다.
    """
    comps = [c for c in raw.split("/") if c not in ("", ".")]
    if "$(" in raw or "${" in raw or ("{" in raw and ".." in raw) or ".." in comps or any(" " in c for c in comps):
        return False
    at = [i for i, c in enumerate(comps[:-1]) if c in SAFE_DIR_NAMES]
    if not at or set(comps[at[-1] + 1]) & (GLOB_CHARS | UNRESOLVABLE_CHARS):
        return False  # `.orchestrator/*`·`.orchestrator/$X`는 worktree일 수 있다
    return _orch_child(comps) == "output"


def _is_safe_file(real, cwd):
    parts = set(real.split(os.sep))
    name = os.path.basename(real)
    if _in_orchestrator(real):
        return True
    if _matches(name, NEVER_FILE_GLOBS):
        return False
    if _tmp_ok(real):  # 임시 폴더의 사본이면 node_modules·config 안이어도 지울 수 있다
        return True
    if parts & (PROTECTED_DIR_NAMES | FILE_PROTECTED_DIR_NAMES):
        return False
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
    if _tmp_ok(real):
        return True
    if os.path.basename(real) in SAFE_DIR_NAMES:  # .orchestrator 통째 — worktree가 없을 때만
        return not glob.glob(os.path.join(glob.escape(real), WORKTREE_GLOB))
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
    if _orch_raw_ok(d.rstrip("/") + "/x"):
        return d
    if base is not None and _rel_under_ok(d) and _orch_raw_ok(f"{base}/{d}/x"):
        return f"{base}/{d}"
    return None


def _orch_only(seg, base=None):
    """이 삭제 구간의 대상이 전부 `.orchestrator/<하위>`이면 True — cd·파이프가 끼어도 허용하는 근거.

    대상 글자에 `.orchestrator/<하위>`가 있거나, base(`&&`로만 이어진 앞의 `cd <.orchestrator 하위>`)가 있고
    대상이 그 아래의 상대 경로(_rel_under_ok)면 하위로 본다.
    """
    def ok(raw):
        return _orch_raw_ok(raw) or (base is not None and _rel_under_ok(raw) and _orch_raw_ok(f"{base}/{raw}"))

    name = os.path.basename(seg[0])
    args = seg[1:]
    if name == "find":
        roots, i = [], 0
        while i < len(args) and args[i] in FIND_PATH_OPTS:
            i += 1
        while i < len(args) and not args[i].startswith(("-", "(", "!")):
            roots.append(args[i])
            i += 1
        return bool(roots) and all(ok(r.rstrip("/") + "/wt") for r in roots)  # .orchestrator 자체를 훑으면 worktree도 지운다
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
        if not seg:  # `> 파일`, `{`처럼 명령이 없는 구간
            continue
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
        return "allow" if _all_safe(targets, cwd, _is_safe_dir) else _rm_fallback(targets, cwd, True)
    return "allow" if _all_safe(targets, cwd, _is_safe_file) else _rm_fallback(targets, cwd, False)


def _rm_fallback(targets, cwd, recursive):
    """자동 허용 범위 밖의 rm: 휴지통으로 옮기면 되는 것은 "deny"(안내), 사용자가 정해야 하는 것은 "ask"."""
    trash = os.path.join(os.path.realpath(os.path.expanduser("~")), ".Trash")
    paths = []
    for raw in targets:
        found = _resolve(_expand_home(raw), cwd)
        if found is None:
            return "deny"  # 대상을 알 수 없다 — 글자 그대로의 경로로 다시 쓰게 한다
        paths += found
    if all(p.startswith(trash + os.sep) for p in paths):
        return "ask"  # 휴지통 비우기 — 되돌릴 수 없다
    if recursive:
        return "deny"
    return "deny" if all(_trash_source_ok(p) for p in paths) else "ask"


GIT_RM_PATHSPEC_CHARS = set("*?[:")  # git 글롭·pathspec 매직 — 셸 글롭과 뜻이 달라 펼치지 않고 묻는다


def judge_git_rm(tokens, cwd):
    """`git rm …` 한 구간의 판정: "allow" | "ask".

    -f가 없으면 git이 추적하지 않거나 수정 중인 파일을 스스로 거부하므로, 지운 것은 커밋에서 되살릴 수 있다.
    그래서 보호 파일(NEVER_FILE_GLOBS)이 아니면 허용한다.
    옵션은 -q·-r(--quiet·-r 묶음)·--만 받는다. --cached·-n은 파일을 지우지 않으므로 허용하고, -f(강제) 등 그 밖은 묻는다.
    git 전역 옵션(`git -C … rm`)처럼 `git` 바로 뒤가 `rm`이 아니면 묻는다.
    """
    if len(tokens) < 2 or tokens[1] != "rm":
        return "ask"
    targets, past_opts = [], False
    for tok in tokens[2:]:
        if not past_opts and tok == "--":
            past_opts = True
        elif not past_opts and tok == "--quiet":
            continue
        elif not past_opts and tok in ("--cached", "--dry-run", "-n"):
            return "allow"  # 작업 폴더의 파일은 그대로 남는다
        elif not past_opts and tok.startswith("-"):
            if tok.startswith("--") or not set(tok[1:]) <= set("qr"):
                return "ask"
        else:
            if GIT_RM_PATHSPEC_CHARS & set(tok):
                return "ask"
            targets.append(tok)
    if not targets:
        return "ask"
    for raw in targets:
        paths = _resolve(raw, cwd)
        if paths is None:
            known = raw.startswith("$cwd/") and not UNRESOLVABLE_CHARS & set(raw[1:]) and ".." not in raw
            if known and not _matches(os.path.basename(raw), NEVER_FILE_GLOBS):
                continue
            return "ask"
        if any(_matches(os.path.basename(real), NEVER_FILE_GLOBS) for real in paths):
            return "ask"
    return "allow"


def judge_find(tokens, cwd):
    """`find <경로…> … -delete`의 판정. 탐색 경로가 전부 임시 폴더 안이면 "allow", 아니면 되돌릴 수 없으므로 "ask"."""
    if {"-exec", "-execdir", "-ok", "-okdir", "-L", "-follow"} & set(tokens):
        return "ask"
    roots = list(itertools.takewhile(lambda a: not a.startswith(("-", "(", "!")), tokens[1:]))
    for raw in roots:
        paths = _resolve(raw, cwd) if os.path.isabs(raw) else None
        if not paths or not all(_tmp_ok(p) for p in paths):
            return "ask"
    return "allow" if roots else "ask"


def _under(path, top):
    return path == top or path.startswith(top + os.sep)


def _trash_source_ok(real):
    """휴지통으로 옮겨도 되는 것이면 True. 되돌릴 수 있으므로 git 추적 여부는 보지 않는다."""
    if _in_orchestrator(real) or _tmp_ok(real):
        return True
    home = os.path.realpath(os.path.expanduser("~"))
    if not real.startswith(home + os.sep):
        return False
    rel = real[len(home) + 1:].split(os.sep)
    if len(rel) < 2 or rel[0] == "Library" or ".git" in rel or _matches(rel[-1], NEVER_FILE_GLOBS):
        return False
    if rel[0] == ".claude":
        if len(rel) < 3 or rel[1] in ("hooks", "projects"):
            return False
    elif rel[0].startswith("."):
        return False
    if os.path.isdir(real):
        seen = 0
        for _, dirs, files in os.walk(real):
            if any(_matches(name, SECRET_ENTRY_GLOBS) for name in (*dirs, *files)):
                return False
            dirs[:] = [d for d in dirs if d not in BUILD_DIRS]
            seen += len(dirs) + len(files)
            if seen > TRASH_SCAN_LIMIT:
                return False
    return True


def judge_mv_trash(tokens, cwd):
    """`mv [-n|-v|-f] <대상…> ~/.Trash[/이름]`의 판정: "allow" | "deny"(이름이 겹침) | "ask"."""
    args = tokens[1:]
    while args and args[0].startswith("-"):
        flag = args.pop(0)
        if flag == "--":
            break
        if not set(flag[1:]) <= set("nvf"):
            return "ask"
    if len(args) < 2 or any(a.startswith("-") for a in args):
        return "ask"
    trash = os.path.join(os.path.realpath(os.path.expanduser("~")), ".Trash")
    dest = _abs_display(args[-1], cwd)
    if dest != trash and os.path.dirname(dest) != trash:
        return "ask"
    landing = []
    for raw in args[:-1]:
        paths = _resolve(_expand_home(raw), cwd)
        if paths is None or any(_under(p, trash) or not _trash_source_ok(p) for p in paths):
            return "ask"
        names = [os.path.basename(p) for p in paths] if GLOB_CHARS & set(raw) else [os.path.basename(raw.rstrip("/"))]
        landing += [os.path.join(trash, name) if dest == trash else dest for name in names]
    if len(set(landing)) < len(landing) or any(os.path.lexists(p) for p in landing):
        return "deny"
    return "allow"


def _assigned(prog):
    """명령 안에서 한 번만, 조건 없이 대입된 변수 {이름: (구간 번호, 값)}. 값은 글자 그대로의 절대 경로거나 mktemp 결과다."""
    words = {tok for seg in prog.segments for tok in seg}
    if words & REASSIGN_WORDS or {"printf", "-v"} <= words or ")" in prog.joins:
        return {}  # 서브셸 안의 대입은 밖에서 보이지 않는다
    if any(seg and seg[0] in CONTROL_WORDS for seg in prog.segments):
        return {}
    found, count = {}, {}
    for i, seg in enumerate(prog.segments):
        pairs = [ASSIGN.fullmatch(tok) for tok in seg]
        for m in filter(None, pairs):
            count[m.group(1)] = count.get(m.group(1), 0) + 1
        after = prog.joins[i + 1] if i + 1 < len(prog.joins) else None
        if not seg or not all(pairs) or prog.joins[i] not in (None, ";") or after not in (None, ";", "&&"):
            continue  # `false && S=…`, `S=… | cat`은 대입됐다고 볼 수 없다
        for m in pairs:
            name, plus, value = m.groups()
            sub = SUB_MARK.fullmatch(value)
            if plus:
                continue
            if sub:
                if prog.subs[int(sub.group(1))].segments in ([["mktemp"]], [["mktemp", "-d"]], [["mktemp", "-u"]]):
                    found[name] = (i, MKTEMP_PATH)
            elif os.path.isabs(value) and not set(value) & set("$`*?[]{} \t\n~\x00"):
                found[name] = (i, value)
    return {name: v for name, v in found.items() if count[name] == 1}


def _expand_vars(tok, index, assigned):
    """tok의 `$X`·`${X}`를 앞 구간에서 대입된 값으로 바꾼다. 모르는 변수는 `$X`로 남긴다."""
    def value(m):
        name = m.group(1) or m.group(2)
        where, val = assigned.get(name, (index, None))
        if where >= index or (val == MKTEMP_PATH and m.group(0) != tok):
            return "$" + name  # mktemp가 실패하면 `$D/x`는 `/x`가 되므로 `$D` 하나만 있을 때만 믿는다
        return val
    return VAR_REF.sub(value, tok)


def _absolute(seg, base):
    """상대 경로 인자를 base 기준 절대 경로로. 위치를 모르거나(base None) base 밖을 가리킬 수 있으면 해석 불가로 남긴다."""
    def convert(tok):
        if not tok or tok.startswith(("-", "/", "~", "$")):
            return tok
        return os.path.join(base, tok) if base and _rel_under_ok(tok) else "$cwd/" + tok

    start = 2 if seg[0] == "git" else 1
    return seg[:start] + [convert(tok) for tok in seg[start:]]


def judge(seg, cwd):
    if seg[0] == "rm":
        return judge_rm(seg, cwd)
    if seg[0] == "rmdir":
        return "allow"  # 빈 폴더만 지운다. 비어 있지 않으면 스스로 실패한다
    if seg[0] == "find":
        return judge_find(seg, cwd)
    if seg[:2] == ["git", "rm"]:
        return judge_git_rm(seg, cwd)
    if seg[0] == "mv":
        return judge_mv_trash(seg, cwd)
    return "ask"


def evaluate(prog, cwd, start):
    """실제로 실행되는 삭제의 목록 [(판정, 구간, 라벨)]. start = 명령이 시작되는 폴더(모르면 None)."""
    assigned = _assigned(prog)
    control = any(seg and seg[0] in CONTROL_WORDS for seg in prog.segments)
    segments = []
    for i, raw in enumerate(prog.segments):
        seg = [_expand_vars(tok, i, assigned) for tok in raw]
        while seg and seg[0] in STRIP_WORDS:
            seg.pop(0)
        segments.append(seg)
    orch_ok = _orch_chain_ok(segments, prog.joins)
    hits, where, moved = [], start, start is None
    for i, seg in enumerate(segments):
        join = prog.joins[i]
        if moved and join != "&&":
            where = None  # cd가 실패했거나 다른 셸에서 돌았을 수 있다
        for body in prog.docs[i]:
            later = {os.path.basename(tok) for s in segments[i + 1:] for tok in s}
            label = doc_label(seg, prog.outs[i], body, later)
            if label:
                hits.append(("ask", seg or ["heredoc"], label))
        fed = " ".join(tok for s in segments[:i] for tok in s) if join in ("|", "|&") else ""
        changed = seg if not moved or not seg else _absolute(seg, where) if seg[0] in ("mv", "cp", "tee", "truncate", "rsync") else seg
        danger = danger_label(changed, prog.outs[i], "\n".join([fed, *prog.docs[i]]), cwd)
        if danger:
            hits.append(("ask", seg or ["redirect"], danger))
            continue
        if not seg:
            continue
        if seg[0] in ("cd", "pushd", "popd"):
            args = [a for a in seg[1:] if a not in ("-P", "-L", "--")]
            target = _expand_home(args[0]) if seg[0] == "cd" and len(args) == 1 else "-"
            unknown = target.startswith("-") or (UNRESOLVABLE_CHARS | GLOB_CHARS) & set(target) or ".." in target.split("/")
            if unknown or join not in (None, ";", "&&"):  # `a || cd x && rm y`는 cd 없이 rm이 돌 수 있다
                where = None
            elif os.path.isabs(target):
                where = target
            else:  # 반복문 안의 상대 경로 cd는 돌 때마다 위치가 바뀐다
                where = os.path.join(where, target) if where and not control else None
            moved = True
            continue
        label = delete_label(seg)
        if label is None and os.path.basename(seg[0]) in SHELL_NAMES and join in ("|", "|&"):
            if matches_delete(" ".join(tok for s in segments[:i] for tok in s)):
                label = "셸로 넘긴 삭제"
        if label is None:
            continue
        if orch_ok:
            hits.append(("allow", seg, label))
            continue
        if seg[0] == "git" and seg[1:2] == ["-C"] and seg[3:4] == ["rm"]:
            root = _abs_display(seg[2], where)
            seg = _absolute(["git", *seg[3:]], root if os.path.isabs(root) else None)
        elif moved and seg[0] == "find" and not (where and os.path.isabs(where)):
            hits.append(("ask", seg, label))
            continue
        elif moved and (seg[0] in ("rm", "mv") or seg[:2] == ["git", "rm"]):
            seg = _absolute(seg, where)
        hits.append((judge(seg, cwd), seg, label))
    for sub in prog.subs:
        hits += evaluate(sub, cwd, None if moved else start)
    if any(matches_delete(raw) for raw in prog.raws):
        hits.append(("ask", ["heredoc"], "heredoc 안의 $(…)"))
    return hits


def _allowable(prog, hits):
    """allow로 답해도 되는 형태인지. 아니면 아무 말도 하지 않고 auto 모드의 자동 판정에 맡긴다."""
    if not prog.plain:
        return False
    if _orch_chain_ok(prog.segments, prog.joins):
        return True  # 대상이 전부 .orchestrator/ 하위 — cd·파이프·변수와 무관하게 허용한다(2026-11-11 사용자 결정)
    if not prog.simple or any(seg[:1] in (["cd"], ["pushd"], ["popd"]) for seg in prog.segments):
        return False
    return len(hits) == len(prog.segments) or all(seg[0] != "mv" for _, seg, _ in hits)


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

    cwd = data.get("cwd")
    try:
        prog, _ = parse(cmd)
        hits = evaluate(prog, cwd, cwd)
    except Exception:  # 쪼갤 수 없는 형태거나 훅의 버그 — 문자열 전체를 보수적으로 훑어, 위험해 보이면 반드시 묻는다
        risky = DANGER_TEXT.search(cmd)
        matched = find_delete(cmd) or (risky and risky.group(0))
        if matched is not None:
            emit("ask", build_reason(matched, "해석 불가 (명령 형태가 복잡함)", description))
        return

    denied = next((seg for verdict, seg, _ in hits if verdict == "deny"), None)
    asked = next(((seg, label) for verdict, seg, label in hits if verdict == "ask"), None)
    if denied and denied[0] == "mv":
        emit(
            "deny",
            "휴지통에 같은 이름이 이미 있거나 한 명령 안에서 이름이 겹칩니다. 덮어쓰지 않도록 "
            "`mv <대상> ~/.Trash/<이름>-<날짜시각>`으로 하나씩 옮기세요 (~/.claude/hooks/ask-before-delete.py)",
        )
    elif denied:
        emit(
            "deny",
            "rm은 임시 파일·산출물·git으로 복구 가능한 대상에만 씁니다. 그 밖에는 사용자에게 묻지 말고 "
            "`mv <대상> ~/.Trash/<이름>-<날짜시각>`으로 옮기세요. 임시 파일인데 막혔다면 변수·글롭·cd 없이 "
            "글자 그대로의 절대 경로로 다시 쓰세요 (~/.claude/hooks/ask-before-delete.py)",
        )
    elif asked:
        emit("ask", build_reason(asked[1], describe_target(*asked, cwd), description))
    elif hits and _allowable(prog, hits):
        emit(
            "allow",
            "코드·쓰레기 파일, 산출물 폴더, AI 산출물, git으로 복구 가능한 파일, 휴지통 이동 — 자동 허용 "
            "(~/.claude/hooks/ask-before-delete.py)",
        )


if __name__ == "__main__":
    main()
