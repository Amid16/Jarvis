"""Доступные элементы видимой области и проверка цели перед вводом в Chromium."""

import json

# Изолированный мир Qt. Страница не видит ссылки на элементы снимка.
# Аргументы передаются только как значения JSON.
_HELPERS = r"""
const clipped = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
const normalized = s => s.replace(/\s+/g, ' ').trim().toLowerCase().replace(/ё/g, 'е');
const controls = 'a[href],button,input,textarea,[contenteditable]:not([contenteditable=false]),' +
    '[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[role=treeitem],[onclick],summary';
const inView = r => r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0
    && r.top < innerHeight && r.left < innerWidth;
const shown = el => el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true});
const visible = el => shown(el) && inView(el.getBoundingClientRect());
function* pageText(root = document.body) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const node = walker.currentNode;
        if (node.data.trim() && !node.parentElement.closest(
            'script,style,noscript,template,input,textarea,select,option,[contenteditable],[hidden],[aria-hidden=true],[inert]'
        )) yield node;
    }
}
// Карточки с обработчиком на контейнере часто не имеют ни href, ни role.
// Не назначаем кнопкой произвольный текст или целый раздел с полями ввода.
const controlAt = el => {
    const native = el.closest(controls);
    if (native) return native;
    if (getComputedStyle(el).cursor !== 'pointer') return null;
    while (el.parentElement && getComputedStyle(el.parentElement).cursor === 'pointer')
        el = el.parentElement;
    if (el === document.body || el === document.documentElement ||
        el.matches('label,select,option') || el.querySelector(controls + ',select,iframe')) return null;
    return el;
};
const protectedInput = el => {
    const meta = [el.type, el.name, el.id, el.autocomplete, el.placeholder,
                  el.getAttribute('aria-label')].join(' ');
    return /password|passcode|one.time|\botp\b|2fa|cc-|card.number|cvv|cvc|secret|token|парол|код подтвержд|код из|номер карт/i.test(meta)
        || el.autocomplete === 'username';
};
const needsUser = () => Array.from(document.querySelectorAll(
    'input, textarea, [contenteditable], iframe[src*="captcha" i], iframe[title*="captcha" i]'
)).some(el => (el.tagName === 'IFRAME' || protectedInput(el)) && shown(el) && el.getClientRects().length);
const dialog = () => Array.from(document.querySelectorAll(
    'dialog[open],[role=dialog],[aria-modal=true]'
)).filter(visible).at(-1);
// У одноимённых кнопок берём подпись ближайшего блока. Она проверяется
// повторно перед нажатием, даже если сама кнопка осталась прежней.
const contextFor = el => {
    for (let box = el.parentElement; box && box !== document.body; box = box.parentElement) {
        const r = box.getBoundingClientRect();
        if (r.height > 260 || !inView(r)) break;
        const parts = [];
        for (const node of pageText(box)) {
            if (node.parentElement.closest(controls) || !visible(node.parentElement)) continue;
            parts.push(node.data);
            if (parts.length >= 5) break;
        }
        if (parts.length) return clipped(parts.join(' '), 140);
    }
    return '';
};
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
    const context = /^(подробнее|условие|details|read more)$/i.test(label.trim()) && contextFor(el);
    return {kind: field ? 'field' : link ? 'link' : 'button', label: clipped(label, 90),
            ...(context ? {context} : {}),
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
            if (target && el.contains(target) && controlAt(target) === el) return [px,py];
        }
    }
    return null;
};
// Для прокрутки и подсказок модели выбираем одну и ту же панель.
const scrollTargets = () => {
    const modal = dialog(), root = modal || document.body;
    const result = {}, area = {up:0, down:0};
    const consider = (el, size) => {
        if (el.scrollTop > 0 && size > area.up) {
            area.up = size; result.up = el;
        }
        if (el.scrollTop + el.clientHeight < el.scrollHeight-1 && size > area.down) {
            area.down = size; result.down = el;
        }
    };
    if (!modal && document.scrollingElement) consider(document.scrollingElement, innerWidth*innerHeight/3);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    do {
        const el = walker.currentNode;
        if (el.clientHeight < 60 || el.scrollHeight <= el.clientHeight ||
            !/auto|scroll/.test(getComputedStyle(el).overflowY) || !visible(el) ||
            el.closest('textarea,[contenteditable],[inert],[aria-hidden=true]')) continue;
        const r = el.getBoundingClientRect();
        const size = (Math.min(innerHeight,r.bottom)-Math.max(0,r.top)) *
                     (Math.min(innerWidth,r.right)-Math.max(0,r.left));
        consider(el, size);
    } while (walker.nextNode());
    return result;
};
"""

