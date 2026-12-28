(() => {
  const key = 'lylo-workbench-language';
  const selector = document.getElementById('workspace-language');
  const dictionary = new Map(Object.entries(window.lyloEnglish));
  const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const patterns = [...dictionary].filter(([key]) => key.includes('{}'))
    .sort(([a], [b]) => b.length - a.length)
    .map(([key, label]) => [new RegExp('^' + key.replaceAll('\\n','\n').split('{}').map(escape).join('([\\s\\S]*?)') + '$'), label]);
  let language = 'zh';
  try { language = localStorage.getItem(key) === 'en' ? 'en' : 'zh'; } catch {}
  function english(source) {
    if (dictionary.has(source)) return dictionary.get(source);
    const log = /^(\d{4}-\d\d-\d\dT\S+\s+(?:\[[^\]]+\]\s+)?)(.+)$/.exec(source);
    if (log) return log[1] + english(log[2]);
    for (const [pattern, label] of patterns) {
      const match = pattern.exec(source);
      if (match) {
        let index = 1;
        return label.replace(/\{\}/g, () => { const part = match[index++]; return english(part); }).trim();
      }
    }
    return source;
  }
  function translate(value) {
    if (language !== 'en') return value;
    const source = value.trim();
    let result = english(source);
    if (source === result && source.includes(' · ')) result = source.split(' · ').map(english).join(' · ');
    return source ? value.replace(source, () => result) : value;
  }
  // Remember the source separately from its displayed translation as live views redraw.
  const originals = new WeakMap();
  function update(node, prop, value, write) {
    const fields = originals.get(node) || new Map();
    const previous = fields.get(prop);
    const source = previous?.display === value ? previous.source : value;
    const display = translate(source);
    fields.set(prop, {source, display});
    originals.set(node, fields);
    if (display !== value) write(display);
  }
  const excluded = '[translate="no"],script,style,template,textarea,#raw table,#grid table,#filename,#quickFolder,#sheet option,#key option:not([value=""]),#target option:not([value=""]),#mapping tbody td:first-child,option[value="field"],#preset option:not([value=""]),#tripProjects td:first-child,#tripProjectNames,#tripService option:not([value=""]),#templateList .templateRow:not(:first-child) strong,[data-sort],dd[data-field],tr.order td:not(:last-child)';
  const attributes = ['aria-label','title','placeholder'];
  function visit(node) {
    if (node.nodeType === 3) {
      if (node.parentElement && !node.parentElement.closest(excluded))
        update(node,'text',node.data, display => {node.data = display;});
    } else if (node.nodeType === 1 && !node.matches('script,style,template')) {
      for (const attr of attributes) {
        if (node.hasAttribute(attr)) update(node,attr,node.getAttribute(attr),display => node.setAttribute(attr,display));
      }
      for (const child of node.childNodes) visit(child);
    }
  }
  function set(next, persist = true) {
    language = next === 'en' ? 'en' : 'zh';
    const toEnglish = language === 'zh';
    selector.querySelector('span').textContent = toEnglish ? 'English' : '中文';
    selector.lang = toEnglish ? 'en' : 'zh-CN';
    selector.setAttribute('aria-label', toEnglish ? 'Switch to English' : '切换到中文');
    document.documentElement.lang = language === 'en' ? 'en' : 'zh-CN';
    if (persist) try { localStorage.setItem(key,language); } catch {}
    visit(document.documentElement);
    window.dispatchEvent(new CustomEvent('lylo-language',{detail:language}));
  }
  window.lyloLocale = {set, translate, confirm: value => window.confirm(translate(value))};
  selector.onclick = () => set(language === 'zh' ? 'en' : 'zh');
  window.addEventListener('storage', event => { if (event.key === key) set(event.newValue,false); });
  set(language,false);
  new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'childList') record.addedNodes.forEach(visit);
      else visit(record.target);
    }
  }).observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:attributes});
})();
