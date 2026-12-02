#!/usr/bin/env python3
"""claude-md-guard.py 테스트 — 대상 판별, 스킬 로드 여부에 따른 deny, 세션당 1회, post 경고.

사용: python3 -I test_claude_md_guard.py
- 상태 파일은 매 실행마다 새 session_id를 써서 기존 상태와 섞이지 않게 한다.
- 임시 파일은 /private/tmp/claude-md-guard-test/ 아래에만 만든다(덮어쓰며, 지우지 않는다).
"""
import json
import os
import subprocess
import sys
import uuid

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "claude-md-guard.py")
TMP = "/private/tmp/claude-md-guard-test"
os.makedirs(TMP, exist_ok=True)
SKILL = "/Users/JuChan/.claude/skills/claude-md-writing"


def transcript(name, body):
    p = os.path.join(TMP, name)
    with open(p, "w") as f:
        f.write(body)
    return p


T_EMPTY = transcript("t_empty.jsonl", '{"type":"user","message":"CLAUDE.md 써줘"}\n')
T_SKILL = transcript("t_skill.jsonl", '{"type":"tool_use","name": "Skill", "input": {"skill": "claude-md-writing"}}\n')
T_READ = transcript("t_read.jsonl", '{"type":"tool_use","name": "Read", "input": {"file_path": "' + SKILL + '/SKILL.md"}}\n')
T_MENTION = transcript("t_mention.jsonl", '{"type":"text","text":"claude-md-writing 스킬을 만들었다"}\n')


def run(mode, tool, path, tpath, sid):
    data = {"tool_name": tool, "tool_input": {"file_path": path}, "transcript_path": tpath, "session_id": sid}
    r = subprocess.run([sys.executable, "-I", HOOK, mode], input=json.dumps(data), capture_output=True, text=True)
    return r.stdout.strip()


def denied(out):
    return bool(out) and json.loads(out)["hookSpecificOutput"].get("permissionDecision") == "deny"


fails = 0


def check(cid, cond, memo):
    global fails
    print(("ok  " if cond else "FAIL"), cid, memo)
    fails += 0 if cond else 1


sid = str(uuid.uuid4())
P = "/x/repo/CLAUDE.md"
check("P1", denied(run("pre", "Write", P, T_EMPTY, sid)), "스킬 흔적 없음 → deny")
check("P2", not denied(run("pre", "Write", P, T_EMPTY, sid)), "같은 세션·파일 두 번째 → 통과")
check("P3", denied(run("pre", "Edit", "/x/repo/AGENTS.md", T_EMPTY, sid)), "다른 파일은 따로 한 번 deny")
check("P4", not denied(run("pre", "Write", "/x/b/CLAUDE.md", T_SKILL, str(uuid.uuid4()))), "Skill 호출 흔적 → 통과")
check("P5", not denied(run("pre", "Write", "/x/c/CLAUDE.md", T_READ, str(uuid.uuid4()))), "SKILL.md Read 흔적 → 통과")
check("P6", denied(run("pre", "Write", "/x/d/CLAUDE.md", T_MENTION, str(uuid.uuid4()))), "이름 언급만으로는 통과 안 함")
check("P7", denied(run("pre", "Write", "/x/e/.claude/rules/api.md", T_EMPTY, str(uuid.uuid4()))), ".claude/rules/*.md 대상")
check("P8", run("pre", "Write", "/x/f/README.md", T_EMPTY, str(uuid.uuid4())) == "", "대상 아님")
check("P9", run("pre", "Write", "/x/g/docs/CLAUDE.md.bak", T_EMPTY, str(uuid.uuid4())) == "", "이름이 다르면 대상 아님")
check("P10", run("pre", "Read", P, T_EMPTY, str(uuid.uuid4())) == "", "Read는 대상 아님")

# 서브에이전트: transcript_path는 메인 기록, 스킬 흔적은 subagents/agent-<id>.jsonl 에 있다
MAIN = transcript("main.jsonl", '{"type":"user","message":"x"}\n')
os.makedirs(os.path.join(TMP, "main", "subagents"), exist_ok=True)
with open(os.path.join(TMP, "main", "subagents", "agent-abc.jsonl"), "w") as f:
    f.write('{"name":"Skill","input":{"skill":"claude-md-writing"}}\n')


def run_agent(agent_id, path, sid):
    data = {"tool_name": "Edit", "tool_input": {"file_path": path}, "transcript_path": MAIN,
            "session_id": sid, "agent_id": agent_id}
    r = subprocess.run([sys.executable, "-I", HOOK, "pre"], input=json.dumps(data), capture_output=True, text=True)
    return r.stdout.strip()


s2 = str(uuid.uuid4())
check("S1", not denied(run_agent("abc", "/x/h/CLAUDE.md", s2)), "서브에이전트 기록에 스킬 흔적 → 통과")
check("S2", denied(run_agent("zzz", "/x/h/CLAUDE.md", s2)), "흔적 없는 다른 서브에이전트 → deny")
check("S3", denied(run_agent("yyy", "/x/h/CLAUDE.md", s2)), "같은 파일이라도 에이전트마다 한 번씩 deny")


def write(name, text):
    p = os.path.join(TMP, name, "CLAUDE.md")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
    return p


ok_file = write("ok", "# x\n- import는 절대 경로로 쓴다.\n")
long_file = write("long", "- a\n" * 210)
emph_file = write("emph", "# x\n- IMPORTANT: 커밋하지 마라\n- 반드시 lint\n")
check("Q1", run("post", "Write", ok_file, T_EMPTY, sid) == "", "문제 없으면 출력 없음(절대 경로는 강조 아님)")
out = run("post", "Edit", long_file, T_EMPTY, sid)
check("Q2", "210줄" in out, "200줄 이상 알림")
out = run("post", "Write", emph_file, T_EMPTY, sid)
check("Q3", "2곳" in out and "2행" in out and "3행" in out, "강조어 위치 알림")

print(f"\n{fails} failed")
sys.exit(1 if fails else 0)
