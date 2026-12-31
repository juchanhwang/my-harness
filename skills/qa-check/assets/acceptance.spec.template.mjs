// acceptance 배치 모드 임시 spec — report-dir에 <base>.spec.mjs(= acceptance-<sha7>[-w<tree7>].spec.mjs)로 복사해 쓴다. 커밋하지 않는다.
// test() 하나 = 시나리오 하나. 제목은 시나리오 id로 시작한다. 셀렉터·대기 규칙은 ~/.claude/skills/qa/e2e-testing.md.
// 판정 규칙은 references/acceptance.md 「관찰과 판정」. 컨테이너 innerText·textContent 포함이나 DOM 존재로 판정하지 않는다(숨은 요소도 잡힌다).
import { test, expect } from '__RUNNER__/node_modules/@playwright/test/index.mjs';

// ── 기준 밖 관찰 수집 (판정에 쓰지 않는다) ──
// 기록만 한다. assertion이 없고 어떤 오류도 삼킨다(테스트 결과를 바꾸지 않는다).
// 수집: console error / pageerror / 상태 코드 400 이상 응답 / requestfailed.
// 출력: 모은 것이 있을 때만 `[기준 밖] <테스트 제목> | <종류> | <요약>` 한 줄씩 console.log(→ <base>.results.txt)
//       + testInfo.attach('기준 밖 관찰', JSON). URL은 origin+pathname만(query·본문 제외), 요약은 120자.
// 이 블록은 자기 완결적이다 — 재검증 모드에서 옛 spec의 import 아래에 이 블록만 붙여 넣어도 동작한다(위 import의 `test`만 쓴다).
// 주의: 이 spec이 일부러 만든 실패(page.route로 막은 요청 등)도 잡힌다. 실행자가 보고 의도한 것은 옮기지 않는다.
const __oobStore = new Map(); // testId -> 수집 배열
const __oobCut = (s) => String(s ?? '').replace(/\s+/g, ' ').trim().slice(0, 120);
const __oobUrl = (u) => {
  try {
    const x = new URL(u);
    return /^(https?|wss?):$/.test(x.protocol) ? x.origin + x.pathname : x.protocol + '(생략)';
  } catch {
    return String(u).split(/[?#]/)[0];
  }
};
const __oobText = (s) => String(s ?? '').replace(/[a-z][a-z0-9+.-]*:\/\/[^\s"'<>)]+/gi, __oobUrl);
const __oobHook = (page, items) => {
  const add = (kind, summary) => {
    try { items.push({ kind, summary: __oobCut(summary) }); } catch { /* 기록 실패는 무시 */ }
  };
  page.on('console', (m) => { try { if (m.type() === 'error') add('console', __oobText(m.text())); } catch {} });
  page.on('pageerror', (e) => add('pageerror', __oobText(e?.message ?? e)));
  page.on('response', (r) => { try { if (r.status() >= 400) add('http', `${r.status()} ${r.request().method()} ${__oobUrl(r.url())}`); } catch {} });
  page.on('requestfailed', (r) => { try { add('requestfailed', `${r.method()} ${__oobUrl(r.url())} ${r.failure()?.errorText ?? ''}`); } catch {} });
  page.on('popup', (p) => __oobHook(p, items));
};
test.beforeEach(async ({ page }, testInfo) => {
  try {
    const items = [];
    __oobStore.set(testInfo.testId, items);
    __oobHook(page, items);
  } catch { /* 기록 실패는 무시 */ }
});
test.afterEach(async ({}, testInfo) => {
  try {
    const items = __oobStore.get(testInfo.testId) ?? [];
    __oobStore.delete(testInfo.testId);
    const seen = new Set();
    const uniq = items.filter((i) => { const k = `${i.kind}|${i.summary}`; return seen.has(k) ? false : (seen.add(k), true); });
    if (!uniq.length) return;
    const title = __oobCut(testInfo.title);
    for (const i of uniq) console.log(`[기준 밖] ${title} | ${i.kind} | ${i.summary}`);
    await testInfo.attach('기준 밖 관찰', { body: JSON.stringify({ test: testInfo.title, items: uniq }, null, 2), contentType: 'application/json' });
  } catch { /* 기록 실패는 무시 */ }
});
// ── 끝 ──

// 시나리오 형식: 동작 확인 → 판정. 판정 전에 "동작이 실제로 일어났는가"를 먼저 단정한다.
// (입력이 칸에 안 들어간 채 같은 버튼을 눌러 직전과 같은 결과를 PASS로 적는 일을 막는다.)
test('AC-1 <인수 조건 한 줄>', async ({ page }) => {
  // Given
  await page.goto('/');
  // When — 동작 확인: 입력은 값이 들어갔는지 단정하고, 클릭은 그 클릭이 만든 요청을 확인한다
  const name = page.getByLabel('이름');
  await name.fill('홍길동');
  await expect(name).toHaveValue('홍길동');
  const [saveResponse] = await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/save') && r.request().method() === 'POST'), // 동작 전에 건다
    page.getByRole('button', { name: '저장' }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);
  // Then — 판정: 보이는 요소만 단정한다(toBeVisible / toHaveText)
  await expect(page.getByText('저장 완료')).toBeVisible();
});

// 부정 경로: 전후 비교. 동작 전에는 안 보이고, 동작 뒤에 보인다.
test('AC-1-neg <부정 경로: 잘못된 입력 / 권한 없음 / 응답 실패>', async ({ page }) => {
  await page.route('**/api/save', (route) => route.fulfill({ status: 500, body: '{}' }));
  await page.goto('/');
  const error = page.getByText('문제가 발생했습니다');
  await expect(error).not.toBeVisible(); // 전: 동작 전에는 오류가 보이지 않는다
  const [saveResponse] = await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/save')),
    page.getByRole('button', { name: '저장' }).click(),
  ]);
  expect(saveResponse.status()).toBe(500); // 동작 확인: 클릭이 요청을 만들었다
  await expect(error).toBeVisible(); // 후: 동작 뒤에 보인다
});
