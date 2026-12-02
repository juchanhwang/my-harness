() => {
  // 구현 쪽 computed style 추출기. 자리표시자 세 개를 치환한 뒤 전체를 함수로 실행한다
  // (배치 모드는 measure-styles.mjs 가 치환·실행하고, 단계 모드는 Playwright MCP browser_evaluate 의 function 인자로 넘긴다).
  //   selector 상수 자리 → JSON.stringify(selector)
  //   requested 상수 자리 → JSON.stringify(그 target 의 디자인 props 키 배열)
  //   pseudo 상수 자리 → JSON.stringify(그 target 의 pseudo 맵, 없으면 {}) — { 속성: '::placeholder' | '::before' | '::after' }
  // 결과가 모델 컨텍스트를 거치므로 디자인에 있는 속성만 읽는다(요청 ∩ PROPS). 빈 배열이면 아무것도 읽지 않는다.
  // PROPS 는 허용 목록이다. 브라우저 코드라 import 하지 않고 compare-styles.mjs 의 PROPS 를 복제하며, 테스트가 두 목록의 일치를 검사한다.
  const PROPS = [
    'background-color', 'color', 'border-top-color', 'border-right-color', 'border-bottom-color', 'border-left-color',
    'font-family', 'font-size', 'font-weight', 'line-height', 'letter-spacing',
    'padding-top', 'padding-right', 'padding-bottom', 'padding-left', 'row-gap', 'column-gap',
    'border-top-left-radius', 'border-top-right-radius', 'border-bottom-right-radius', 'border-bottom-left-radius',
    'box-shadow', 'text-shadow',
    'opacity',
  ];
  // 디자인의 line-height % 를 디자인 font-size 없이 풀 때 compare-styles.mjs 가 구현의 font-size 를 쓴다. 그래서 함께 읽는다.
  const NEEDS = new Map([['line-height', ['font-size']]]);
  // pseudo 맵에 적은 속성은 요소 대신 그 pseudo-element 에서 읽는다(빈 입력칸의 글자색 = ::placeholder 의 color).
  // 그 pseudo-element 가 화면에 없으면(값이 든 칸, content 가 none) 값을 props 에 넣지 않는다 — compare-styles.mjs 가
  // 「actual value missing」으로 blocked 를 만든다. 보이지 않는 글자의 색으로 PASS 하지 않게 하기 위해서다.
  const PSEUDOS = ['::placeholder', '::before', '::after'];
  const selector = __SELECTOR_JSON__;
  const requested = __PROPS_JSON__;
  const pseudo = __PSEUDO_JSON__;
  if (!Array.isArray(requested)) throw new TypeError('requested props must be a JSON array of CSS property names');
  if (typeof pseudo !== 'object' || pseudo === null || Array.isArray(pseudo)) throw new TypeError('pseudo must be a JSON object of property → pseudo-element');
  for (const [p, pe] of Object.entries(pseudo)) {
    if (!PSEUDOS.includes(pe)) throw new TypeError(`pseudo for '${p}' must be one of ${PSEUDOS.join(', ')}`);
  }
  const wanted = new Set(requested);
  for (const p of requested) for (const dep of NEEDS.get(p) ?? []) wanted.add(dep);
  const read = PROPS.filter((p) => wanted.has(p));
  const unsupported = [...new Set(requested.filter((p) => !PROPS.includes(p)))];
  const els = Array.from(document.querySelectorAll(selector));
  const rootFontSize = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const shown = (el, pe, pcs) => (pe === '::placeholder' ? el.matches(':placeholder-shown') : !['none', 'normal'].includes(pcs.getPropertyValue('content')));
  const samples = els.map((el, index) => {
    const cs = getComputedStyle(el);
    const props = {};
    const notes = {};
    for (const p of read) {
      const pe = pseudo[p];
      if (pe === undefined) {
        props[p] = cs.getPropertyValue(p);
        continue;
      }
      const pcs = getComputedStyle(el, pe);
      const isShown = shown(el, pe, pcs);
      notes[p] = { from: pe, shown: isShown, own: cs.getPropertyValue(p) };
      if (isShown) props[p] = pcs.getPropertyValue(p);
    }
    return Object.keys(notes).length ? { index, props, pseudo: notes } : { index, props };
  });
  return { selector, count: els.length, rootFontSize, samples, unsupported };
}
