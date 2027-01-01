import { distinctArtwork } from './statisticsHighlightScope.js';
import { formatRating } from './statisticsInsights.mjs';

export const timeOrder = (a, b) =>
  b.minutes - a.minutes || b.count - a.count || a.title.localeCompare(b.title);

const UNKNOWN_RANK = Number.MAX_SAFE_INTEGER;
const byCasefold = (a, b) => {
  const left = a.toLowerCase();
  const right = b.toLowerCase();
  return left < right ? -1 : left > right ? 1 : 0;
};
const byCredit = (a, b) =>
  (a.creditRank ?? UNKNOWN_RANK) - (b.creditRank ?? UNKNOWN_RANK) ||
  byCasefold(a.title, b.title);

// Studios that contributed exactly the same titles for exactly the same
// unrounded duration are one interest with several names, not several
// ranking positions. The fingerprint uses the full canonical title set the
// server sends (`titleKeys`); snapshots from before that field fall back to
// the contributor rows shipped with the entry.
function studioFingerprint(row) {
  const keys = row.titleKeys?.size
    ? [...row.titleKeys]
    : row.rows.map(entry => `${entry.kind}:${entry.key}`);
  return `${row.scoreTenths ?? row.minutes}\u0000${[...new Set(keys)].sort().join('\u0000')}`;
}

function consolidateStudios(rows) {
  const groups = new Map();
  for (const row of rows) {
    const fingerprint = studioFingerprint(row);
    if (!groups.has(fingerprint)) groups.set(fingerprint, []);
    groups.get(fingerprint).push(row);
  }
  return [...groups.values()].map(members => {
    const ordered = [...members].sort(byCredit);
    const representative = ordered[0];
    const seen = new Set();
    const titles = [];
    for (const member of ordered) {
      for (const entry of member.rows) {
        const key = `${entry.kind}:${entry.key}`;
        if (seen.has(key)) continue;
        seen.add(key);
        titles.push(entry);
      }
    }
    return {
      ...representative,
      rows: titles,
      studios: ordered.map(member => member.title),
      studioCount: ordered.length,
    };
  });
}

export function interestRows(groups, kinds, contributors, dimension, { rating = false, scale = 10 } = {}) {
  const studios = dimension === 'studios';
  const merged = new Map();
  for (const kind of kinds) {
    for (const row of groups?.[kind] || []) {
      if (!merged.has(row.group)) {
        merged.set(row.group, {
          ...row, key: row.group, minutes: 0, count: 0, rows: [], titleKeys: new Set(),
          ...(rating ? { scoreTenths: 0 } : {}),
        });
      }
      const match = merged.get(row.group);
      match.minutes += row.minutes || 0;
      match.count += row.count;
      if (rating) match.scoreTenths += row.scoreTenths;
      match.rows.push(...row.rows.map(key => contributors[key]).filter(Boolean));
      if (studios) {
        for (const titleKey of row.titleKeys || []) match.titleKeys.add(titleKey);
        const rank = Number.isFinite(row.creditRank) ? row.creditRank : UNKNOWN_RANK;
        match.creditRank = Math.min(match.creditRank ?? UNKNOWN_RANK, rank);
      }
    }
  }
  const pooled = studios ? consolidateStudios([...merged.values()]) : [...merged.values()];
  const ratingOrder = (a, b) => b.scoreTenths * a.count - a.scoreTenths * b.count
    || b.count - a.count || byCasefold(a.title, b.title) || a.key.localeCompare(b.key);
  const rowOrder = rating ? (a, b) => b.score - a.score || byCasefold(a.title, b.title) || a.key.localeCompare(b.key) : timeOrder;
  const ranked = pooled.sort(rating ? ratingOrder : timeOrder).slice(0, 20).map(row => {
    const rows = row.rows.sort(rowOrder).slice(0, 20);
    const artworkChoices = rows.filter(entry => entry.image);
    const { titleKeys, ...entry } = row;
    const average = rating ? row.scoreTenths / (row.count * (scale === 5 ? 20 : 10)) : null;
    return { ...entry, rows, artworkChoices, image: artworkChoices[0]?.image, href: artworkChoices[0]?.href,
      ...(rating ? { average, metricLabel: `${formatRating(average)}/${scale}`, barValue: average / scale } : {}) };
  });
  return distinctArtwork(ranked).map(row => {
    // A tag's own artwork replaces the borrowed title art.
    if (row.cover) return { ...row, image: row.cover, landscape: undefined };
    const selected = row.artworkChoices.find(choice => choice.image === row.image && choice.href === row.href);
    return { ...row, landscape: selected?.landscape, artworkTypeLabel: selected?.typeLabel,
      artworkKind: selected?.kind };
  });
}
