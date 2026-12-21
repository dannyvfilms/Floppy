// Puts the parts the Statistics page reads on demand (statistics_deferred.py)
// back into the model. Pure functions: the page's loader lives in
// statisticsDetail.web.js and Expo, which receives the whole model, never needs
// them.

export const interestKey = (mode, rating) => `interests:${rating ? 'rating' : 'top'}:${mode}`;
export const storyKey = scope => `story:${scope}`;
export const DAILY_KEY = 'daily';
export const streakKey = kind => `streak:${kind}`;

export function detailQuery(section, params = {}) {
  return { section, ...params };
}

export function mergeRankings(rankings, results) {
  if (!rankings) return rankings;
  let merged = rankings;
  for (const [key, detail] of results) {
    if (!key.startsWith('interests:') || !detail?.mode) continue;
    const groupsField = detail.rating ? 'ratingInterests' : 'interests';
    const rowsField = detail.rating ? 'ratingContributorRows' : 'contributorRows';
    if (merged[groupsField]?.[detail.mode]) continue;
    merged = {
      ...merged,
      [groupsField]: { ...merged[groupsField], [detail.mode]: detail.groups || {} },
      [rowsField]: { ...merged[rowsField], ...detail.contributorRows },
    };
  }
  return merged;
}

export function mergeStory(story, results) {
  if (!story?.deferredScopes?.length) return story;
  let byScope = story.byScope || {};
  for (const [key, detail] of results) {
    if (key.startsWith('story:') && detail?.observations && !byScope[detail.scope]) {
      byScope = { ...byScope, [detail.scope]: detail.observations };
    }
  }
  return byScope === story.byScope ? story : { ...story, byScope };
}

// The story scope a selection needs that the page did not carry, if any.
export function missingStoryScope(story, selectedTypes) {
  if (selectedTypes.length !== 1) return null;
  const [type] = selectedTypes;
  return story?.deferredScopes?.includes(type) && !story.byScope?.[type] ? type : null;
}

// Streak types whose ranked rows were left out and have since been read.
export function mergeStreaks(insights, results) {
  const byType = insights?.streaks?.by_type;
  if (!byType) return insights;
  let merged = byType;
  for (const [key, detail] of results) {
    const item = key.startsWith('streak:') && detail?.rankings ? merged[detail.kind] : null;
    if (item?.rankings_deferred) {
      merged = { ...merged, [detail.kind]: { ...item, rankings: detail.rankings, rankings_deferred: false } };
    }
  }
  return merged === byType ? insights : { ...insights, streaks: { ...insights.streaks, by_type: merged } };
}
