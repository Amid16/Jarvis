"""Снимок видимой области. Модель получает текст и номера, без HTML и значений полей."""

import json

# Скрипты работают в изолированном мире Qt. Страница не видит ссылки
# на элементы снимка. Аргументы передаются только как значения JSON.
_HELPERS = r"""
const clipped = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
const inView = r => r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0
    && r.top < innerHeight && r.left < innerWidth;
const visible = el => el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})
    && inView(el.getBoundingClientRect());
const protectedInput = el => {
    const meta = [el.type, el.name, el.id, el.autocomplete, el.placeholder,
                  el.getAttribute('aria-label')].join(' ');
    return /password|passcode|one.time|\botp\b|2fa|cc-|card.number|cvv|cvc|secret|token|парол|код подтвержд|код из|номер карт/i.test(meta)
        || el.autocomplete === 'username';
};
const needsUser = () => Array.from(document.querySelectorAll(
    'input, textarea, iframe[src*="captcha"], iframe[title*="CAPTCHA"]'
)).some(el => (el.tagName === 'IFRAME' || protectedInput(el))
    && el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})
    && el.getClientRects().length);
const describe = el => {
    if (!el.isConnected || !visible(el) || el.disabled || el.closest('[aria-hidden=true]')) return null;
    const field = el.matches('input,textarea') || el.isContentEditable;
    if (field && (protectedInput(el) || (!el.isContentEditable && !['text','search','textarea','url'].includes(el.type))
                  || el.readOnly)) return null;
    const label = el.getAttribute('aria-label') || (field
        ? el.placeholder || el.labels?.[0]?.innerText
        : el.innerText || el.querySelector('img')?.alt) || el.title || el.tagName;
    return {kind: field ? 'field' : el.matches('a[href]') ? 'link' : 'button',
            label: clipped(label, 90), href: el.matches('a[href]') ? el.href : ''};
};
"""

_SNAPSHOT = r"""
globalThis.jarvisNodes = Object.create(null);
if (needsUser()) return {login:true};
const nodes = globalThis.jarvisNodes, elements = [];
for (const el of document.querySelectorAll(
    'a[href],button,input,textarea,[contenteditable=true],[role=button],[role=link],[role=tab],[role=menuitem]')) {
    const info = describe(el);
    if (!info) continue;
    const id = elements.length + 1;
    nodes[id] = new WeakRef(el);
    elements.push({id, ...info});
    if (id >= 30) break;
}
const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
const range = new Range();
let text = '';
while (walker.nextNode() && text.length < 2500) {
    const node = walker.currentNode, parent = node.parentElement;
    if (!node.data.trim() || parent.closest(
        'script,style,noscript,template,input,textarea,select,option,[contenteditable],[hidden],[aria-hidden=true]'
    ) || !visible(parent)) continue;
    range.selectNodeContents(node);
    if (inView(range.getBoundingClientRect())) text += clipped(node.data, 2500 - text.length) + ' ';
}
// Считаем ссылки в основном документе, включая область ниже экрана.
// В модель передаём только число, без адресов и текста скрытых элементов.
return {text:text.trim(), elements, link_count:document.querySelectorAll('a[href]').length};
"""

_ACT = r"""
const [action, key, expected, text] = args;
const el = globalThis.jarvisNodes?.[key]?.deref();
if (!el || needsUser()) return false;
const actual = describe(el);
if (!actual || actual.kind !== expected.kind || actual.label !== expected.label ||
        actual.href !== expected.href) return false;
if (action === 'click') {
    el.click();
} else if (action === 'fill' && actual.kind === 'field') {
    el.focus();
    if (el.isContentEditable) el.textContent = text;
    else {
        const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, text);
    }
    el.dispatchEvent(new Event('input', {bubbles:true}));
    el.dispatchEvent(new Event('change', {bubbles:true}));
} else if (action === 'enter' && actual.kind === 'field') {
    el.focus();
    const opts = {key:'Enter', code:'Enter', bubbles:true, cancelable:true};
    const proceed = el.dispatchEvent(new KeyboardEvent('keydown', opts));
    if (proceed && el.form) el.form.requestSubmit();
    el.dispatchEvent(new KeyboardEvent('keyup', opts));
} else return false;
return true;
"""

_SCRIPTS = {
    "read": _SNAPSHOT,
    "act": _ACT,
    "scroll": "window.scrollBy({top:innerHeight * (args[0] ? 0.8 : -0.8), behavior:'instant'}); return true;",
}


def page_script(command, url, args):
    # Проверяем адрес внутри того же вызова, что и чтение или действие.
    return ("((url,args) => {if (location.href !== url) return null;\n"
            + _HELPERS + _SCRIPTS[command] + "\n})("
            + json.dumps(url) + "," + json.dumps(args) + ")")
