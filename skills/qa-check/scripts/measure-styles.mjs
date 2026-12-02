#!/usr/bin/env node
// style 역할 5단계(구현 값)·7단계(FAIL 증거) 배치 러너. 측정 계획 JSON 하나를 headless Chromium 으로 1회 실행한다.
//   node measure-styles.mjs --plan <plan.json> --out <style-actual-*.json>     측정 → ActualTarget[] 저장
//   node measure-styles.mjs --plan <plan.json> --screenshots-only               상태만 재현해 plan 의 screenshots 만 찍는다(측정·저장 없음)
//   --headed  창을 띄워 실행한다(진단용). headless 는 글자 폭이 headed 와 1/64px 안에서 달라 레이아웃 박스 소수점이 다를 수 있다
// 값은 computed-style.snippet.js · layout-boxes.snippet.js 를 style.md 5단계와 같은 규칙으로 치환해 실행한 결과 그대로다
// (단계 모드 browser_evaluate 와 같은 값). Playwright 는 하네스 러너(~/.claude/tools/playwright-runner, 환경 변수
// QA_PLAYWRIGHT_RUNNER 로 바꿀 수 있다)의 것만 절대 경로로 import 한다. 프로젝트의 Playwright 는 쓰지 않는다.
//
// 계획 JSON (상대 경로는 계획 파일이 있는 디렉터리 기준):
// {
//   "app": "http://…",                         필수. 절대 URL(file:// 포함)
//   "design": "../style-design-<sha7>.json",   선택. target 의 props·layout 을 비워 두면 여기의 같은 target 에서 가져온다
//   "viewports": ["1280x800", "375x812"],      선택. 기본값이 이것. target.viewport 가 없는 target 을 잴 뷰포트
//   "auth": { "storageState": "auth-state.json" },  선택. Playwright storageState 파일
//   "permissions": ["clipboard-read"],          선택. 컨텍스트에 부여할 권한(app 의 origin)
//   "setup": [<step>…],                         선택. 뷰포트마다 페이지를 연 직후 1회
//   "states": [                                 필수. 순서대로 실행한다. 한 뷰포트 안에서 앞 상태가 만든 화면을 이어 쓴다
//     { "name": "복사 전",
//       "setup": [<step>…],                     선택. 이 상태를 만드는 동작. 끝나면 곧바로 이 상태의 target 을 한 번에 잰다
//       "targets": [{ "target", "selector", "props"?: [키…], "viewport"?: "WxH",
//                     "layout"?: { "viewport": "WxH" | null, "nodes": { key: 루트 기준 selector } },
//                     "pseudo"?: { 속성: "::placeholder" | "::before" | "::after" } }],
//       "screenshots": [{ "selector", "file": "x.png", "viewport"?: "WxH" }] }   --screenshots-only 일 때만 찍는다
//   ]
// }
// step(하나에 동작 하나): {click: sel} {fill: sel, value} {press: key, selector?} {hover: sel} {scroll: sel}
//   {waitFor: sel, state?: visible|hidden|attached|detached} {wait: ms} {eval: "페이지에서 실행할 JS 식(Promise 면 기다린다)"}
//   click·fill·hover 는 Playwright 실제 입력이고 selector 가 여러 요소와 맞으면 오류다(strict).
// 출력 순서: 뷰포트 → 상태 → target. stdout 에는 요약만 쓴다(값은 --out 파일에만).
// exit: 0 성공 · 1 실행 중 실패(이동·동작·평가) · 2 계획·인자 오류 · 3 러너나 브라우저가 없다(단계 모드로 대체한다. 다른 대체 사유는 배치로 재현할 수 없는 로그인뿐이다, style.md 5단계)
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
export const DEFAULT_VIEWPORTS = Object.freeze(['1280x800', '375x812']);
const NO_MOTION_ID = '__qa_check_no_motion';
const NO_MOTION_CSS = '*,*::before,*::after{transition:none!important;animation:none!important;caret-color:transparent!important}';
const STEP_KINDS = ['click', 'fill', 'press', 'hover', 'scroll', 'waitFor', 'wait', 'eval'];
const STEP_TIMEOUT_MS = 10_000;

class PlanError extends Error {}
class RunnerMissing extends Error {}

const fail = (msg) => { throw new PlanError(msg); };
const isObj = (v) => typeof v === 'object' && v !== null && !Array.isArray(v);
const VIEWPORT_RE = /^(\d+)x(\d+)$/;
const checkViewport = (v, where) => (typeof v === 'string' && VIEWPORT_RE.test(v) ? v : fail(`${where}: viewport must be "WxH" (e.g. "375x812"), got ${JSON.stringify(v)}`));
const viewportSize = (v) => { const [, w, h] = VIEWPORT_RE.exec(v); return { width: Number(w), height: Number(h) }; };

