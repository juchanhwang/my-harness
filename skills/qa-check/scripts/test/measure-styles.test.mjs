import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { PROPS } from '../compare-styles.mjs';
import { fillLayoutSnippet, fillStyleSnippet, normalizePlan, runPlan } from '../measure-styles.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const SCRIPTS = join(HERE, '..');
const CLI = join(SCRIPTS, 'measure-styles.mjs');
const COMPARE = join(SCRIPTS, 'compare-styles.mjs');
const EVAL_FILES = join(SCRIPTS, '..', 'evals', 'files');
const APP = pathToFileURL(join(EVAL_FILES, 'app', 'index.html')).href;
const MOCKUP = pathToFileURL(join(EVAL_FILES, 'mockup.html')).href;
const DESIGN = join(EVAL_FILES, 'design-values.json'); // target 'button-medium' 의 Figma 값(props 17개, layout 없음)
const RUNNER_ENTRY = join(homedir(), '.claude', 'tools', 'playwright-runner', 'node_modules', 'playwright', 'index.mjs');
const browserTest = existsSync(RUNNER_ENTRY) ? test : test.skip; // 러너가 없으면 브라우저 테스트만 건너뛴다

const tmp = () => mkdtempSync(join(tmpdir(), 'measure-styles-'));
const write = (dir, name, data) => { const p = join(dir, name); writeFileSync(p, typeof data === 'string' ? data : JSON.stringify(data)); return p; };
const cli = (args, env = {}) => spawnSync('node', [CLI, ...args], { encoding: 'utf8', env: { ...process.env, ...env } });
const planErr = (raw, baseDir) => assert.throws(() => normalizePlan(raw, baseDir));
const designProps = () => Object.keys(JSON.parse(readFileSync(DESIGN, 'utf8'))[0].props);

// 단계 모드(browser_evaluate)와 같은 일: 치환한 스니펫을 새 페이지에서 그대로 실행한다.
async function evaluateDirect(url, viewport, source) {
  const { chromium } = await import(pathToFileURL(RUNNER_ENTRY).href);
  const browser = await chromium.launch({ headless: true });
  try {
    const [width, height] = viewport.split('x').map(Number);
    const page = await browser.newPage({ viewport: { width, height } });
    await page.goto(url);
    return await page.evaluate(`(${source})()`);
  } finally {
    await browser.close();
  }
}

// ---- 계획 검사(브라우저 없음) ----

test('plan: targets without props take the design target’s keys and layout; viewports default to 1280x800 and 375x812', () => {
  const dir = tmp();
  write(dir, 'design.json', [{ target: 'card', source: 'test', props: { color: '#000', 'padding-top': 8 },
    layout: { viewport: '375x812', nodes: { root: { figmaId: '1:1', selector: '', box: [0, 0, 10, 10], compare: [] }, t: { figmaId: '1:2', selector: '.t', box: [0, 0, 1, 1], compare: ['h'] } }, groups: [] } }]);
  const plan = normalizePlan({ app: APP, design: 'design.json', states: [{ targets: [{ target: 'card', selector: '.card' }] }] }, dir);
  assert.deepEqual(plan.viewports, ['1280x800', '375x812']);
  const [t] = plan.states[0].targets;
  assert.deepEqual([t.props, t.viewports, t.layout], [['color', 'padding-top'], ['1280x800', '375x812'], { viewport: '375x812', nodes: { root: '', t: '.t' } }]);
});

test('plan: explicit props win over the design; a target missing from both is an error', () => {
  const plan = normalizePlan({ app: APP, design: DESIGN, states: [{ targets: [{ target: 'button-medium', selector: '.btn', props: ['opacity'] }] }] });
  assert.deepEqual(plan.states[0].targets[0].props, ['opacity']);
  planErr({ app: APP, design: DESIGN, states: [{ targets: [{ target: 'nope', selector: '.x' }] }] });
  planErr({ app: APP, states: [{ targets: [{ target: 'nope', selector: '.x' }] }] });
});

test('plan: malformed input is rejected before any browser starts', () => {
  const t = { target: 'a', selector: '.a', props: ['color'] };
  for (const raw of [
    { app: 'index.html', states: [{ targets: [t] }] }, // 상대 URL
    { app: APP, states: [] },
    { app: APP, viewports: ['375'], states: [{ targets: [t] }] }, // WxH 아님
    { app: APP, states: [{ setup: [{ tap: '.a' }], targets: [t] }] }, // 모르는 동작
    { app: APP, states: [{ setup: [{ click: '.a', wait: 10 }], targets: [t] }] }, // 한 step 에 동작 둘
    { app: APP, states: [{ targets: [t, t] }] }, // 같은 target 이름 두 번
    { app: APP, states: [{ targets: [{ ...t, pseudo: { color: '::first-line' } }] }] },
    { app: APP, states: [{ targets: [{ ...t, pseudo: { opacity: '::placeholder' } }] }] }, // props 에 없는 속성
    { app: APP, states: [{ targets: [{ ...t, viewport: '375x812', layout: { viewport: '1280x800', nodes: { root: '' } } }] }] }, // 재지 않는 뷰포트의 레이아웃
    { app: APP, states: [{ targets: [t], screenshots: [{ selector: '.a', file: 'a.png' }] }] }, // 뷰포트 둘인데 스크린샷 뷰포트 없음
    { app: APP, auth: { storageState: 'missing-auth-state.json' }, states: [{ targets: [t] }] },
    { app: APP, extra: 1, states: [{ targets: [t] }] },
  ]) planErr(raw, tmp());
});

