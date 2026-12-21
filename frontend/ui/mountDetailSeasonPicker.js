import { createElement } from 'react';
import { mountRoot } from '../settings/root';
import { readThemePalette } from '../providers/transport.web';
import { SeasonPicker } from './SeasonPicker';

// Choosing a season is a page change to the link the server rendered.
const openSeason = href => window.location.assign(href);

// The server renders the season links inside the host as its no-script fallback;
// read the options from them so Django stays the owner of URLs, titles and dates.
export function mountDetailSeasonPicker(host) {
  const options = [...host.querySelectorAll('[data-season-option]')].map(link => ({
    key: link.dataset.key, number: Number(link.dataset.number), label: link.dataset.title,
    detail: link.dataset.detail, href: link.getAttribute('href'), current: link.dataset.current === 'true',
  }));
  const current = options.find(option => option.current);
  return mountRoot(host, createElement(SeasonPicker, {
    label: host.dataset.label, options, currentKey: current?.key, palette: readThemePalette(),
    accessibilityLabel: host.dataset.selectLabel, closeLabel: host.dataset.closeLabel,
    textStyle: { color: 'inherit', fontSize: 'inherit', fontWeight: 'inherit' },
    onSelect: option => openSeason(option.href),
  }));
}