// ---- 스니펫 치환: style.md 5단계와 같다(함수 치환이라 JSON 안의 `$` 가 replace 패턴으로 해석되지 않는다) ----
const snippet = (name) => readFileSync(join(HERE, name), 'utf8');
export function fillStyleSnippet(src, selector, props, pseudo = {}) {
  return src
    .replace('__SELECTOR_JSON__', () => JSON.stringify(selector))
    .replace('__PROPS_JSON__', () => JSON.stringify(props))
    .replace('__PSEUDO_JSON__', () => JSON.stringify(pseudo));
}
export function fillLayoutSnippet(src, selector, nodes) {
  return src
    .replace('__SELECTOR_JSON__', () => JSON.stringify(selector))
    .replace('__NODES_JSON__', () => JSON.stringify(nodes));
}

function checkStep(step, where) {
  if (!isObj(step)) fail(`${where}: step must be an object`);
  const kinds = STEP_KINDS.filter((k) => Object.hasOwn(step, k));
  if (kinds.length !== 1) fail(`${where}: step needs exactly one of ${STEP_KINDS.join(', ')} (got ${JSON.stringify(Object.keys(step))})`);
  const [kind] = kinds;
  const extra = { fill: ['value'], press: ['selector'], waitFor: ['state'] }[kind] ?? [];
  for (const k of Object.keys(step)) if (k !== kind && !extra.includes(k)) fail(`${where}: unknown key '${k}' in ${kind} step`);
  if (kind === 'wait') {
    if (!Number.isFinite(step.wait) || step.wait < 0) fail(`${where}: wait must be milliseconds`);
  } else if (typeof step[kind] !== 'string' || step[kind] === '') fail(`${where}: ${kind} must be a non-empty string`);
  if (kind === 'fill' && typeof step.value !== 'string') fail(`${where}: fill needs a string value`);
  if (kind === 'waitFor' && step.state !== undefined && !['visible', 'hidden', 'attached', 'detached'].includes(step.state)) fail(`${where}: waitFor state must be visible|hidden|attached|detached`);
  if (kind === 'press' && step.selector !== undefined && typeof step.selector !== 'string') fail(`${where}: press selector must be a string`);
  return step;
}

function loadDesign(path) {
  let data;
  try { data = JSON.parse(readFileSync(path, 'utf8')); } catch (e) { fail(`design ${path}: ${e.message}`); }
  if (!Array.isArray(data)) fail(`design ${path}: must be a DesignTarget[] array`);
  return new Map(data.map((d) => [d?.target, d]));
}

