async function showTreePosition() {
  const nodes = await fetch('/trial/tree').then(r => r.json());
  const params = new URLSearchParams(location.search);
  const id = params.get('tree') || params.get('node') || 'c.iron.mining';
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
  if (['c.iron.mining','c.mining.equipment'].includes(id)) {
    const active = await fetch('/trial/edge').then(r=>r.json()).then(v=>v.state==='approved_internal');
    if (active) {
      const flow=element('div','');
      flow.append(element('h2','工艺上下游'));
      const links=id==='c.iron.mining' ? [
        ['关联设备类别','采掘机械','?node=c.mining.equipment'],
        ['候选参与岗位','矿山设备操作人员','http://localhost:43016/?node=c.mining.operator'],
        ['下游采出物','铁矿石','http://localhost:43014/?node=c.iron.ore']
      ] : [
        ['应用场景待核','铁矿开采','?node=c.iron.mining'],
        ['相邻工序','装载与运输的边界','?node=c.mining.equipment#model']
      ];
      for(const [label,name,href] of links) {
        const line=element('p',label+'　'), a=element('a',name);
        a.href=href; line.append(a);flow.append(line);
      }
      panel.append(flow);
    }
    if(params.has('tree')) {
      const open=element('a','打开该节点的 G11 关系与复核记录');
      open.href='?node='+id;panel.append(open);
    }
  }
  if (params.has('tree')) {
    document.querySelector('main').replaceChildren(element('nav','世界树 / 结构浏览'),element('h1',current.name),element('small',id),element('p',current.summary||''),panel);
    document.title=current.name+' · 世界树';
  } else document.querySelector('.edge').after(panel);
}
showTreePosition().catch(e=>{document.getElementById('msg').textContent=e.message});
