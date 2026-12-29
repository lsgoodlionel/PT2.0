async function showTreePosition() {
  const nodes = await fetch('/trial/tree').then(r => r.json());
  const params = new URLSearchParams(location.search);
  const id = params.get('tree') || params.get('node') || 'c.slab';
  const current = nodes[id];
  if (!current) throw Error('未找到此节点');
  const panel = document.createElement('section');
  panel.id = 'structure';
  const element = (tag, text) => Object.assign(document.createElement(tag), {textContent:text});
  const link = key => {
    const anchor = element('a', nodes[key].name);
    anchor.href = '?tree=' + encodeURIComponent(key);
    return anchor;
  };
  function paths(key) {
    return nodes[key].parents.length ? nodes[key].parents.flatMap(p => paths(p).map(path => [...path,key])) : [[key]];
  }
  panel.append(element('h2','在世界树中的位置'));
  for (const path of paths(id)) {
    const line = element('p','');
    for (const key of path) {
      if (line.childNodes.length) line.append(' › ');
      line.append(link(key));
    }
    panel.append(line);
  }
  function group(name, keys) {
    if (!keys.length) return;
    const line = element('p','');
    line.append(element('b',name+'　'));
    keys.forEach((key,i) => {if (i) line.append(' · '); line.append(link(key))});
    panel.append(line);
  }
  const entries = Object.entries(nodes);
  group('下一级',entries.filter(([,v]) => v.parents.includes(id)).map(([k])=>k));
  group('同目录',entries.filter(([k,v]) => k!==id && v.parents.some(p=>current.parents.includes(p))).map(([k])=>k));
  const edges = [
    ['c.body','c.steel.sheet','车身使用钢板','http://localhost:43005/'],
    ['c.steel.sheet','c.hot.rolling','热轧板材的生产工艺','http://localhost:43006/']
  ];
  for (const [from,to,label,base] of edges) {
    if (![from,to].includes(id)) continue;
    if (base.includes('43006') && !(await fetch('/trial/g02-state').then(r=>r.json()).then(d=>d.state==='approved_internal').catch(()=>false))) continue;
    const line = element('p','关联知识　'), a = element('a',label+' · '+nodes[id===from?to:from].name);
    a.href = base+'?node='+(id===from?to:from); line.append(a);panel.append(line);
  }
  const route = ['c.casting','c.slab','c.hot.rolling','c.steel.sheet'];
  const at = route.indexOf(id);
  if (at >= 0) {
    const active = await fetch('/trial/edge').then(r=>r.json()).then(v=>v.state==='approved_internal');
    if (active) {
      const flow = element('div','');
      flow.append(element('h2','连铸板坯工艺路线'));
      if (id==='c.casting') {
        const line=element('p','上游输入　'), input=element('a','液态钢 · 工艺说明');
        input.href='http://localhost:43009/?node=c.casting#model'; line.append(input);flow.append(line);
      }
      for (const [offset,label] of [[-1,'上游'],[1,'下游']]) {
        const next = route[at+offset];
        if (!next) continue;
        const line=element('p',label+'　'), a=link(next);
        if (next==='c.steel.sheet') a.href='http://localhost:43006/?node=c.steel.sheet';
        if (next==='c.hot.rolling') a.href='http://localhost:43007/?node=c.hot.rolling';
        if (next==='c.slab'||next==='c.casting') a.href='?node='+next;
        line.append(a);flow.append(line);
        if(next==='c.casting') line.append('（连铸板坯的生产工序）');
      }
      panel.append(flow);
    }
  }
  if (params.has('tree')) {
    document.querySelector('main').replaceChildren(element('nav','世界树 / 结构浏览'),element('h1',current.name),element('small',id),element('p',current.summary||''),panel);
    document.title=current.name+' · 世界树';
  } else document.querySelector('.edge').after(panel);
}
showTreePosition().catch(e=>{document.getElementById('msg').textContent=e.message});