_FIND = r"""
if (needsUser() || !document.body) return false;
const query = normalized(args[0]);
let match = null;
for (const el of document.querySelectorAll(controls)) {
    const info = describe(el);
    if (!info) continue;
    const label = normalized(info.label);
    if (label === query) { match = el; break; }
    if (!match && label.includes(query)) match = el;
}
if (!match) {
    for (const node of pageText()) {
        const el = node.parentElement;
        if (!normalized(node.data).includes(query) || !shown(el) || !el.getClientRects().length) continue;
        const card = controlAt(el);
        if (card && describe(card)) { match = card; break; }
        if (!match) match = el;
    }
}
if (!match) return false;
match.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
const target = controlAt(match);
const info = target && describe(target);
return info && normalized(info.label).includes(query) ? 'control' : 'text';
"""

_SNAPSHOT = r"""
globalThis.jarvisNodes = Object.create(null);
if (needsUser()) return {login:true};
if (!document.body || (!args[2] && Array.from(document.querySelectorAll(
    '[aria-busy=true],[role=progressbar]:not([aria-valuenow]),[class*="skeleton" i],[class*="spinner" i]'
)).some(visible))) return {waiting:true};
const modal = dialog(), root = modal || document.body;
const nodes = globalThis.jarvisNodes, elements = [];
const query = normalized(args[0] || '');
let truncated = false;
const add = el => {
    const info = describe(el);
    if (!info || (query && !normalized(info.label).includes(query))) return;
    const pos = point(el);
    if (!pos) return;
    if (elements.length >= 30) { truncated = true; return; }
    const id = elements.length + 1;
    nodes[id] = new WeakRef(el);
    elements.push({id, ...info, pos});
};
// После focus выбранная кнопка не должна потеряться среди первых 30 элементов.
const focused = globalThis.jarvisFocused?.deref();
globalThis.jarvisFocused = null;
if (focused && root.contains(focused) && focused.matches(controls)) add(focused);
// Не даём длинному ряду цифровых кнопок вытеснить навигацию в конце страницы.
const numbers = [];
for (const el of root.querySelectorAll(controls)) {
    if (el === focused) continue;
    if (el.matches('button,a,[role=button],[role=tab]') && /^\s*\d+\s*$/.test(el.textContent)) {
        numbers.push(el);
        continue;
    }
    if (inView(el.getBoundingClientRect())) add(el);
    if (truncated) break;
}
const cards = new Set();
const range = new Range();
let text = '';
for (const node of pageText(root)) {
    if (text.length >= 2500 && (truncated || !query)) break;
    const parent = node.parentElement;
    if (!visible(parent)) continue;
    range.selectNodeContents(node);
    if (!inView(range.getBoundingClientRect())) continue;
    // У некоторых панелей поверх страницы нет role=dialog. Не подмешиваем
    // к их тексту перекрытый код или меню на заднем плане.
    const r = range.getBoundingClientRect();
    const hit = document.elementFromPoint((Math.max(0,r.left)+Math.min(innerWidth,r.right))/2,
                                          (Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2);
    if (hit && !parent.contains(hit) && !hit.contains(parent)) continue;
    if (text.length < 2500) text += clipped(node.data, 2500 - text.length) + ' ';
    if (truncated || parent.closest(controls)) continue;
    const card = controlAt(parent);
    if (card && !cards.has(card)) { cards.add(card); add(card); }
}
for (const el of numbers) {
    if (truncated) break;
    if (inView(el.getBoundingClientRect())) add(el);
}
// Пропускаем кадр целиком при видимых редакторах, заполненных полях и фреймах.
const capture = args[1] && !Array.from(document.querySelectorAll(
    'input,textarea,select,[contenteditable],iframe,embed,object'
)).some(el => visible(el) && (!el.matches('input,textarea') || !!el.value));
const scroll = scrollTargets();
return {text:text.trim(), elements, truncated, capture, title:clipped(document.title,120),
    scope:modal ? 'dialog' : 'viewport', text_truncated:text.length >= 2500,
    can_scroll_up:!!scroll.up, can_scroll_down:!!scroll.down,
    link_count:document.querySelectorAll('a[href]').length};
"""

