import fields from './fields.js';
import workbenchText, { fieldNamesEn } from './text.js';
const root = document.getElementById('entry-module').shadowRoot;
const platform = root.querySelector('#platform');
const source = root.querySelector('#source');
const mode = root.querySelector('#mode');
const copy = root.querySelector('#copy');
const copyAll = root.querySelector('#copy-all');
const previous = root.querySelector('#previous');
const next = root.querySelector('#next');
const orders = root.querySelector('#orders');
const dialog = root.querySelector('#text-dialog');
const dialogText = root.querySelector('#dialog-text');
const records = [];
const notices = new Map();
let activeIndex = 0;
let currentLanguage = 'zh';
const languageKey = 'lylo-workbench-language';
try {
  if (localStorage.getItem(languageKey) === 'en') currentLanguage = 'en';
} catch {
  // The selector still works when browser storage is unavailable.
}

function t(key, ...args) {
  return workbenchText[key][currentLanguage === 'en' ? 1 : 0]
    .replace(/\{(\d+)\}/g, (_, index) => args[index]);
}

function fieldLabel(field) {
  return currentLanguage === 'en' ? fieldNamesEn[field] : field;
}

function recordCount(count) {
  return count === 1 ? t('oneRecord') : t('records', count);
}

function notice(id, message) {
  if (message) notices.set(id, message);
  else notices.delete(id);
  root.getElementById(id).textContent = message ? message() : '';
}

const columns = ['来源平台', ...Object.values(fields).flatMap(group => Object.keys(group))];
const fieldGroups = [
  ['orderGroup', ['来源平台', ...Object.keys(fields.order)]],
  ['tripGroup', Object.keys(fields.trip)],
  ['driverGroup', Object.keys(fields.driver)],
];
const normalize = label => label.normalize('NFKC').toLowerCase().replace(/[-_]/g, ' ').replace(/[.*]+$/g, '').replace(/\s+/g, ' ').trim();
const aliases = new Map(Object.values(fields).flatMap(group =>
  Object.entries(group).flatMap(([field, labels]) => [field, ...labels].map(label => [normalize(label), field]))));
const identify = label => aliases.get(normalize(label));

function detail(pairs) {
  const values = new Map();
  const conflicts = new Set();
  for (const [label, value] of pairs) {
    const field = identify(label);
    if (!field || !value) continue;
    if (values.has(field) && values.get(field) !== value) conflicts.add(field);
    values.set(field, value);
  }
  for (const field of conflicts) values.delete(field);
  return { rows: values.size || conflicts.size ? [Object.fromEntries(values)] : [], conflicts: [...conflicts] };
}

const replyMarker = /^(?:-{2,}\s*(?:original message|forwarded message|原始邮件)|On .+ wrote:)/i;
const klookConfirmation = /\bKlook\s+has\s+confirmed\s+an\s+order\b/i;
const klookLabels = new Map([['from', '上车地点'], ['to', '下车地点'], ['type', '接送类型']]);

function emailLines(text) {
  return text.replace(/\u00a0/g, ' ')
    .replace(/\\(?:r\\n|n)|\\(?=\s|$)/g, '\n')
    .split(/\r\n?|\n/)
    .map(line => line.trim());
}

function klookEmailLines(lines, start) {
  const label = /(?:^|\s)(Booking\s+reference(?:\s+ID)?|Lead\s+participant|Lead\s+person\s+(?:email|mobile)|Booked\s+on|Order\s+Number|Vehicle\s+Information|Passengers|Pick[- ]?up\s+date\s*&\s*time|Flight\s+number)\s*[:：]+|(?:^|\s)(Type|From|To)\s*[:：]{2}/gi;
  const output = [];
  for (const line of lines.slice(start)) {
    const content = line.replace(/^(?:>\s*)+/, '');
    if (replyMarker.test(content) || /^Klook\s+has\s+(?!confirmed\s+an\s+order)/i.test(content)) break;
    // Some clipboard sources flatten a whole message into a single line.
    const matches = [...content.matchAll(label)];
    for (const [index, match] of matches.entries()) {
      const value = content.slice(match.index + match[0].length, matches[index + 1]?.index).trim();
      const name = match[1] || klookLabels.get(normalize(match[2]));
      if (value) output.push(`${name}: ${value}`);
    }
    if (!matches.length && /^(?:订单状态|order status|booking status)\s*[:：]/i.test(content)) output.push(content);
  }
  return output;
}