// 계획을 검사하고 실행 형태로 바꾼다. props·layout 을 비운 target 은 design 의 같은 target 에서 채운다.
export function normalizePlan(raw, baseDir = process.cwd()) {
  if (!isObj(raw)) fail('plan must be a JSON object');
  const known = ['app', 'design', 'viewports', 'auth', 'permissions', 'setup', 'states'];
  for (const k of Object.keys(raw)) if (!known.includes(k)) fail(`plan: unknown key '${k}'`);
  const at = (p) => (isAbsolute(p) ? p : resolve(baseDir, p));
  let app;
  try { app = new URL(raw.app).href; } catch { fail(`plan.app must be an absolute URL, got ${JSON.stringify(raw.app)}`); }
  const viewports = raw.viewports === undefined ? [...DEFAULT_VIEWPORTS] : raw.viewports;
  if (!Array.isArray(viewports) || viewports.length === 0) fail('plan.viewports must be a non-empty array');
  viewports.forEach((v, i) => checkViewport(v, `plan.viewports[${i}]`));
  const design = raw.design === undefined ? null : loadDesign(at(raw.design));
  let storageState;
  if (raw.auth !== undefined) {
    if (!isObj(raw.auth) || Object.keys(raw.auth).some((k) => k !== 'storageState') || typeof raw.auth.storageState !== 'string') fail('plan.auth must be { "storageState": "<file>" }');
    storageState = at(raw.auth.storageState);
    if (!existsSync(storageState)) fail(`plan.auth.storageState not found: ${storageState}`);
  }
  const permissions = raw.permissions ?? [];
  if (!Array.isArray(permissions) || permissions.some((p) => typeof p !== 'string')) fail('plan.permissions must be an array of strings');
  const steps = (list, where) => {
    if (list === undefined) return [];
    if (!Array.isArray(list)) fail(`${where} must be an array of steps`);
    return list.map((s, i) => checkStep(s, `${where}[${i}]`));
  };
  if (!Array.isArray(raw.states) || raw.states.length === 0) fail('plan.states must be a non-empty array');
  const names = new Set();
  const states = raw.states.map((s, si) => {
    const where = `states[${si}]`;
    if (!isObj(s)) fail(`${where} must be an object`);
    for (const k of Object.keys(s)) if (!['name', 'setup', 'targets', 'screenshots'].includes(k)) fail(`${where}: unknown key '${k}'`);
    const targets = (s.targets ?? []).map((t, ti) => {
      const tw = `${where}.targets[${ti}]`;
      if (!isObj(t)) fail(`${tw} must be an object`);
      for (const k of Object.keys(t)) if (!['target', 'selector', 'props', 'viewport', 'layout', 'pseudo'].includes(k)) fail(`${tw}: unknown key '${k}'`);
      if (typeof t.target !== 'string' || t.target === '') fail(`${tw}.target must be a non-empty string`);
      if (typeof t.selector !== 'string' || t.selector === '') fail(`${tw}.selector must be a non-empty string`);
      if (names.has(t.target)) fail(`${tw}: target '${t.target}' appears twice — give each state's targets their own names`);
      names.add(t.target);
      const d = design?.get(t.target);
      let props = t.props;
      if (props === undefined) {
        if (!d) fail(`${tw}: no props and no design target '${t.target}'${design ? '' : ' (plan.design not set)'}`);
        props = Object.keys(d.props ?? {});
      }
      if (!Array.isArray(props) || props.some((p) => typeof p !== 'string')) fail(`${tw}.props must be an array of CSS property names`);
      let layout = t.layout;
      if (layout === undefined && d?.layout) {
        layout = { viewport: d.layout.viewport ?? null, nodes: Object.fromEntries(Object.entries(d.layout.nodes ?? {}).map(([k, n]) => [k, n?.selector])) };
      }
      if (layout !== undefined && layout !== null) {
        if (!isObj(layout) || !isObj(layout.nodes)) fail(`${tw}.layout must be { viewport, nodes: { key: selector } }`);
        for (const [k, sel] of Object.entries(layout.nodes)) if (typeof sel !== 'string') fail(`${tw}.layout.nodes.${k} must be a selector string ('' = root)`);
        if (layout.viewport !== null) checkViewport(layout.viewport, `${tw}.layout`);
      }
      const pseudo = t.pseudo ?? {};
      if (!isObj(pseudo)) fail(`${tw}.pseudo must be an object of property → pseudo-element`);
      for (const [p, pe] of Object.entries(pseudo)) {
        if (!['::placeholder', '::before', '::after'].includes(pe)) fail(`${tw}.pseudo.${p} must be ::placeholder, ::before or ::after`);
        if (!props.includes(p)) fail(`${tw}.pseudo.${p}: '${p}' is not in this target's props`);
      }
      const vps = t.viewport === undefined ? viewports : [checkViewport(t.viewport, tw)];
      const layoutViewport = layout?.viewport ?? null;
      if (layoutViewport !== null && !vps.includes(layoutViewport)) fail(`${tw}: layout.viewport ${layoutViewport} is not measured for this target (${vps.join(', ')}) — set target.viewport or plan.viewports`);
      return { target: t.target, selector: t.selector, props, pseudo, viewports: vps, layout: layoutViewport === null ? null : { viewport: layoutViewport, nodes: layout.nodes } };
    });
    const runVps = new Set([...viewports, ...targets.flatMap((t) => t.viewports)]);
    const screenshots = (s.screenshots ?? []).map((sh, i) => {
      const sw = `${where}.screenshots[${i}]`;
      if (!isObj(sh) || typeof sh.selector !== 'string' || typeof sh.file !== 'string' || !sh.file.endsWith('.png')) fail(`${sw} must be { selector, file: "<name>.png", viewport? }`);
      for (const k of Object.keys(sh)) if (!['selector', 'file', 'viewport'].includes(k)) fail(`${sw}: unknown key '${k}'`);
      let vp = sh.viewport;
      if (vp === undefined) {
        if (runVps.size !== 1) fail(`${sw}: viewport is required when the plan runs more than one viewport`);
        [vp] = runVps;
      }
      return { selector: sh.selector, file: at(sh.file), viewport: checkViewport(vp, sw) };
    });
    return { name: typeof s.name === 'string' ? s.name : `state ${si + 1}`, setup: steps(s.setup, `${where}.setup`), targets, screenshots };
  });
  const runViewports = [...new Set([...viewports, ...states.flatMap((s) => [...s.targets.flatMap((t) => t.viewports), ...s.screenshots.map((sh) => sh.viewport)])])];
  return { app, viewports: runViewports, storageState, permissions, setup: steps(raw.setup, 'plan.setup'), states };
}

