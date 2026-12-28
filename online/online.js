const key = 'lylo-workbench-language';
const buttons = document.querySelectorAll('[data-language]');
const group = document.querySelector('.language');
const copy = {
  zh: {
    title: '在线订单录入',
    hint: '粘贴订单邮件或网页插件结果，核对字段后复制到 Excel。内容在当前浏览器中处理。',
    language: '界面语言',
  },
  en: {
    title: 'Online order entry',
    hint: 'Paste an order email or browser extension result, review the fields, and copy them to Excel. Your browser processes the content locally.',
    language: 'Interface language',
  },
};

function setLanguage(language) {
  const text = copy[language];
  document.documentElement.lang = language === 'en' ? 'en' : 'zh-CN';
  document.title = `Lylo AutoEntry · ${text.title}`;
  document.querySelector('#page-title').textContent = text.title;
  document.querySelector('#page-note').textContent = text.hint;
  group.setAttribute('aria-label', text.language);
  for (const button of buttons) {
    button.setAttribute('aria-pressed', String(button.dataset.language === language));
  }
  try { localStorage.setItem(key, language); } catch {}
  window.dispatchEvent(new CustomEvent('lylo-language', { detail: language }));
}

let language = 'zh';
try { if (localStorage.getItem(key) === 'en') language = 'en'; } catch {}
setLanguage(language);
for (const button of buttons) {
  button.onclick = () => setLanguage(button.dataset.language);
}