function readEmail(text) {
  const rawLines = emailLines(text);
  const start = rawLines.findIndex(line => klookConfirmation.test(line));
  const klookConfirmed = start >= 0;
  const bookingStart = rawLines.findIndex(line => /booking\s+reference\s+ID\s*[:：]/i.test(line));
  const hasKlookLayout = bookingStart >= 0 && rawLines.some(line => /lead\s+participant\s*[:：]/i.test(line)) &&
    rawLines.some(line => /pick[- ]?up\s+date\s*&\s*time\s*[:：]/i.test(line));
  const cutoff = rawLines.findIndex(line => line.startsWith('>') || replyMarker.test(line));
  const lines = klookConfirmed || hasKlookLayout ? klookEmailLines(rawLines, klookConfirmed ? start : bookingStart) :
    rawLines.slice(0, cutoff === -1 ? rawLines.length : cutoff);
  const pairs = [];
  for (const line of lines) {
    const match = line.match(/^([^:：]+)[:：]+\s*(.+)$/);
    if (!match) continue;
    const label = normalize(match[1]);
    const value = match[2].trim();
    if (/^pick ?up date\s*&\s*time$/.test(label)) {
      const dateAndTime = value.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:Z|UTC(?:[+-]\d{1,2}(?::\d{2})?)?|SGT|[+-]\d{2}:?\d{2}))?)$/i);
      if (dateAndTime) {
        pairs.push(['接送日期', dateAndTime[1]], ['接车时间', dateAndTime[2]]);
      } else {
        pairs.push(['接车时间', value]);
      }
      continue;
    }
    pairs.push([label, value]);
  }
  if ((klookConfirmed || hasKlookLayout) && pairs.some(([label, value]) => identify(label) === '预订编号' && value)) {
    const hasStatus = pairs.some(([label, value]) => identify(label) === '订单状态' && value);
    if (klookConfirmed && !hasStatus) pairs.push(['订单状态', '已确认']);
    return { ...detail(pairs), detectedPlatform: 'Klook' };
  }
  return detail(pairs);
}