async function runStep(page, step) {
  if (step.click !== undefined) return page.locator(step.click).click();
  if (step.fill !== undefined) return page.locator(step.fill).fill(step.value);
  if (step.press !== undefined) return step.selector === undefined ? page.keyboard.press(step.press) : page.locator(step.selector).press(step.press);
  if (step.hover !== undefined) return page.locator(step.hover).hover();
  if (step.scroll !== undefined) return page.locator(step.scroll).scrollIntoViewIfNeeded();
  if (step.waitFor !== undefined) return page.locator(step.waitFor).waitFor({ state: step.state ?? 'visible' });
  if (step.wait !== undefined) return page.waitForTimeout(step.wait);
  return page.evaluate(step.eval);
}

async function runSteps(page, steps, where) {
  for (const [i, step] of steps.entries()) {
    try {
      await runStep(page, step);
    } catch (e) {
      throw new Error(`${where}[${i}] ${JSON.stringify(step)}: ${e.message.split('\n')[0]}`);
    }
  }
}

// 페이지를 다시 읽었으면(동작이 이동을 일으켰으면) 주입이 사라지므로 잴 때마다 확인한다. 웹 글꼴도 다시 기다린다.
const prepare = (page) => page.evaluate(`(async () => {
  if (!document.getElementById(${JSON.stringify(NO_MOTION_ID)})) {
    const s = document.createElement('style');
    s.id = ${JSON.stringify(NO_MOTION_ID)};
    s.textContent = ${JSON.stringify(NO_MOTION_CSS)};
    document.head.appendChild(s);
  }
  await document.fonts.ready;
})()`);

// 한 상태의 target 을 evaluate 한 번으로 모두 잰다 — 짧게만 유지되는 상태(복사 직후 500ms 등)를 놓치지 않게 하기 위해서다.
async function measureState(page, targets, viewport, src) {
  const calls = [];
  for (const t of targets) {
    calls.push(`(${fillStyleSnippet(src.style, t.selector, t.props, t.pseudo)})()`);
    if (t.layout?.viewport === viewport) calls.push(`(${fillLayoutSnippet(src.layout, t.selector, t.layout.nodes)})()`);
  }
  const out = await page.evaluate(`[${calls.join(',\n')}]`);
  let i = 0;
  return targets.map((t) => {
    const s = out[i++];
    const entry = { target: t.target, viewport, selector: s.selector, count: s.count, rootFontSize: s.rootFontSize, samples: s.samples, unsupported: s.unsupported };
    if (t.layout?.viewport === viewport) {
      const l = out[i++];
      if (l.rootFound) entry.boxes = l.boxes;
      else entry.rootFound = false;
    }
    return entry;
  });
}

async function loadPlaywright() {
  const runner = process.env.QA_PLAYWRIGHT_RUNNER || join(homedir(), '.claude', 'tools', 'playwright-runner');
  const entry = join(runner, 'node_modules', 'playwright', 'index.mjs');
  if (!existsSync(entry)) throw new RunnerMissing(`playwright not found at ${entry} (install: cd ${runner} && npm install && npx playwright install chromium)`);
  return import(pathToFileURL(entry).href);
}

