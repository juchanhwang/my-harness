#!/usr/bin/env python3
"""CLAUDE.md류 지시 파일을 쓸 때 claude-md-writing 스킬 기준이 적용되게 한다.

대상: Write·Edit의 file_path가 CLAUDE.md·CLAUDE.local.md·AGENTS.md이거나 `.claude/rules/` 아래 .md.

pre  (PreToolUse): 이 세션 기록에 스킬을 읽은 흔적(Skill 호출 또는 SKILL.md Read)이 없으면 한 번 deny하고
     스킬을 읽고 다시 쓰라고 돌려보낸다. PreToolUse 시점에는 쓸 내용이 이미 정해져 있어 알림만으로는
     그 쓰기를 바꾸지 못하기 때문. 같은 세션·같은 파일은 한 번만 막는다(서브에이전트처럼 기록에서
     흔적을 못 찾는 경우에도 무한히 막지 않도록).
post (PostToolUse): 쓴 뒤 파일이 200줄 이상이거나 강조어가 있으면 수치를 additionalContext로 알린다.

권한 결정은 deny 한 경우 말고는 내리지 않는다 — 기존 권한 흐름 그대로.
근거: https://code.claude.com/docs/en/hooks (#pretooluse-decision-control, #add-context-for-claude)
"""
import hashlib
import json
import os
import re
import sys

SKILL_DIR = os.path.expanduser("~/.claude/skills/claude-md-writing")
STATE_DIR = "/private/tmp/claude-md-guard"
NAMES = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"}
MAX_LINES = 200
# "절대 경로"·"절대값"은 강조가 아니므로 제외
EMPHASIS = re.compile(r"\b(IMPORTANT|MUST|NEVER|ALWAYS|CRITICAL)\b|반드시|절대(?!\s*(경로|값|좌표))")
LOADED = [
    re.compile(r'"name":\s*"Skill",\s*"input":\s*\{[^}]*"skill":\s*"claude-md-writing"'),
    re.compile(r'"name":\s*"Read",\s*"input":\s*\{[^}]*"file_path":\s*"' + re.escape(SKILL_DIR) + r'/SKILL\.md"'),
    re.compile(r"Base directory for this skill: " + re.escape(SKILL_DIR)),
]


def is_target(path):
    if not isinstance(path, str) or not path:
        return False
    if os.path.basename(path) in NAMES:
        return True
    return "/.claude/rules/" in path and path.endswith(".md")


def own_transcript(data):
    """서브에이전트면 그 에이전트의 기록 경로를 돌려준다.

    서브에이전트 안에서 실행된 훅의 transcript_path는 메인 세션 기록이고, 서브에이전트 자신의 기록은
    <세션 기록 경로에서 .jsonl을 뺀 폴더>/subagents/agent-<agent_id>.jsonl 에 있다
    (hooks 문서 SubagentStop 절의 agent_transcript_path 설명, 2026-12-02 디스크에서 확인).
    """
    path = data.get("transcript_path") or ""
    agent_id = data.get("agent_id")
    if agent_id and path.endswith(".jsonl"):
        return os.path.join(path[: -len(".jsonl")], "subagents", f"agent-{agent_id}.jsonl")
    return path


def skill_loaded(transcript_path):
    try:
        with open(transcript_path, encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except Exception:
        return False
    return any(p.search(text) for p in LOADED)


def first_block(session_id, path):
    """이 세션·파일에서 처음 막는 것이면 True를 돌려주고 기록한다."""
    os.makedirs(STATE_DIR, exist_ok=True)
    key = hashlib.sha1(f"{session_id}\0{path}".encode()).hexdigest()
    marker = os.path.join(STATE_DIR, key)
    if os.path.exists(marker):
        return False
    open(marker, "w").close()
    return True


def pre(data, path):
    if skill_loaded(own_transcript(data)):
        return
    if not first_block(f'{data.get("session_id") or ""}\0{data.get("agent_id") or ""}', path):
        return
    reason = (
        f"[claude-md-guard] {os.path.basename(path)}는 에이전트가 매 세션 읽는 지시 파일이다. "
        "쓰기 전에 claude-md-writing 스킬(Skill 도구, 또는 "
        f"{SKILL_DIR}/SKILL.md Read)을 읽고, 그 판별 질문·문장 기본형으로 내용을 다시 다듬은 뒤 같은 쓰기를 다시 시도하라. "
        "이 차단은 이 파일에 대해 세션당 한 번뿐이다."
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))


def post(data, path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            lines = f.read().splitlines()
    except Exception:
        return
    hits = [f"{i}행" for i, line in enumerate(lines, 1) if EMPHASIS.search(line)]
    notes = []
    if len(lines) >= MAX_LINES:
        notes.append(f"{len(lines)}줄로 권장 상한 {MAX_LINES}줄 이상이다. 이번 요청이 정리가 아니면 정리는 사용자에게 제안만 한다")
    if hits:
        shown = ", ".join(hits[:10]) + (" 외" if len(hits) > 10 else "")
        notes.append(f"강조어가 {len(hits)}곳({shown})에 있다. 이번에 쓴 줄이면 강조어를 빼고 조건·이유로 다시 쓴다")
    if not notes:
        return
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": f"[claude-md-guard] {path}: " + " / ".join(notes),
        }
    }, ensure_ascii=False))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if data.get("tool_name") not in ("Write", "Edit"):
        return
    path = (data.get("tool_input") or {}).get("file_path")
    if not is_target(path):
        return
    if mode == "pre":
        pre(data, path)
    elif mode == "post":
        post(data, path)


if __name__ == "__main__":
    main()
