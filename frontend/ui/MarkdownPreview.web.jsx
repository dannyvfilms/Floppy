import { uiText } from './uiText';
import React from 'react';

const SAFE_PROTOCOLS = ['http:', 'https:', 'mailto:'];

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function sanitizeLink(href, protocols = SAFE_PROTOCOLS) {
  if (!href) return null;
  try {
    const url = new URL(href, window.location.origin);
    if (protocols.includes(url.protocol)) return url.href;
  } catch (error) {
    // Invalid URLs render as plain text.
  }
  return null;
}

const getRenderer = (() => {
  let renderer = null;
  return () => {
    if (!window.marked) return null;
    if (renderer) return renderer;
    renderer = new window.marked.Renderer();
    renderer.html = html => escapeHtml(html);
    // Bare elements only: typography lives in the shared .floppy-article
    // prose styles (static/css/input.css), so the editor preview and every
    // published surface render the same hierarchy in every theme.
    renderer.heading = (text, level) => `<h${level}>${text}</h${level}>`;
    renderer.paragraph = text => `<p>${text}</p>`;
    renderer.list = (body, ordered) => {
      const tag = ordered ? 'ol' : 'ul';
      return `<${tag}>${body}</${tag}>`;
    };
    renderer.blockquote = quote => `<blockquote>${quote}</blockquote>`;
    renderer.code = code => `<pre><code>${escapeHtml(code)}</code></pre>`;
    renderer.codespan = code => `<code>${escapeHtml(code)}</code>`;
    renderer.del = text => `<del>${text}</del>`;
    renderer.table = (header, body) => {
      const label = escapeHtml(window.gettext ? window.gettext('Table') : 'Table');
      return `<div class="floppy-article-table" tabindex="0" role="region" aria-label="${label}"><table><thead>${header}</thead><tbody>${body}</tbody></table></div>`;
    };
    renderer.hr = () => '<hr>';
    renderer.link = (href, title, text) => {
      const safeHref = sanitizeLink(href);
      if (!safeHref) return text;
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
      return `<a href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer"${titleAttr}>${text}</a>`;
    };
    renderer.image = (href, title, text) => {
      const safeHref = sanitizeLink(href, ['http:', 'https:']);
      if (!safeHref) {
        return `<span>[${escapeHtml(window.gettext ? window.gettext('image') : 'image')}${text ? `: ${escapeHtml(text)}` : ''}]</span>`;
      }
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
      return `<img src="${escapeHtml(safeHref)}" alt="${escapeHtml(text || '')}"${titleAttr} loading="lazy" decoding="async">`;
    };
    window.marked.setOptions({ gfm: true, breaks: true, mangle: false, headerIds: false });
    return renderer;
  };
})();

export function renderMarkdownHtml(input) {
  const renderer = getRenderer();
  if (renderer && window.marked && typeof window.marked.parse === 'function') {
    return `<div class="floppy-article">${window.marked.parse(String(input || ''), { renderer })}</div>`;
  }
  return `<div class="floppy-article"><p>${escapeHtml(input || '').replace(/\n/g, '<br>')}</p></div>`;
}

export function MarkdownPreview({ markdown, labels = {}, palette: _palette }) {
  const source = String(markdown ?? '');
  if (!source.trim()) {
    return <div className="text-sm text-gray-400">{labels.emptyPreview || uiText('Nothing to preview yet.')}</div>;
  }
  return <div
    className="text-sm text-[var(--color-text-secondary)]"
    dangerouslySetInnerHTML={{ __html: renderMarkdownHtml(source) }} />;
}