function readWeb(text) {
  const lines = text.split(/\r?\n/).filter(line => line.trim());
  const unescape = value => value.replace(/^'(?=[=+@\-＝＋＠－]|\d+$|\d+[/-]\d+)/, '');
  const [head, ...data] = lines.map(line => line.split('\t').map(value => unescape(value.trim())));
  if (!head) return { rows: [], conflicts: [] };
  if (head.length === 2 && head[0] === '字段' && head[1] === '内容') {
    return detail(data.filter(row => row.length === 2));
  }
  const mapped = head.map(identify);
  if (data.some(row => row.length !== head.length)) {
    throw new Error('columnMismatch');
  }
  const recognized = mapped.filter(Boolean);
  if (new Set(recognized).size !== recognized.length) {
    throw new Error('duplicateColumns');
  }
  return {
    rows: data.map(row => Object.fromEntries(mapped.flatMap((field, index) =>
      field && row[index] ? [[field, row[index]]] : []))).filter(row => Object.keys(row).length),
    conflicts: [],
  };
}

function reportDuplicates() {
  const seen = new Set();
  const duplicateIds = new Set();
  for (const { values } of records) {
    for (const id of new Set([values['订单号'], values['预订编号']].filter(Boolean))) {
      const key = JSON.stringify([normalize(values['来源平台']), id]);
      if (seen.has(key)) duplicateIds.add(id);
      seen.add(key);
    }
  }
  root.querySelector('#duplicates').textContent = duplicateIds.size ?
    t('duplicates', [...duplicateIds].join(currentLanguage === 'en' ? ', ' : '、')) : '';
}

function render() {
  const record = records[activeIndex];
  const hasMultiple = records.length > 1;
  orders.replaceChildren();
  root.querySelector('#count').textContent = recordCount(records.length);
  root.querySelector('#empty-state').hidden = Boolean(record);
  root.querySelector('#output-actions').hidden = !record;
  root.querySelector('#record-tools').hidden = !record;
  root.querySelector('#record-navigation').hidden = !hasMultiple;
  copyAll.hidden = !hasMultiple;
  copy.textContent = t(hasMultiple ? 'copyCurrent' : 'copyToExcel');
  previous.disabled = activeIndex === 0;
  next.disabled = activeIndex >= records.length - 1;
  root.querySelector('#position').textContent = record ? t('position', activeIndex + 1, records.length) : '';
  reportDuplicates();
  if (!record) return;

  const groups = document.createElement('div');
  groups.className = 'field-groups';
  for (const [name, fieldNames] of fieldGroups) {
    const group = document.createElement('fieldset');
    group.className = 'field-group';
    const legend = document.createElement('legend');
    legend.textContent = t(name);
    group.append(legend);
    for (const field of fieldNames) {
      const fieldId = `record-field-${columns.indexOf(field)}`;
      const label = document.createElement('label');
      label.className = 'field-label';
      label.htmlFor = fieldId;
      label.textContent = fieldLabel(field);
      const control = document.createElement('div');
      control.className = 'field-control';
      const value = document.createElement('textarea');
      value.id = fieldId;
      value.className = 'field-value';
      value.rows = 1;
      value.placeholder = t('blank');
      value.value = record.values[field] ?? '';
      const copyField = document.createElement('button');
      copyField.type = 'button';
      copyField.className = 'field-copy';
      copyField.textContent = t('fieldCopy');
      copyField.setAttribute('aria-label', t('copyField', fieldLabel(field)));
      copyField.disabled = !value.value;
      let feedbackTimer;
      copyField.onclick = async () => {
        if (!await writeClipboard(value.value.trim()) || !copyField.isConnected) return;
        notice('field-copy-status', () => t('copiedField', fieldLabel(field)));
        copyField.textContent = t('fieldCopied');
        clearTimeout(feedbackTimer);
        feedbackTimer = setTimeout(() => { copyField.textContent = t('fieldCopy'); }, 1800);
      };
      value.oninput = () => {
        record.values[field] = value.value.trim();
        copyField.disabled = !record.values[field];
        copyField.textContent = t('fieldCopy');
        clearTimeout(feedbackTimer);
        reportDuplicates();
      };
      control.append(value, copyField);
      group.append(label, control);
    }
    groups.append(group);
  }
  orders.append(groups);
}

function navigateTo(index) {
  activeIndex = index;
  notice('status');
  render();
}

previous.onclick = () => navigateTo(activeIndex - 1);
next.onclick = () => navigateTo(activeIndex + 1);
root.querySelector('#remove').onclick = () => {
  records.splice(activeIndex, 1);
  navigateTo(Math.max(0, Math.min(activeIndex, records.length - 1)));
  notice('status', () => t('removed'));
};
root.querySelector('#original').onclick = () => {
  showText(t('sourceTitle'), records[activeIndex].source);
};

mode.onchange = () => {
  const email = mode.value === 'email';
  root.querySelector('#hint').textContent = t(email ? 'emailHint' : 'webHint');
  source.placeholder = email ? 'Booking Reference: SG-00021' : t('webPlaceholder');
};

root.querySelector('#import').onsubmit = event => {
  event.preventDefault();
  const input = source.value;
  notice('status');
  try {
    const { rows, conflicts, detectedPlatform } = mode.value === 'email' ? readEmail(input) : readWeb(input);
    if (!rows.length) {
      notice('import-status', () => t('noFields'));
      return;
    }
    const channel = platform.value.trim() || detectedPlatform;
    if (!channel) {
      notice('import-status', () => t('missingPlatform'));
      return;
    }
    platform.value = channel;
    activeIndex = records.length;
    records.push(...rows.map(row => ({
      values: { ...row, '来源平台': channel }, source: input,
    })));
    render();
    notice('import-status', () => {
      const message = t('extracted', rows.length);
      if (!conflicts.length) return message;
      const names = conflicts.map(fieldLabel).join(currentLanguage === 'en' ? ', ' : '、');
      return `${message} ${t('conflicts', names)}`;
    });
  } catch (error) {
    const knownError = error.message === 'columnMismatch' || error.message === 'duplicateColumns';
    notice('import-status', () => t(knownError ? error.message : 'importError'));
  }
};

function excelCell(value) {
  const text = value.replace(/[\t\r\n]/g, ' ').trim();
  return /^[=+@\-＝＋＠－]|^\d{2,}$|^\d+[/-]\d+/.test(text) ? "'" + text : text;
}

function showText(title, text) {
  root.querySelector('#dialog-title').textContent = title;
  dialogText.value = text;
  dialog.showModal();
}

async function writeClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    notice('status', () => t('clipboardBlocked'));
    showText(t('manualCopy'), text);
    dialogText.focus();
    dialogText.select();
    return false;
  }
}

