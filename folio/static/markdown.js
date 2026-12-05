'use strict';
// Complete open delimiters only for the temporary preview; stored text stays untouched.
function streamingMarkdown(text) {
  let fence = null;
  const lines = text.split('\n').map((line) => {
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})/);
    if (marker) {
      if (!fence) fence = marker[1];
      else if (marker[1][0] === fence[0] && marker[1].length >= fence.length) fence = null;
      return line;
    }
    if (fence) return line;
    if (/^ {0,3}#{1,6}$/.test(line)) return '';
    // Keep inline code literal, including stars inside it.
    const prefix = line.match(/^(\s*(?:[-+*]|\d+[.)])\s+)/)?.[0] || '';
    return (
      prefix +
      line
        .slice(prefix.length)
        .split(/(`+[^`]*(?:`+|$))/g)
        .map((part) => {
          if (part.startsWith('`')) {
            const ticks = part.match(/^`+/)[0];
            return part.length === ticks.length ? '' : part.endsWith(ticks) ? part : part + ticks;
          }
          const stack = [];
          const tokens = part.match(/(?<!\\)\*\*|(?<!\\)__|(?<![\\\w])_(?!\s)|(?<!\\)\*/g) || [];
          for (const token of tokens) {
            if (stack[stack.length - 1] === token) stack.pop();
            else stack.push(token);
          }
          // A delimiter arriving alone is held until its text arrives.
          const tail = part.match(/(?<!\\)(\*{1,3}|_{1,2})$/);
          if (tail && stack.join('') === tail[1]) return part.slice(0, -tail[1].length);
          return part + stack.reverse().join('');
        })
        .join('')
    );
  });
  return lines.join('\n') + (fence ? '\n' + fence : '');
}
// Reconcile sanitized nodes in place so existing paragraphs and tables stay mounted.
function reconcileMarkdown(target, source) {
  let index = 0;
  for (const next of [...source.childNodes]) {
    const current = target.childNodes[index];
    if (!current || current.nodeType !== next.nodeType || current.nodeName !== next.nodeName) {
      if (current) current.replaceWith(next);
      else target.append(next);
    } else if (current.nodeType === Node.TEXT_NODE) {
      if (current.data !== next.data) current.data = next.data;
    } else {
      for (const attr of [...current.attributes])
        if (!next.hasAttribute(attr.name)) current.removeAttribute(attr.name);
      for (const attr of [...next.attributes])
        if (current.getAttribute(attr.name) !== attr.value)
          current.setAttribute(attr.name, attr.value);
      reconcileMarkdown(current, next);
    }
    index++;
  }
  while (target.childNodes.length > index) target.lastChild.remove();
}
window.FolioMarkdown = {
  render(text, node, streaming = false) {
    if (streaming) text = streamingMarkdown(text);
    const html = window.marked.parse(text, { gfm: true, breaks: true, async: false });
    const fragment = window.DOMPurify.sanitize(html, {
      RETURN_DOM_FRAGMENT: true,
      ALLOWED_TAGS: [
        'p',
        'br',
        'strong',
        'em',
        'del',
        'a',
        'ul',
        'ol',
        'li',
        'h1',
        'h2',
        'h3',
        'h4',
        'blockquote',
        'pre',
        'code',
        'table',
        'thead',
        'tbody',
        'tr',
        'th',
        'td',
        'hr',
      ],
      ALLOWED_ATTR: ['href', 'title', 'start'],
      ALLOW_DATA_ATTR: false,
    });
    const sources = new Map(
      (node._folioSources || []).map((source) => [String(source.id), source]),
    );
    const walker = document.createTreeWalker(fragment, NodeFilter.SHOW_TEXT);
    const texts = [];
    while (walker.nextNode()) texts.push(walker.currentNode);
    for (const text of texts) {
      if (text.parentElement?.closest('a,pre,code') || !/\[\d+\]/.test(text.data)) continue;
      const replacement = document.createDocumentFragment();
      let start = 0;
      for (const match of text.data.matchAll(/\[(\d{1,3})\]/g)) {
        replacement.append(document.createTextNode(text.data.slice(start, match.index)));
        const source = sources.get(match[1]);
        if (source && /^https?:\/\//i.test(source.url)) {
          const anchor = document.createElement('a');
          anchor.href = source.url;
          anchor.textContent = `[${match[1]}]`;
          replacement.append(anchor);
        } else replacement.append(document.createTextNode(match[0]));
        start = match.index + match[0].length;
      }
      replacement.append(document.createTextNode(text.data.slice(start)));
      text.replaceWith(replacement);
    }
    for (const a of fragment.querySelectorAll('a')) {
      const href = a.getAttribute('href') || '';
      if (!/^https?:\/\//i.test(href)) {
        a.replaceWith(document.createTextNode(a.textContent));
        continue;
      }
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      if (sources.size || node._researchActive) {
        const source = [...sources.values()].find((source) => source.url === href);
        if (!source) {
          a.replaceWith(document.createTextNode(a.textContent + ' (unverified link)'));
          continue;
        }
        if (/^\[?\d+\]?$/.test(a.textContent)) {
          a.textContent = `[${source.id}]`;
          a.className = 'citation';
          a.title = source.title;
          a.setAttribute('aria-label', `Source ${source.id}: ${source.title}`);
        }
      }
    }
    for (const table of fragment.querySelectorAll('table')) {
      const wrap = document.createElement('div');
      wrap.className = 'rich-table';
      wrap.tabIndex = 0;
      wrap.setAttribute('role', 'region');
      wrap.setAttribute('aria-label', 'Scrollable response table');
      table.replaceWith(wrap);
      wrap.append(table);
    }
    node.classList.add('rich-text');
    reconcileMarkdown(node, fragment);
  },
};
