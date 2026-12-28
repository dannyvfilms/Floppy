// Recommendations is one row with a source picker, never two rows or a mixed list.
export const RECOMMENDATION_SOURCES = [
  { value: 'tmdb', label: 'TMDB', sectionId: 'recommendations' },
  { value: 'trakt', label: 'Trakt', sectionId: 'trakt_recommendations' },
];

// Shares the Related Titles per-media-type preference map under its own key.
export const recommendationModeKey = mediaType => `recommendations:${mediaType}`;

// The saved source when this title has it, else the first one it does have.
export function pickRecommendationSource(sources, saved) {
  return sources.find(source => source.value === saved) || sources[0];
}

export function recommendationSources(sections = []) {
  return RECOMMENDATION_SOURCES.map(source => ({
    ...source, section: sections.find(section => section.id === source.sectionId),
  })).filter(source => source.section?.items?.length);
}