async function copyRecords(selection) {
  const includeHeaders = root.querySelector('#include-headers').checked;
  const rows = selection.map(({ values }) => columns.map(field => excelCell(values[field] ?? '')));
  if (includeHeaders) rows.unshift(columns);
  const tsv = rows.map(row => row.join('\t')).join('\n');
  if (await writeClipboard(tsv)) {
    notice('status', () => t('copiedRecords', recordCount(selection.length), includeHeaders ? t('withHeaders') : ''));
  }
}

copy.onclick = () => copyRecords([records[activeIndex]]);
copyAll.onclick = () => copyRecords([...records]);

root.querySelector('#sample').onclick = () => {
  mode.value = 'email';
  mode.onchange();
  platform.value = '';
  source.value = [
    'Hey there Lylo,',
    'Klook has confirmed an order for Airport Transfers Singapore Changi Airport.',
    'Booking reference ID: DEMO-00021', 'Lead participant: Sample Guest',
    'Lead person email: sample@example.com', 'Lead person mobile: +6500000000',
    'Booked on: 2026-12-11 02:31:25(UTC)', 'Order Number: 0000000021',
    'Vehicle Information: Comfort 5 seater', 'Passengers: 3', 'Type:: Airport pick-up',
    'From:: Singapore Changi Airport(SIN)', 'To:: Sample Hotel',
    'Pick-up date & time:: 2026-12-11 22:40', 'Flight number: SQ123',
  ].join('\n');
  source.focus();
  source.setSelectionRange(0, 0);
  source.scrollTop = 0;
};

function updateLanguage() {
  root.host.lang = currentLanguage === 'en' ? 'en' : 'zh-CN';

  for (const element of root.querySelectorAll('[data-text]')) {
    element.textContent = t(element.dataset.text);
  }
  for (const element of root.querySelectorAll('[data-aria]')) {
    element.setAttribute('aria-label', t(element.dataset.aria));
  }
  for (const element of root.querySelectorAll('[data-placeholder]')) {
    element.placeholder = t(element.dataset.placeholder);
  }
  root.querySelector('#platform-label').textContent = fieldLabel('来源平台');
  mode.onchange();
  render();
  for (const [id, message] of notices) {
    root.getElementById(id).textContent = message();
  }
}

window.addEventListener('lylo-language', event => {
  currentLanguage = event.detail;
  updateLanguage();
});
updateLanguage();

