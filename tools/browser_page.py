"""Снимок видимой области. Модель получает текст и номера, без HTML и значений полей."""

# Оба скрипта постоянны. Параметры модели никогда не исполняются как код.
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

_SNAPSHOT = "() => {" + _HELPERS + r"""
if (needsUser()) return {data: {login:true}, nodes: {}};
const nodes = {}, elements = [];
for (const el of document.querySelectorAll(
    'a[href],button,input,textarea,[contenteditable=true],[role=button],[role=link],[role=tab],[role=menuitem]')) {
    const info = describe(el);
    if (!info) continue;
    const id = elements.length + 1;
    nodes[id] = el;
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
return {data: {text:text.trim(), elements, link_count:document.querySelectorAll('a[href]').length}, nodes};
}"""

_CHECK = "(el) => {" + _HELPERS + "return needsUser() ? null : describe(el);}"


def describe_element(element):
    return element.evaluate(_CHECK)


def inspect_page(page):
    snapshot = page.evaluate_handle(_SNAPSHOT)
    # Считываем оба свойства за одно обращение к браузеру.
    properties = {}
    try:
        properties = snapshot.get_properties()
        result = properties["data"].json_value()
        handles = properties["nodes"].get_properties()
        targets = {}
        for item in result.get("elements", []):
            key = str(item["id"])
            # Адрес нужен только для локального подтверждения и проверки перед кликом.
            targets[key] = (handles[key].as_element(), {k: v for k, v in item.items() if k != "id"})
            item.pop("href")
        return result, targets
    finally:
        for value in properties.values():
            value.dispose()
        snapshot.dispose()
