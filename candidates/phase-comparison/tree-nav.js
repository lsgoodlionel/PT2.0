async function showTreePosition() {
  const nodes = await fetch('/trial/tree').then(r => r.json());
  const params = new URLSearchParams(location.search);
  const id = params.get('tree') || params.get('node') || 'c.casting';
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
  if (['c.casting','c.crude.steel'].includes(id)) {
    const panelTitle = element('h2','凝固前后的工艺位置');
    panel.append(panelTitle);
    const input = element('a','钢水进入结晶器'), output = element('a','连铸板坯');
    input.href='?node=c.casting#model';
    output.href='http://localhost:43008/?node=c.slab';
    const before=element('p','上游 · 液态　'),after=element('p','下游 · 固态　');
    before.append(input); after.append(output,'（连铸路线的半成品示例）');
    panel.append(before,after);
    if(id==='c.crude.steel') panel.append(element('p','粗钢是产品阶段的术语。上方按连铸路线展示凝固前后的位置；其他炼钢、铸造路线另行核证。'));
    if(id==='c.crude.steel') {
      const line=element('p','上游生产路线　'), route=element('a','转炉炼钢 · G06');
      route.href='http://localhost:43010/?node=c.bof';line.append(route);panel.append(line);
    }
    if(params.has('tree')) {
      const open=element('a','查看本节点的 G05 辨析与复核记录');
      open.href='?node='+id;panel.append(open);
    }
  }
  if (params.has('tree')) {
    document.querySelector('main').replaceChildren(element('nav','世界树 / 结构浏览'),element('h1',current.name),element('small',id),element('p',current.summary||''),panel);
    document.title=current.name+' · 世界树';
  } else document.querySelector('.edge').after(panel);
}
showTreePosition().catch(e=>{document.getElementById('msg').textContent=e.message});