_OUTLINE = r"""
if (needsUser() || !document.body) return {login:true};
const root = dialog() || document.body;
const offset = args[0], outline = [];
const refs = globalThis.jarvisOutline = new Map();
let index = 0;
const selector = controls + ',h1,h2,h3,h4,h5,h6,[role=heading]';
for (const el of root.querySelectorAll(selector)) {
    if (!el.getClientRects().length ||
        el.closest('[contenteditable],[role=textbox] *,[hidden],textarea,select,iframe,object,embed') ||
        el.querySelector('textarea,[contenteditable],[role=textbox]')) continue;
    const info = describe(el);
    if (!info) continue;
    const heading = el.matches('h1,h2,h3,h4,h5,h6,[role=heading]');
    if (++index <= offset) continue;
    if (outline.length === 32) return {outline, next_offset:index-1};
    refs.set(index, {node:new WeakRef(el), label:info.label, root:new WeakRef(root)});
    outline.push({item:index, kind:heading ? 'heading' : info.kind, label:info.label,
                  ...(info.context ? {context:info.context} : {})});
}
return {outline};
"""

_FOCUS = r"""
const entry = globalThis.jarvisOutline?.get(args[0]);
const el = entry?.node.deref();
if (!el || needsUser() || entry.root.deref() !== (dialog() || document.body) ||
    describe(el)?.label !== entry.label) return false;
globalThis.jarvisFocused = entry.node;
el.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
return true;
"""

_SCROLL = r"""
if (needsUser() || !document.body) return false;
const down = args[0], target = scrollTargets()[down ? 'down' : 'up'];
if (target) target.scrollBy({top:target.clientHeight * (down ? 0.8 : -0.8), behavior:'instant'});
return true;
"""

_ARTICLE = r"""
// Отдельное разрешение на чтение за границами экрана. Собираем именно
// текстовые узлы: innerText всего документа захватил бы и редакторы.
if (needsUser() || !document.body) return {login:true};
const root = dialog() || document.body;
const start = args[0] ?? 0, limit = args.length ? 4000 : 48000;
let block = null, text = '', skipped = 0;
for (const node of pageText(root)) {
    const el = node.parentElement;
    if (!shown(el) || !el.getClientRects().length ||
        el.closest('nav,footer,form,button,[role=button],[role=navigation],[role=textbox],iframe,object,embed')) continue;
    const part = el.closest('h1,h2,h3,h4,h5,li,p,tr,pre,div,section,article');
    const piece = (block !== part ? '\n' : '') + node.data;
    block = part;
    const from = Math.max(0, start-skipped);
    skipped += piece.length;
    if (from >= piece.length) continue;
    text += piece.slice(from, from + limit + 1 - text.length);
    if (text.length > limit) break;
}
// Не разделяем пару UTF-16 между соседними порциями.
const end = text.length > limit && /[\uD800-\uDBFF]/.test(text[limit-1]) ? limit-1 : limit;
return {text:text.slice(0,end), truncated:text.length > end};
"""

_ACT = r"""
const [action, key, expected, text] = args;
const el = globalThis.jarvisNodes?.[key]?.deref();
if (!el || needsUser()) return false;
const actual = describe(el);
if (!actual || actual.kind !== expected.kind || actual.label !== expected.label ||
        actual.context !== expected.context ||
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
    "article": _ARTICLE,
    "find": _FIND,
    "act": _ACT,
    "settled": "return !!globalThis.jarvisChanged && performance.now()-globalThis.jarvisChanged > 180;",
    "scroll": _SCROLL,
    "outline": _OUTLINE,
    "focus": _FOCUS,
}


def page_script(command, url, args):
    # Проверяем адрес внутри того же вызова, что и чтение или действие.
    return ("((url,args) => {if (location.href !== url) return null;\n"
            + _HELPERS + _SCRIPTS[command] + "\n})("
            + json.dumps(url) + "," + json.dumps(args) + ")")
