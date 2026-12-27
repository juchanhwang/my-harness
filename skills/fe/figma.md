# Figma 시안 기반 작업

> 브리프·계획에 Figma 노드 링크가 있는 화면 작업(새로 만들기·다시 그리기·수정)에서 읽는다.
> 노드 하나를 코드로 옮기는 규칙은 Figma 플러그인의 `figma-design-to-code` 스킬이 맡는다. 이 파일은 그 앞뒤를 다룬다 — **무엇을 읽을지 정하고, 시안이 말하지 않는 것을 채우고, 다 반영했는지 닫는다.**

## 목차

- [왜 필요한가](#왜-필요한가)
- [기록은 따로 만들지 않는다](#기록은-따로-만들지-않는다)
- [1. 범위 — 어떤 프레임을 읽을지](#1-범위--어떤-프레임을-읽을지)
- [2. 의도 읽기 — 화면 그림 밖의 정보](#2-의도-읽기--화면-그림-밖의-정보)
- [3. 빈칸·충돌 — 시안이 말하지 않는 것](#3-빈칸충돌--시안이-말하지-않는-것)
- [4. 구현](#4-구현)
- [5. 닫기](#5-닫기)
- [토큰 아끼기](#토큰-아끼기)
- [수집 스크립트](#수집-스크립트)

***

## 왜 필요한가

시안 기반 작업에서 반복된 누락은 노드를 코드로 옮기는 단계가 아니라 그 앞뒤에서 났다.

- **주석(Dev Mode annotation)을 못 봤다.** `get_design_context` 응답의 `data-annotations`는 *읽은 노드의 하위 트리* 주석만 담는다. 직접 읽지 않은 노드에 붙은 주석은 보이지 않는다.
- **프레임마다 갱신 시점이 달랐다.** 같은 요소가 어떤 프레임에서는 새 부품으로, 다른 프레임에서는 옛 부품으로 그려져 있었다.
- **시안에 없는 상태·인터랙션을 사용자 QA가 찾았다.** 로딩·실패 상태, 팝오버 안을 누르면 닫히는 문제 등.
- **시안 값을 실제 데이터·폭에 넣어 보지 않았다.** 버튼 폭 합이 줄 폭을 넘거나, 누름 영역이 기준보다 작았다.

***

## 기록은 따로 만들지 않는다

시안을 읽은 결과를 담는 새 문서를 만들지 않는다. 문서가 늘면 사람이 확인할 곳이 늘기 때문이다. 결과는 이미 있는 곳에 둔다.

| 무엇 | 어디에 |
|---|---|
| 읽을 프레임(화면·상태·폭·모드·정본) | 계획 문서(fe-plan 등)의 화면별 Figma 링크. 계획 문서가 없는 작업이면 보고 본문 |
| Task마다 반영할 주석·빈 상태 | 계획 문서의 해당 Task 절. 다음 Task가 앞 Task의 판단을 알 수 있게 하려는 것이다 |
| 사람이 정할 것(디자이너·사용자 확인) | 프로젝트 CLAUDE.md가 정한 곳(예: 노션). 정한 곳이 없으면 보고 본문 |
| 확인 결과 | 보고 본문 한 줄(5단계) |

노드는 Figma 링크로 적는다: `[1:23](https://www.figma.com/design/<fileKey>/?node-id=1-23)` (링크의 node-id는 `:`를 `-`로).

***

## 1. 범위 — 어떤 프레임을 읽을지

- 화면 × 상태(기본·빈 값·오류·열림 등) × 폭(시안이 그린 폭 전부) × 모드(작성·수정·미리보기 등)로 프레임을 찾아 계획 문서의 화면별 링크에 적는다. 브리프에 링크가 하나뿐이어도, 같은 섹션의 다른 상태·폭 프레임을 `get_metadata`로 훑는다. 링크 하나만 구현하면 나머지 상태가 빠진다.
- Wave를 착수할 때는 계획 문서에 링크가 있어도 그 섹션을 다시 훑어 새 프레임·바뀐 프레임을 링크에 반영하고, 조회 시각을 계획 문서의 그 Wave 절에 적는다. 시안 내용을 담은 목록 파일(`figma-inventory.md` 같은 것)은 만들지 않고, 있어도 판정 근거로 쓰지 않는다. `get_metadata`는 섹션·페이지가 아니라 프레임에 부른다(실제 프로젝트 기록에서 9%가 9.9만~1,096만 자로 컨텍스트 밖 파일로 떨어졌다).
- 같은 요소가 프레임마다 다르면 정본을 정한다. 라이브러리의 현재 부품을 쓴 쪽, 주석·설명 카드가 붙은 쪽이 우선 후보다. 근거가 없으면 정하지 말고 3단계에서 프로젝트 판정 기준으로 처리한다.

## 2. 의도 읽기 — 화면 그림 밖의 정보

Task를 시작할 때 그 Task의 프레임으로 아래 [수집 스크립트](#수집-스크립트)를 `use_figma`로 실행한다(읽기 전용. `use_figma` 전에 `figma-use` 스킬을 로드한다). 같은 페이지의 프레임은 한 번에 넣는다. 결과는 파일로 남기지 않는다 — 페이지당 1회 호출이라 다음 Task에서 다시 돌리는 편이 문서를 관리하는 것보다 싸다.

결과 읽는 법:

| 키 | 담긴 것 | 어떻게 쓰나 |
|---|---|---|
| `annotations` | 노드에 붙은 주석 전부(카테고리·측정 포함) | 이 Task에서 반영할 것을 고른다. 폭별 프레임에 같은 내용이 반복되면 하나로 본다 |
| `prototype` | 화면 이동(`NAVIGATE`·`OVERLAY`·`SWAP`), `URL`, `BACK`·`CLOSE`, 변수 설정(`SET_VARIABLE`)·조건(`CONDITIONAL`) | 동작으로 구현한다. 이동 대상이 범위 밖 프레임이면 1단계 범위에 넣을지 판단한다 |
| `components` | 부품별로 쓰인 변형(`used`)과 선택지(`options`), 라이브러리 여부(`remote`) | `options`에는 있고 `used`에 없는 상태(Disabled·Error·Loading 등)가 3단계 빈 상태 후보다. `remote: true`면 코드의 DS 컴포넌트와 짝을 먼저 찾는다(`design-system.md`) |
| `nearby` | 프레임 가까이 있는 형제 노드와 그 글자 | 설명 카드·근거 메모면 시안 내용으로 읽고, 다른 상태 프레임이면 1단계 범위에 더한다 |

- 컴포넌트 hover·press 같은 상태 전환(`CHANGE_TO`)은 `prototype`에서 뺐다. 그 상태는 `components`의 선택지로 본다.
- 설명 카드가 프레임과 떨어진 다른 섹션·페이지에 있으면 `nearby`에 잡히지 않는다. 카드의 위치·이름 규칙은 프로젝트 CLAUDE.md를 따르고, 없으면 페이지 목록을 `get_metadata`로 본다.

## 3. 빈칸·충돌 — 시안이 말하지 않는 것

화면마다 아래를 훑고, 시안에 답이 없는 것을 찾는다.

- **상태**: 로딩, 실패(네트워크·검증), 빈 값, 넘침(긴 글자·많은 항목·큰 숫자), 비활성, 선택·해제, 열림·닫힘, 권한 없음
- **인터랙션**: 바깥 누름·Esc·뒤로 가기로 닫히는지, 열 때·닫을 때 포커스가 어디로 가는지, 키보드 조작, 누름 영역(24×24 이상, WCAG 2.5.8), 두 번 누름·길게 누름
- **값 대입**: 실제 데이터의 최장값, 한 줄에 나열된 요소의 폭 합, 지원하는 최소 폭, 색 대비(`accessibility.md`)

찾은 것의 판정 기준(시안·기존 화면·주석 중 무엇을 따를지, 무엇을 디자이너에게 물을지)은 프로젝트 CLAUDE.md를 따른다. 팀마다 답이 달라서 이 파일은 정하지 않는다. 프로젝트에 규칙이 없으면 구현자가 임의로 정하지 말고, 보고에 「판정 규칙 없음」과 그 항목을 적는다. 사람이 정할 것은 프로젝트가 정한 곳에 적는다(위 「기록은 따로 만들지 않는다」).

## 4. 구현

- 노드마다 `figma-design-to-code` 스킬을 로드하고 `get_design_context`로 옮긴다. 스크린샷 목표, 컴포넌트·토큰 재사용, 에셋 규칙은 그 스킬을 따른다.
- 반영할 주석·빈 상태를 Task·커밋 단위로 나눠 반영한다.
- 전역 CSS가 시안 값을 덮는 프로젝트가 있다. 구현 뒤 브라우저 computed 값으로 확인한다. 기존 `qa-check style` pre-check의 `targets`는 1단계에서 정한 프레임에서 고른다.

## 5. 닫기

- 2단계에서 모은 주석·프로토타입과 3단계에서 찾은 빈 상태가 모두 반영됐거나, 반영하지 않은 이유(범위 밖·다음 Task·사람 확인 대기·판정 규칙 없음)가 있는지 본다.
- 보고 본문에 한 줄을 쓴다: `시안 확인: 주석 N · 프로토타입 M · 빈 상태 K — 미반영 X개`. X가 0이 아니면 항목마다 이유를 쓴다. 숫자는 이 Task 범위의 것이다.
- 시안이 바뀌었다고 들으면 2단계 스크립트를 다시 돌려 달라진 것을 확인한다. style pre-check에는 `figma-refresh=1`을 붙인다(날짜가 지난 캐시는 style이 알아서 다시 읽는다).
- 「시안에 없다」·「시안대로 했다」는 그날 조회한 노드로만 쓰고, 보고에 노드 링크와 조회 시각을 적는다.

## 토큰 아끼기

- 수집 스크립트는 페이지당 1회다. 다른 페이지의 프레임은 `otherPage`로 돌아오므로, 페이지마다 따로 만든 호출을 한 메시지에서 병렬로 보낸다.
- 1단계 범위(프레임 링크)는 계획 문서에 남아 있으므로 같은 Wave의 다음 Task는 프레임 찾기를 다시 하지 않는다. Wave를 착수할 때만 다시 훑는다(1단계). 같은 세션에서 이미 읽은 노드는 다시 부르지 않는다. Figma는 수집 스크립트 1회와 구현할 노드의 `get_design_context`만 부른다.

***

## 수집 스크립트

읽기 전용이다. 노드를 만들거나 바꾸지 않는다. `ROOTS`에 같은 페이지의 대상 프레임 ID를 넣는다(URL의 `node-id=1-23` → `'1:23'`). 2026-11-10 실제 시안 파일에서 동작을 확인했다.

```js
const ROOTS = ['1:23', '4:56'];
const NEAR = 400; // 프레임 바깥 이 거리(px) 안의 형제 노드를 설명 카드 후보로 본다
const clip = (s, n = 400) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
const cats = {};
try { for (const c of await figma.annotations.getAnnotationCategoriesAsync()) cats[c.id] = c.label; } catch (e) { /* 카테고리 API가 없으면 categoryId만 남긴다 */ }
const pageOf = (n) => { let p = n; while (p && p.type !== 'PAGE') p = p.parent; return p; };
const first = await figma.getNodeByIdAsync(ROOTS[0]);
const page = first && pageOf(first);
if (page) await figma.setCurrentPageAsync(page);
const out = { page: page ? page.name : null, frames: [], annotations: [], prototype: [], components: {}, nearby: [], missing: [], otherPage: [] };
const rootSet = new Set(ROOTS);
const gap = (a, b) => Math.max(0, a.x - (b.x + b.width), b.x - (a.x + a.width), a.y - (b.y + b.height), b.y - (a.y + a.height));
// CHANGE_TO(컴포넌트 hover·press 같은 상태 전환)는 components의 변형 선택지로 보므로 뺀다
const actionText = (a) => a.type === 'NODE' ? (a.navigation === 'CHANGE_TO' ? null : `${a.navigation}→${a.destinationId}`) : a.type === 'URL' ? `URL ${a.url}` : a.type;
for (const id of ROOTS) {
  const root = await figma.getNodeByIdAsync(id);
  if (!root) { out.missing.push(id); continue; }
  const rp = pageOf(root);
  if (!page || !rp || rp.id !== page.id) { out.otherPage.push(id); continue; } // 다른 페이지는 별도 호출
  const box = root.absoluteBoundingBox;
  out.frames.push({ id, name: root.name, w: Math.round(root.width), h: Math.round(root.height) });
  const stack = [[root, false]];
  while (stack.length) {
    const [n, inInstance] = stack.pop();
    if ('annotations' in n && n.annotations.length) {
      for (const a of n.annotations) out.annotations.push({ frame: id, node: n.id, layer: clip(n.name, 40), category: a.categoryId ? (cats[a.categoryId] || a.categoryId) : null, text: clip(a.labelMarkdown || a.label), measure: (a.properties || []).map((p) => p.type) });
    }
    if ('reactions' in n && n.reactions.length) {
      const acts = {};
      for (const r of n.reactions) for (const a of r.actions || []) {
        const t = actionText(a); if (!t) continue;
        const k = `${r.trigger ? r.trigger.type : '?'} ${t}`; acts[k] = (acts[k] || 0) + 1;
      }
      const list = Object.entries(acts).map(([k, c]) => c > 1 ? `${k}×${c}` : k);
      if (list.length) out.prototype.push({ frame: id, node: n.id, layer: clip(n.name, 40), actions: list });
    }
    if (n.type === 'INSTANCE' && !inInstance) { // 부품 안의 부품(아이콘 등)은 세지 않는다
      try {
        const main = await n.getMainComponentAsync();
        const set = main && main.parent && main.parent.type === 'COMPONENT_SET' ? main.parent : null;
        const key = set ? set.name : main ? main.name : '(main 없음)';
        const e = out.components[key] || (out.components[key] = { count: 0, used: new Set(), options: null, remote: main ? main.remote : null });
        e.count++;
        const v = Object.entries(n.componentProperties || {}).filter(([, p]) => p.type === 'VARIANT').map(([k, p]) => `${k.split('#')[0]}=${p.value}`).join(', ');
        if (v) e.used.add(v);
        if (set && !e.options) { e.options = {}; for (const [k, d] of Object.entries(set.componentPropertyDefinitions)) if (d.type === 'VARIANT') e.options[k] = d.variantOptions; }
      } catch (err) { out.components['(읽기 실패)'] = { error: String(err) }; }
    }
    if ('children' in n) for (const c of n.children) stack.push([c, inInstance || n.type === 'INSTANCE']);
  }
  if (box && root.parent && 'children' in root.parent) {
    for (const s of root.parent.children) {
      if (s.id === id || rootSet.has(s.id) || !s.absoluteBoundingBox || gap(box, s.absoluteBoundingBox) > NEAR) continue;
      const texts = s.type === 'TEXT' ? [s] : ('findAllWithCriteria' in s ? s.findAllWithCriteria({ types: ['TEXT'] }).slice(0, 5) : []);
      out.nearby.push({ frame: id, node: s.id, type: s.type, name: clip(s.name, 60), text: clip(texts.map((t) => t.characters).join(' / '), 300) });
    }
  }
}
for (const e of Object.values(out.components)) if (e.used) e.used = [...e.used];
out.counts = { annotations: out.annotations.length, prototype: out.prototype.length, components: Object.keys(out.components).length, nearby: out.nearby.length };
return out;
```