// 계획을 실행한다. 반환: { actual: ActualTarget[], log: string[], shots: string[] }
export async function runPlan(plan, { screenshotsOnly = false, headed = false } = {}) {
  const { chromium } = await loadPlaywright();
  let browser;
  try {
    browser = await chromium.launch({ headless: !headed });
  } catch (e) {
    if (/Executable doesn't exist|browserType\.launch.*install/i.test(e.message)) throw new RunnerMissing(e.message.split('\n')[0]);
    throw e;
  }
  const src = { style: snippet('computed-style.snippet.js'), layout: snippet('layout-boxes.snippet.js') };
  const actual = [];
  const log = [];
  const shots = [];
  try {
    for (const vp of plan.viewports) {
      const work = (s) => (screenshotsOnly ? s.screenshots.some((sh) => sh.viewport === vp) : s.targets.some((t) => t.viewports.includes(vp)));
      const last = plan.states.findLastIndex(work);
      if (last < 0) continue;
      const context = await browser.newContext({ viewport: viewportSize(vp), ...(plan.storageState ? { storageState: plan.storageState } : {}) });
      try {
        if (plan.permissions.length) await context.grantPermissions(plan.permissions, { origin: new URL(plan.app).origin });
        const page = await context.newPage();
        page.setDefaultTimeout(STEP_TIMEOUT_MS);
        await page.goto(plan.app, { waitUntil: 'load' });
        await prepare(page);
        await runSteps(page, plan.setup, `@${vp} plan.setup`);
        for (const [si, state] of plan.states.slice(0, last + 1).entries()) {
          await runSteps(page, state.setup, `@${vp} states[${si}].setup`);
          if (!screenshotsOnly) {
            const targets = state.targets.filter((t) => t.viewports.includes(vp));
            if (targets.length) {
              await prepare(page);
              let entries;
              try {
                entries = await measureState(page, targets, vp, src);
              } catch (e) {
                throw new Error(`@${vp} states[${si}] measure: ${e.message.split('\n')[0]}`);
              }
              actual.push(...entries);
              log.push(`@${vp} ${state.name}: ${entries.map((e) => summarize(e)).join(', ')}`);
            }
          } else {
            for (const sh of state.screenshots.filter((x) => x.viewport === vp)) {
              await prepare(page);
              try {
                await page.locator(sh.selector).screenshot({ path: sh.file, animations: 'disabled' });
              } catch (e) {
                throw new Error(`@${vp} states[${si}] screenshot ${sh.selector}: ${e.message.split('\n')[0]}`);
              }
              shots.push(sh.file);
              log.push(`@${vp} ${state.name}: screenshot ${sh.file}`);
            }
          }
        }
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
  return { actual, log, shots };
}

// stdout 요약: 판정에 앞서 다시 잴 필요가 있는 것(0개 일치·루트 없음·24개 밖 키·보이지 않는 pseudo)만 드러낸다.
function summarize(e) {
  const notes = [];
  if (e.count !== 1) notes.push(`count ${e.count}`);
  if (e.rootFound === false) notes.push('layout root not found');
  if (e.boxes) {
    const missing = Object.entries(e.boxes).filter(([, b]) => b === null).map(([k]) => k);
    const zero = Object.entries(e.boxes).filter(([, b]) => b && b[2] === 0 && b[3] === 0).map(([k]) => k);
    if (missing.length) notes.push(`boxes missing: ${missing.join(' ')}`);
    if (zero.length) notes.push(`boxes 0x0: ${zero.join(' ')}`);
  }
  if (e.unsupported.length) notes.push(`unsupported: ${e.unsupported.join(' ')}`);
  const hidden = e.samples.flatMap((s) => Object.entries(s.pseudo ?? {}).filter(([, n]) => !n.shown).map(([p, n]) => `${p}${n.from}`));
  if (hidden.length) notes.push(`pseudo not shown: ${[...new Set(hidden)].join(' ')}`);
  return notes.length ? `${e.target} (${notes.join('; ')})` : e.target;
}

function parseArgs(argv) {
  const flags = { plan: null, out: null, screenshotsOnly: false, headed: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--screenshots-only') flags.screenshotsOnly = true;
    else if (a === '--headed') flags.headed = true;
    else if (a === '--plan' || a === '--out') {
      if (argv[i + 1] === undefined) fail(`${a} needs a value`);
      flags[a.slice(2)] = argv[++i];
    } else fail(`unknown option: ${a}`);
  }
  if (!flags.plan) fail('usage: measure-styles.mjs --plan <plan.json> (--out <style-actual.json> | --screenshots-only)');
  if (flags.screenshotsOnly === Boolean(flags.out)) fail('give exactly one of --out <file> or --screenshots-only');
  return flags;
}

async function main(argv) {
  const flags = parseArgs(argv);
  const planPath = resolve(flags.plan);
  let raw;
  try { raw = JSON.parse(readFileSync(planPath, 'utf8')); } catch (e) { fail(`plan ${planPath}: ${e.message}`); }
  const plan = normalizePlan(raw, dirname(planPath));
  const started = Date.now();
  const { actual, log, shots } = await runPlan(plan, { screenshotsOnly: flags.screenshotsOnly, headed: flags.headed });
  if (!flags.screenshotsOnly) writeFileSync(resolve(flags.out), JSON.stringify(actual, null, 2));
  for (const line of log) process.stdout.write(`${line}\n`);
  const what = flags.screenshotsOnly ? `${shots.length} screenshots` : `${actual.length} entries → ${resolve(flags.out)}`;
  process.stdout.write(`measure-styles: ${what} (${plan.viewports.join(', ')}, ${flags.headed ? 'headed' : 'headless'}, ${Date.now() - started}ms)\n`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch((e) => {
    process.stderr.write(`measure-styles: ${e.message}\n`);
    process.exit(e instanceof PlanError ? 2 : e instanceof RunnerMissing ? 3 : 1);
  });
}
