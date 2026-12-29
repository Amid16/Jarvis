"""Доступные элементы видимой области и проверка цели перед вводом в Chromium."""

import json

# Изолированный мир Qt. Страница не видит ссылки на элементы снимка.
# Аргументы передаются только как значения JSON.
_HELPERS = r"""
const clipped = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
const controls = 'a[href],button,input,textarea,[contenteditable]:not([contenteditable=false]),' +
    '[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[onclick],summary';
const inView = r => r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0
    && r.top < innerHeight && r.left < innerWidth;
const shown = el => el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true});
const visible = el => shown(el) && inView(el.getBoundingClientRect());
const protectedInput = el => {
    const meta = [el.type, el.name, el.id, el.autocomplete, el.placeholder,
                  el.getAttribute('aria-label')].join(' ');
    return /password|passcode|one.time|\botp\b|2fa|cc-|card.number|cvv|cvc|secret|token|парол|код подтвержд|код из|номер карт/i.test(meta)
        || el.autocomplete === 'username';
};
const needsUser = () => Array.from(document.querySelectorAll(
    'input, textarea, [contenteditable], iframe[src*="captcha" i], iframe[title*="captcha" i]'
)).some(el => (el.tagName === 'IFRAME' || protectedInput(el)) && shown(el) && el.getClientRects().length);
const describe = el => {
    if (!el.isConnected || !shown(el) || el.matches(':disabled') ||
        el.closest('[aria-hidden=true],[inert],[aria-disabled=true]')) return null;
    const field = el.matches('input:not([type=button i],[type=submit i],[type=image i]),textarea') || el.isContentEditable;
    if (field && (protectedInput(el) || (!el.isContentEditable && !['text','search','textarea','url'].includes(el.type))
                  || el.readOnly)) return null;
    const labelled = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
        .map(id => document.getElementById(id)?.innerText).filter(Boolean).join(' ');
    const label = labelled || el.getAttribute('aria-label') || (field
        ? el.labels?.[0]?.innerText || el.placeholder
        : el.innerText?.trim() || el.alt || el.querySelector('img')?.alt ||
          el.querySelector('svg title')?.textContent || (el.matches('input[type=button i],input[type=submit i]') && el.value))
        || el.getAttribute('title') || el.tagName;
    const link = el.matches('a[href]');
    return {kind: field ? 'field' : link ? 'link' : 'button', label: clipped(label, 90),
            href: link ? el.href : '', new_tab: link && el.target === '_blank'};
};
// Проверяем реальную область нажатия, в том числе многострочные ссылки
// и элементы, частично перекрытые баннером или закреплённой шапкой.
const point = el => {
    for (const rect of el.getClientRects()) {
        if (!inView(rect)) continue;
        const x = Math.max(0, rect.left), y = Math.max(0, rect.top);
        const w = Math.min(innerWidth, rect.right) - x, h = Math.min(innerHeight, rect.bottom) - y;
        for (const [u,v] of [[.5,.5],[.2,.5],[.8,.5],[.5,.2],[.5,.8]]) {
            const px = x+w*u, py = y+h*v;
            const target = document.elementFromPoint(px,py);
            if (target && el.contains(target) && target.closest(controls) === el) return [px,py];
        }
    }
    return null;
};
"""

_FIND = r"""
if (needsUser()) return false;
const query = args[0].toLowerCase();
for (const el of document.querySelectorAll(controls)) {
    if (describe(el)?.label.toLowerCase().includes(query)) {
        el.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
        return true;
    }
}
return false;
"""

_SNAPSHOT = r"""
globalThis.jarvisNodes = Object.create(null);
if (needsUser() || !document.body) return {login:true};
const nodes = globalThis.jarvisNodes, elements = [];
const query = (args[0] || '').toLowerCase();
let truncated = false;
for (const el of document.querySelectorAll(controls)) {
    if (!inView(el.getBoundingClientRect())) continue;
    const info = describe(el);
    if (!info || (query && !info.label.toLowerCase().includes(query))) continue;
    const pos = point(el);
    if (!pos) continue;
    if (elements.length >= 30) { truncated = true; break; }
    const id = elements.length + 1;
    nodes[id] = new WeakRef(el);
    elements.push({id, ...info, pos});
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
// Пропускаем кадр целиком при видимых редакторах, заполненных полях и фреймах.
const capture = args[1] && !Array.from(document.querySelectorAll(
    'input,textarea,select,[contenteditable],iframe,embed,object'
)).some(el => visible(el) && (!el.matches('input,textarea') || !!el.value));
return {text:text.trim(), elements, truncated, capture, title:clipped(document.title,120),
    can_scroll_up:scrollY > 0, can_scroll_down:scrollY+innerHeight < document.documentElement.scrollHeight-1,
    link_count:document.querySelectorAll('a[href]').length};
"""

_ACT = r"""
const [action, key, expected, text] = args;
const el = globalThis.jarvisNodes?.[key]?.deref();
if (!el || needsUser()) return false;
const actual = describe(el);
if (!actual || actual.kind !== expected.kind || actual.label !== expected.label ||
        actual.href !== expected.href || actual.new_tab !== expected.new_tab) return false;
const pos = point(el);
if (!pos) return false;
// Следим за отложенной перерисовкой SPA, где после клика адрес не меняется.
if (action === 'click' || action === 'enter') {
    globalThis.jarvisChanged = 0;
    const observer = new MutationObserver(() => { globalThis.jarvisChanged = performance.now(); });
    observer.observe(document.body, {subtree:true, childList:true, characterData:true, attributes:true,
        attributeFilter:['aria-expanded','aria-busy','hidden','disabled']});
    setTimeout(() => observer.disconnect(), 1600);
}
if (action === 'click' || action === 'hover') return pos;
if (action === 'open_link') return actual.kind === 'link' && !!actual.href;
if (actual.kind !== 'field') return false;
el.focus({preventScroll:true});
if (document.activeElement !== el || needsUser()) return false;
if (action === 'enter') return true;
if (action !== 'fill') return false;
if (el.isContentEditable) window.getSelection().selectAllChildren(el);
else el.select();
// Вставка средствами редактора Chromium сохраняет историю отмены и вызывает input.
return document.activeElement === el && !needsUser() && document.execCommand('insertText', false, text);
"""


_SCRIPTS = {
    "read": _SNAPSHOT,
    "find": _FIND,
    "act": _ACT,
    "settled": "return !!globalThis.jarvisChanged && performance.now()-globalThis.jarvisChanged > 180;",
    "scroll": "window.scrollBy({top:innerHeight * (args[0] ? 0.8 : -0.8), behavior:'instant'}); return true;",
}


def page_script(command, url, args):
    # Проверяем адрес внутри того же вызова, что и чтение или действие.
    return ("((url,args) => {if (location.href !== url) return null;\n"
            + _HELPERS + _SCRIPTS[command] + "\n})("
            + json.dumps(url) + "," + json.dumps(args) + ")")
