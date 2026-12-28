import test from 'node:test';
import assert from 'node:assert/strict';
import { inlineMarkdown, nativeMarkdownHref } from '../frontend/ui/markdown.js';

test('native preview opens only absolute web and mail links', () => {
  for (const href of ['https://example.com/path?q=1', 'http://example.com', 'mailto:person@example.com']) {
    assert.equal(nativeMarkdownHref(href), href);
  }
  for (const href of ['javascript:alert(1)', 'data:text/html,test', '//example.com', '/relative',
    'https:example.com', 'https://example.com\nother', 'https://example.com\\other', '']) {
    assert.equal(nativeMarkdownHref(href), null, href);
  }
});

test('preview tokens retain safe link targets and reject unsafe ones', () => {
  const tokens = inlineMarkdown('[site](https://example.com) [bad](javascript:alert)');
  assert.equal(tokens.find(token => token.text === 'site').href, 'https://example.com');
  assert.equal(tokens.find(token => token.text === 'bad').href, null);
});