test('CLI: a bad plan exits 2, a missing runner exits 3 (falls back to step mode)', () => {
  const dir = tmp();
  const bad = write(dir, 'bad.json', { app: APP, states: [] });
  const r2 = cli(['--plan', bad, '--out', join(dir, 'out.json')]);
  assert.equal(r2.status, 2, r2.stderr);
  const good = write(dir, 'good.json', { app: APP, states: [{ targets: [{ target: 'b', selector: '.btn', props: ['color'] }] }] });
  const r3 = cli(['--plan', good, '--out', join(dir, 'out.json')], { QA_PLAYWRIGHT_RUNNER: dir });
  assert.equal(r3.status, 3, r3.stderr);
  assert.match(r3.stderr, /playwright not found/);
  assert.equal(existsSync(join(dir, 'out.json')), false);
});

// ---- 실제 브라우저(eval 픽스처 앱) ----

browserTest('values equal the step-mode snippet run, per viewport, in the ActualTarget shape; compare-styles reads the file', async () => {
  const props = designProps();
  const plan = normalizePlan({ app: APP, design: DESIGN, states: [{ targets: [{ target: 'button-medium', selector: '.btn' }] }] });
  const { actual } = await runPlan(plan);
  assert.deepEqual(actual.map((a) => [a.target, a.viewport]), [['button-medium', '1280x800'], ['button-medium', '375x812']]);
  const src = readFileSync(join(SCRIPTS, 'computed-style.snippet.js'), 'utf8');
  for (const a of actual) {
    const direct = await evaluateDirect(APP, a.viewport, fillStyleSnippet(src, '.btn', props));
    assert.deepEqual(a, { target: 'button-medium', viewport: a.viewport, ...direct });
  }
  const dir = tmp();
  const r = spawnSync('node', [COMPARE, '--design', DESIGN, '--actual', write(dir, 'actual.json', actual)], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  const doc = JSON.parse(r.stdout);
  assert.deepEqual(doc.blocked, []);
  // 픽스처 앱의 버튼은 배경 #6750A0 로 시안 #6750A4 와 다르다(ground-truth S1)
  const bg = doc.findings.filter((f) => f.property === 'background-color').map((f) => [f.viewport, f.expected, f.actual]);
  assert.deepEqual(bg, [['1280x800', '#6750A4', '#6750A0'], ['375x812', '#6750A4', '#6750A0']]);
});

browserTest('states run in order on one page: setup steps change what the next state measures', async () => {
  const plan = normalizePlan({
    app: APP,
    viewports: ['375x812'],
    states: [
      { name: 'empty', targets: [{ target: 'list-empty', selector: '#memo-list li', props: ['color'] }] },
      { name: 'added', setup: [{ fill: '#memo-input', value: '우유 사기' }, { click: '.btn' }, { waitFor: '#memo-list li' }],
        targets: [{ target: 'list-one', selector: '#memo-list li', props: ['color'] }] },
    ],
  });
  const { actual } = await runPlan(plan);
  assert.deepEqual(actual.map((a) => [a.target, a.count]), [['list-empty', 0], ['list-one', 1]]);
});

browserTest('pseudo ::placeholder: an empty field reports the placeholder colour; a filled field omits it so compare-styles blocks', async () => {
  const plan = normalizePlan({
    app: APP,
    viewports: ['375x812'],
    states: [
      { targets: [{ target: 'input-empty', selector: '#memo-input', props: ['color', 'font-size'], pseudo: { color: '::placeholder' } }] },
      { setup: [{ fill: '#memo-input', value: '메모' }], targets: [{ target: 'input-filled', selector: '#memo-input', props: ['color'], pseudo: { color: '::placeholder' } }] },
    ],
  });
  const { actual } = await runPlan(plan);
  const [empty, filled] = actual;
  const seen = await evaluateDirect(APP, '375x812', `() => { const el = document.querySelector('#memo-input');
    return { own: getComputedStyle(el).color, ph: getComputedStyle(el, '::placeholder').color }; }`);
  assert.notEqual(seen.own, seen.ph);
  assert.deepEqual(empty.samples[0], { index: 0, props: { color: seen.ph, 'font-size': '16px' }, pseudo: { color: { from: '::placeholder', shown: true, own: seen.own } } });
  assert.deepEqual(filled.samples[0], { index: 0, props: {}, pseudo: { color: { from: '::placeholder', shown: false, own: seen.own } } });
  const dir = tmp();
  const design = write(dir, 'design.json', [{ target: 'input-filled', source: 'test', props: { color: '#757575' } }]);
  const r = spawnSync('node', [COMPARE, '--design', design, '--actual', write(dir, 'actual.json', [filled])], { encoding: 'utf8' });
  const doc = JSON.parse(r.stdout);
  assert.deepEqual([doc.findings, doc.blocked.length], [[], 1]);
  assert.match(doc.blocked[0], /color: actual value missing/);
});

browserTest('layout boxes come from the design layout, only at layout.viewport, and equal the box snippet run directly', async () => {
  const dir = tmp();
  const nodes = { root: '', input: '#memo-input', btn: '.btn' };
  write(dir, 'design.json', [{ target: 'form', source: 'test', props: { 'column-gap': 8 },
    layout: { viewport: '375x812', nodes: Object.fromEntries(Object.entries(nodes).map(([k, s]) => [k, { figmaId: '1:1', selector: s, box: [0, 0, 1, 1], compare: ['h'] }])), groups: [] } }]);
  const plan = normalizePlan({ app: APP, design: 'design.json', states: [{ targets: [{ target: 'form', selector: '#memo-form' }] }] }, dir);
  const { actual } = await runPlan(plan);
  const at = Object.fromEntries(actual.map((a) => [a.viewport, a]));
  assert.equal(at['1280x800'].boxes, undefined);
  const direct = await evaluateDirect(APP, '375x812', fillLayoutSnippet(readFileSync(join(SCRIPTS, 'layout-boxes.snippet.js'), 'utf8'), '#memo-form', nodes));
  assert.deepEqual(at['375x812'].boxes, direct.boxes);
  assert.deepEqual(at['375x812'].boxes.root.slice(0, 2), [0, 0]);
});

browserTest('a layout root that is not on the page gives rootFound false and no boxes', async () => {
  const plan = normalizePlan({ app: APP, viewports: ['375x812'], states: [{ targets: [{ target: 'ghost', selector: '.ghost', props: [], layout: { viewport: '375x812', nodes: { root: '' } } }] }] });
  const [entry] = (await runPlan(plan)).actual;
  assert.deepEqual([entry.count, entry.rootFound, 'boxes' in entry], [0, false, false]);
});

browserTest('mockup page (file URL) with all 24 properties reads every one, for the design side of step 4', async () => {
  const plan = normalizePlan({ app: MOCKUP, viewports: ['1280x800'], states: [{ targets: [{ target: 'btn', selector: '.btn', props: [...PROPS] }] }] });
  const [entry] = (await runPlan(plan)).actual;
  assert.deepEqual([entry.count, entry.unsupported, Object.keys(entry.samples[0].props)], [1, [], [...PROPS]]);
});

browserTest('CLI: --out writes the ActualTarget file; --screenshots-only writes only the planned PNG; a failing step exits 1 naming it', () => {
  const dir = tmp();
  const plan = write(dir, 'plan.json', { app: APP, viewports: ['375x812'], states: [{ targets: [{ target: 'b', selector: '.btn', props: ['color'] }], screenshots: [{ selector: '.btn', file: 'shots-btn.png' }] }] });
  const out = join(dir, 'actual.json');
  const r = cli(['--plan', plan, '--out', out]);
  assert.equal(r.status, 0, r.stderr);
  assert.deepEqual(JSON.parse(readFileSync(out, 'utf8')).map((a) => [a.target, a.viewport, a.count]), [['b', '375x812', 1]]);
  assert.equal(existsSync(join(dir, 'shots-btn.png')), false); // 측정 실행은 스크린샷을 찍지 않는다
  const s = cli(['--plan', plan, '--screenshots-only']);
  assert.equal(s.status, 0, s.stderr);
  assert.deepEqual([...readFileSync(join(dir, 'shots-btn.png')).subarray(1, 4)].map((c) => String.fromCharCode(c)).join(''), 'PNG');
  const broken = write(dir, 'broken.json', { app: APP, viewports: ['375x812'], states: [{ setup: [{ eval: '(() => { throw new Error("boom"); })()' }], targets: [{ target: 'b', selector: '.btn', props: ['color'] }] }] });
  const f = cli(['--plan', broken, '--out', join(dir, 'never.json')]);
  assert.equal(f.status, 1, f.stderr);
  assert.match(f.stderr, /states\[0\]\.setup\[0\].*boom/);
  assert.equal(existsSync(join(dir, 'never.json')), false);
});
