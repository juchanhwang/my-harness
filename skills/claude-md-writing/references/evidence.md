# 근거

2026-12-02 조사. 강도: 강함(공식 문서 + 실증 연구가 일치) / 중간(공식 문서만, 또는 연구 간 충돌) / 약함(오래된 연구·의견).

## 규칙별 근거

| 규칙 | 근거 | 강도 |
|---|---|---|
| 코드로 알 수 있는 개요·구조는 뺀다 | best practices: "Could it find this by reading the code? Would it actually go and look? If both are yes, leave it out." https://code.claude.com/docs/en/best-practices#tell-claude-what-it-cant-see / ETH 연구(ICLR 2026): LLM 생성 컨텍스트 파일은 성공률을 낮추고 비용을 20% 이상 늘렸고, 저장소 개요는 관련 파일 도달 단계를 줄이지 못함 https://arxiv.org/abs/2602.11988 | 강함 |
| 200줄 미만, 규칙 수 최소화 | memory: "target under 200 lines … Longer files consume more context and reduce adherence." https://code.claude.com/docs/en/memory#write-effective-instructions / IFScale: 지시가 늘면 주로 빠뜨림이 생김 https://arxiv.org/abs/2507.11538 / AGENTIF: 실제 에이전트 프롬프트에서 전부 지킨 비율 최고 27.2% https://arxiv.org/abs/2505.16944 | 강함 |
| 확인 가능하게 구체적으로 | memory: "Write instructions that are concrete enough to verify" (같은 절). ETH 연구: 언급한 도구는 실제로 사용됨(uv 1.6회 vs 0.01회) | 강함 |
| 넣을 것 네 종류 | best practices: 검증 명령, "Places where the code is misleading", "Decisions that aren't in the repo", "Anything you've had to correct twice" https://code.claude.com/docs/en/best-practices#keep-claude-md-short | 중간 |
| 강조어·독려 문구 금지 | best practices: "piling on emphasis mostly makes Claude over-apply the rule", "think hard"류는 "more likely to cause over-work" https://code.claude.com/docs/en/best-practices#what-you-can-stop-doing / 프롬프트 문서: "soften any aggressive language" https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices#tool-usage | 중간 (아래 충돌 1) |
| 예외 없는 규칙은 훅으로 | best practices: "no matter how strongly you word it, whether Claude follows that line … is still Claude's call" https://code.claude.com/docs/en/best-practices#deterministic-and-non-deterministic-instructions / Control Illusion https://arxiv.org/abs/2502.15851 | 중간~강함 |
| 조건은 관찰 가능한 사실로 | AGENTIF: 조건부 제약 오류의 30% 이상이 조건 판단 실패 | 중간 |
| 범위 명시 | Opus 4.8 문서: "does not silently generalize an instruction … state the scope explicitly" https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-4-8#more-literal-instruction-following | 중간 (모델별 측정) |
| 이유 한 구절 | 프롬프트 문서: "Claude can generalize from the explanation." https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices#add-context-to-improve-performance. 이유 유무의 준수율을 측정한 연구는 찾지 못함 | 약함~중간 |
| 금지는 대안과 함께, never에 예외 명시 | 프롬프트 문서: "Tell Claude what to do instead of what not to do"(출력 형식 절) / Fable 5.2 문서: "treats an instruction that contains 'never' as absolute" https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-fable-5-2#keep-caution-from-piling-up / 부정형 연구는 2022~23년 모델 대상 | 약함~중간 |
| 중요한 것을 앞에 | IFScale primacy, Lost in the Middle https://arxiv.org/abs/2307.03172. 반면 Chroma Context Rot은 최신 모델에서 위치 효과가 뚜렷하지 않다고 보고 https://www.trychroma.com/research/context-rot | 중간 (충돌) |
| 한 곳에만, 용어 하나 | memory: "if two instructions contradict each other, Claude may pick one arbitrarily" / Skills best practices: "Choose one term and use it throughout" https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices#use-consistent-terminology | 중간 |
| 문장 길이 숫자 제한 금지 | Fable 5.2 문서: "'one instruction per sentence, in 20 words or fewer' can make its prose choppy" (#review-prompts-and-harnesses-designed-for-earlier-models) | 중간 (Fable 5.2 측정) |
| 템플릿은 기본값, 엄격도 조절 | Skills best practices: "Match the level of strictness to your needs" #template-pattern / context engineering: "minimal does not necessarily mean short" https://www.anthropic.com/research/effective-context-engineering-for-ai-agents | 중간 |
| 엣지 케이스 나열 대신 대표 예시 | context engineering: "stuff a laundry list of edge cases … We do not recommend this." | 중간 |
| 실패를 관찰한 뒤에만 추가 | Skills best practices: "Create evaluations BEFORE writing extensive documentation" #build-evaluations-first / context engineering: "start by testing a minimal prompt … based on failure modes" | 중간 |
| HTML 주석은 컨텍스트에서 빠짐 | memory: "Block-level HTML comments … are stripped before the content is injected" https://code.claude.com/docs/en/memory#how-claude-md-files-load | 공식 동작 |
| import는 비용을 줄이지 않음 | memory: "Imports help you organize a long file but don't reduce its context cost" #import-additional-files | 공식 동작 |

## 자료 간 충돌

1. **강조어**: 2025-04 공식 블로그는 'IMPORTANT', 'YOU MUST'로 adherence를 높이라고 했지만(아카이브 https://web.archive.org/web/20251229110153/https://www.anthropic.com/engineering/claude-code-best-practices), 현재 문서는 "Older models sometimes needed the emphasis"라며 철회했다. 현재 문서를 따른다.
2. **프로젝트 구조 기재**: memory 문서는 "project layout"을 넣을 것으로 예시하고, best practices는 "Describe your architecture and file layout"을 그만둘 일로 분류한다. 코드로 찾기 어렵거나 겉보기와 다른 구조만 쓰는 것으로 해석했다(해석임).
3. **위치 효과**: 위 표의 "중요한 것을 앞에" 참조.

## 확인 못 한 것

- 줄 수와 준수율의 관계를 정량화한 공식 수치.
- 최신 Claude에서 강조어·부정형·이유 붙이기·마크다운 대 산문의 효과를 각각 측정한 연구.
- 한국어 지시문의 준수율 차이.
