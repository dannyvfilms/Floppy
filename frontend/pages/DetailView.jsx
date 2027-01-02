import React, { useState } from 'react';
import { ActivityIndicator, Image, Pressable, ScrollView, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { Button } from '../ui/Button';
import { DetailChildren } from '../ui/DetailChildren';
import { DetailRelated, RecommendationSourceMenu } from '../ui/DetailRelated';
import { RECOMMENDATION_SOURCES, pickRecommendationSource, recommendationSources } from '../ui/recommendationSources';
import { RatingStars } from '../ui/RatingStars';
import { DetailSecondary } from '../ui/DetailSecondary';
import { PersonCard } from '../ui/People';
import { personLines } from '../ui/cardModels';
import { useCreditAge } from '../ui/useCreditAge';
import { Rail } from '../ui/Rail';
import { MediaCard } from '../ui/MediaCard';
import {
  DetailActions,
  DetailChips,
  DetailHero,
  DetailMobileHero,
  DetailHeader,
  DetailSection,
  DetailSynopsis,
} from '../ui/DetailComposition';

// One detail content composition for web and Expo. The release detail page is
// server-owned: the browser mounts this view in `header` and `synopsis` parts
// over the existing fallback, while the native screen mounts `full` with the
// shared action sections below. Section order, labels, loading/error states and
// the action intents live here; server forms, dialogs and permissions stay in
// their adapters.

export const detailSectionPlan = [
  { id: 'genres', title: 'Genres' },
  { id: 'providers', title: 'Where to watch' },
  { id: 'score', title: 'Your score' },
  { id: 'progress', title: 'Your progress' },
  { id: 'check-in', title: 'Check-in' },
  { id: 'tracking', title: 'Tracking' },
  { id: 'notes', title: 'Your notes' },
  { id: 'artwork', title: 'Artwork and editions' },
  { id: 'children', title: 'Seasons, episodes and issues' },
  { id: 'related', title: 'Related media' },
  { id: 'activity', title: 'Your activity' },
  { id: 'collection', title: 'Collection' },
  { id: 'history', title: 'Recent history' },
  { id: 'notes', title: 'Your notes' },
];

export const detailLabels = {
  loading: 'Loading detail…',
  retry: 'Try again',
  error: 'The detail could not be loaded.',
};

function PeoplePoster({ person, palette, onOpen, cardWidth, onLoadCreditAge }) {
  const aged = useCreditAge(person, onLoadCreditAge);
  const press = onOpen && person.person_id != null ? () => onOpen(person) : undefined;
  if (!cardWidth) return <PersonCard person={aged} palette={palette} onOpen={press} />;
  return <MediaCard width={cardWidth} palette={palette.mediaCard || palette}
    model={{ title: aged.name, image: { src: aged.imageUrl, fallback: aged.imageFallback },
      // A phone has no hover, so every line the viewer chose shows at rest.
      lines: personLines(aged).map(line => ({ ...line, dormant: true })) }}
    onOpen={press} />;
}

function PeopleSection({ title, people = [], palette, onOpen, cardWidth, onLoadCreditAge, RailComponent = Rail }) {
  if (!people.length) return null;
  // Expo supplies Home's width; web detail casts use their separate media-card adapter.
  return <RailComponent title={title} items={people} itemWidth={cardWidth || 132} itemGap={16}
    windowCards palette={palette}
    renderItem={person => <PeoplePoster person={person} palette={palette} onOpen={onOpen}
      cardWidth={cardWidth} onLoadCreditAge={onLoadCreditAge} />} />;
}

function DetailLinks({ groups = [], palette, onOpen }) {
  const rows = groups.flatMap(group => group.entries || []);
  if (!rows.length) return null;
  return <View style={styles.contentSection}>
    <Text accessibilityRole="header" style={[styles.contentTitle, { color: palette.text }]}>Links</Text>
    <View style={styles.linkGrid}>
      {rows.map((entry, index) => <Pressable key={`${entry.url}-${index}`} accessibilityRole="link"
        accessibilityLabel={entry.label} onPress={() => onOpen?.(entry.url)}
        style={[styles.linkChip, { borderColor: palette.border, backgroundColor: palette.surface }]}>
        {entry.logo_src ? <Image source={{ uri: entry.logo_src }} resizeMode="contain" style={styles.linkLogo}
          accessibilityLabel={`${entry.label} logo`} /> : null}
        <Text style={{ color: palette.text }}>{entry.label}</Text>
      </Pressable>)}
    </View>
  </View>;
}

function orderedSections(model) {
  const supplied = new Map((model?.sections || []).map(section => [section.id, section]));
  const merged = detailSectionPlan.map(plan => {
    const section = supplied.get(plan.id);
    supplied.delete(plan.id);
    return section ? { ...plan, ...section } : null;
  }).filter(Boolean);
  return [...merged, ...supplied.values()];
}

export function DetailView({
  model = {},
  labels = {},
  palette = {},
  part = 'full',
  showArtwork = true,
  stackedHeader = true,
  renderSynopsis,
  sectionBodies = {},
  loading = false,
  error = '',
  onRetry,
  onOpenItem,
  onOpenTitle,
  onOpenExternal,
  onOpenVideo,
  onLoadMore,
  onChildAction,
  onChildSortChange,
  onRate,
  onRateChild,
  onRateMain,
  hideContent = false,
  actionsSlot,
  scoreSlot,
  sectionsSlot,
  childrenSlot,
  sectionSlots,
  collectedPlatforms,
  childSlots,
  noticeSlot,
  headerSlot,
  ratingInScoreRow = false,
  onOpenPerson,
onLoadCreditAge,
  onOpenStudio,
  onOpenGameGroup,
  onVideoGameSearch,
  onVideoGameChange,
  onPersonalAction,
  onOpenMetadata,
  children,
  heroViewport,
  shelfCardWidth,
  railComponent: RailComponent = Rail,
  relatedMode,
  onRelatedModeChange,
  relatedMenu,
  recommendationSource,
  onRecommendationSourceChange,
}) {
  const copy = { ...detailLabels, ...(labels || {}) };
  const { width } = useWindowDimensions();
  const [pickedSource, setPickedSource] = useState(null);

  if (part === 'header') {
    return <DetailHeader model={model} labels={labels} palette={palette} showArtwork={showArtwork} />;
  }

  if (part === 'synopsis') {
    return renderSynopsis
      ? renderSynopsis({ model, labels, palette })
      : <DetailSynopsis model={model} labels={labels} palette={palette} />;
  }

  const sections = orderedSections(model);
  const hasSections = sections.some(section => section.body || sectionBodies[section.id]);
  const childContent = model.children ? <DetailChildren model={model.children}
    labels={model.childLabels || labels} palette={palette} variant="detail"
    sortOptions={model.children.sortOptions} sort={model.children.sort} direction={model.children.direction}
    onSortChange={onChildSortChange}
    onOpenSeason={season => onOpenItem?.(season.identity)}
    onOpenChild={item => onOpenItem?.(item.identity)}
    onAction={(key, item) => onChildAction?.(key, item)}
    onRate={(item, score) => onRateChild?.(item, score)}
    onLoadMore={model.children.nextPage ? onLoadMore : undefined}
    loadMoreLabel={model.children.nextLabel} /> : null;
  const childSection = model.children?.kind === 'issue' ? 'issues'
    : model.children?.episodes?.length ? 'episodes' : 'seasons';
  const related = (model.relatedSections || []).filter(section => !RECOMMENDATION_SOURCES.some(source => source.sectionId === section.id));
  const sources = recommendationSources(model.relatedSections || []);
  const shown = pickRecommendationSource(sources, recommendationSource ?? pickedSource);
  const pickSource = value => {
    setPickedSource(value);
    onRecommendationSourceChange?.(value);
  };
  const recommendationRail = shown ? <RailComponent key={shown.value} title="Recommendations"
    headerAccessory={sources.length > 1 ? <RecommendationSourceMenu sources={sources} selected={shown.value}
      onSelect={pickSource} label="Recommendation source" Menu={relatedMenu}
      palette={palette.surface ? palette : undefined} /> : null}
    items={shown.section.items} itemWidth={shelfCardWidth || 144} itemGap={16} windowCards palette={palette}
    renderItem={item => <MediaCard model={{ ...(item.model || item), altTitle: null }} width={shelfCardWidth || 144} palette={palette.mediaCard || palette}
      onOpen={() => onOpenItem?.(item.model || item)} onOpenLink={onOpenExternal}
      onRate={score => onRate?.(item.model || item, score)} />} /> : null;
  const secondarySections = {
    ...sectionSlots,
    ...childSlots,
    ...(childContent && !childSlots?.[childSection] ? { [childSection]: childContent } : {}),
    cast: model.people?.cast?.length ? <PeopleSection title="Cast" people={model.people.cast} palette={palette} onOpen={onOpenPerson} onLoadCreditAge={onLoadCreditAge} cardWidth={shelfCardWidth} RailComponent={RailComponent} /> : null,
    crew: model.people?.crew?.length ? <PeopleSection title="Crew" people={model.people.crew} palette={palette} onOpen={onOpenPerson} onLoadCreditAge={onLoadCreditAge} cardWidth={shelfCardWidth} RailComponent={RailComponent} /> : null,
    related: related.length || model.steamDlcs?.length ? <DetailRelated
      model={{ sections: related, steamDlcs: model.steamDlcs || [],
        mediaType: model.identity?.mediaType || model.mediaType || '',
        supportedCategories: model.relatedSupportedCategories || [] }}
      labels={model.relatedLabels || labels}
      palette={palette.mediaCard || palette} onOpen={onOpenItem} onOpenLink={onOpenExternal}
      onOpenExternal={onOpenExternal} onRate={onRate}
      mode={relatedMode} onModeChange={onRelatedModeChange} Menu={relatedMenu} menuPalette={palette.surface ? palette : undefined}
      RailComponent={RailComponent} railPalette={palette} cardWidth={shelfCardWidth || 144} /> : null,
    recommendations: recommendationRail,
  };
  const immersive = Boolean(heroViewport || width < 768) && Boolean(model?.artwork?.backdrop);
  // A wide screen (iPhone Duo open, iPad) puts the actions, rating and synopsis beside the
  // poster, as the web page does. Stacked under a tall poster they push the notes off screen.
  const beside = !immersive && showArtwork && width >= 768;
  const actions = actionsSlot || <DetailActions model={model} labels={labels} palette={palette} />;
  const lead = <>
    {scoreSlot || null}
    {!model.secondary ? <><DetailChips chips={model.scoreChips || []} palette={palette} onOpen={onOpenExternal} />
    <DetailLinks groups={model.linkSections} palette={palette} onOpen={onOpenExternal} /></> : null}
    {renderSynopsis
      ? renderSynopsis({ model, labels, palette })
      : <DetailSynopsis model={model} labels={labels} palette={palette} />}
    {!ratingInScoreRow && model.viewerRating?.editable ? <View style={[styles.contentSection, styles.viewerRating, { backgroundColor: palette.surface, borderColor: palette.border }]}>
      <Text accessibilityRole="header" style={[styles.contentTitle, { color: palette.text }]}>Your rating</Text>
      <RatingStars scaleMax={model.viewerRating.scaleMax || 10} value={model.viewerRating.value}
        label="Your rating" palette={{ lit: '#facc15', unlit: palette.surfaceStrong, muted: palette.textMuted, focusStyle: {} }}
        renderStar={lit => <Text style={{ color: lit ? '#facc15' : palette.surfaceStrong, fontSize: 22 }}>★</Text>}
        onSelect={onRateMain} />
    </View> : null}
  </>;

  return <View style={styles.root}>
    {error ? <View style={[styles.notice, { borderColor: palette.danger }]}>
      <Text accessibilityLiveRegion="polite" style={[styles.noticeText, { color: palette.danger }]}>{error || copy.error}</Text>
      {onRetry ? <Button label={copy.retry} tone="surface" onPress={onRetry} /> : null}
    </View> : null}
    {/* A title already known from the tapped card shows while the rest loads. */}
    {loading && model.seeded && part !== 'sections' ? <DetailHeader model={model} labels={labels} palette={palette}
      showArtwork={showArtwork} compact={Boolean(heroViewport) && width < 768} stacked={stackedHeader && width < 768}
      viewportWidth={heroViewport?.width || width} /> : null}
    {loading ? <View accessibilityLiveRegion="polite" style={styles.loading}>
      <ActivityIndicator color={palette.accent || '#6366f1'} />
      <Text style={[styles.loadingText, { color: palette.textMuted || '#a1a1aa' }]}>{copy.loading}</Text>
    </View> : !hideContent ? <>
      {part !== 'sections' ? <>
        {immersive ? <DetailMobileHero model={model} palette={palette} onOpenItem={onOpenItem} onOpenTitle={onOpenTitle} actions={actionsSlot} viewport={heroViewport} /> : <>
          <DetailHero model={model} palette={palette} onOpenVideo={onOpenVideo} />
          <DetailHeader model={model} labels={labels} palette={palette} showArtwork={showArtwork} onOpenTitle={onOpenTitle} onOpenItem={onOpenItem}
            compact={Boolean(heroViewport) && width < 768} stacked={stackedHeader && width < 768}
            viewportWidth={heroViewport?.width || width}>
            {headerSlot}
            {beside ? <View style={styles.besidePoster}>{actions}{lead}</View> : null}
          </DetailHeader>
          {beside ? null : actions}
        </>}
        {beside ? null : lead}
      </> : null}
      {model.secondary ? <>
        {noticeSlot}
        <DetailSecondary model={model.secondary} sections={secondarySections} palette={palette} collectedPlatforms={collectedPlatforms}
          onOpenPerson={onOpenPerson} onOpenStudio={onOpenStudio} onOpenGameGroup={onOpenGameGroup}
          onOpenGame={(href, game) => onOpenItem?.({ ...game, mediaType: 'game', mediaId: game.media_id, href })}
          onOpenItem={onOpenItem}
          onVideoGameSearch={onVideoGameSearch} onVideoGameChange={onVideoGameChange} onPersonalAction={onPersonalAction}
          onOpenLink={onOpenMetadata || onOpenExternal} promote={Boolean(model.artwork?.backdrop || model.artwork?.gallery?.photos?.length)} />
      </> : <>
      {hasSections ? sections.map(section => {
        const body = sectionBodies[section.id] || section.body;
        if (!body && !section.copy) return null;
        return <DetailSection key={section.id || section.title}
          section={{ ...section, body }} palette={palette} />;
      }) : null}
      {sectionsSlot || null}
      {childrenSlot || null}
      {model.children ? <DetailChildren
        model={model.children}
        labels={model.childLabels || labels}
        palette={palette}
        variant="detail"
        sortOptions={model.children.sortOptions} sort={model.children.sort} direction={model.children.direction}
        onSortChange={onChildSortChange}
        onOpenSeason={season => onOpenItem?.(season.identity)}
        onOpenChild={item => onOpenItem?.(item.identity)}
        onAction={(key, item) => onChildAction?.(key, item)}
        onRate={(item, score) => onRateChild?.(item, score)}
        onLoadMore={model.children.nextPage ? onLoadMore : undefined}
        loadMoreLabel={model.children.nextLabel}
      /> : null}
      {(secondarySections.cast || secondarySections.crew || model.relatedSections?.length || model.steamDlcs?.length) ? <View style={styles.relatedRows}>
      {secondarySections.cast}
      {secondarySections.crew}
      {(related.length || model.steamDlcs?.length) ? <DetailRelated
        model={{ sections: related, steamDlcs: model.steamDlcs || [],
          mediaType: model.identity?.mediaType || model.mediaType || '',
          supportedCategories: model.relatedSupportedCategories || [] }}
        labels={model.relatedLabels || labels}
        palette={palette.mediaCard || palette}
        onOpen={onOpenItem}
        onOpenLink={onOpenExternal}
        onOpenExternal={onOpenExternal}
        onRate={onRate}
        mode={relatedMode}
        onModeChange={onRelatedModeChange}
        Menu={relatedMenu} menuPalette={palette.surface ? palette : undefined}
      RailComponent={RailComponent} railPalette={palette} cardWidth={shelfCardWidth || 144}
        web={false}
      /> : null}
      {secondarySections.recommendations}
      </View> : null}
      </>}
    </> : null}
    {children || null}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 18, minWidth: 0 },
  besidePoster: { gap: 16, marginTop: 8 },
  relatedRows: { gap: 12 },
  notice: { gap: 8, borderWidth: 1, borderRadius: 8, padding: 12, alignItems: 'flex-start' },
  noticeText: { fontSize: 13, lineHeight: 18 },
  loading: { alignItems: 'center', justifyContent: 'center', gap: 10, paddingVertical: 48 },
  loadingText: { fontSize: 13 },
  contentSection: { gap: 12, width: '100%' },
  viewerRating: { borderWidth: 1, borderRadius: 10, padding: 12, maxWidth: 360 },
  contentTitle: { fontSize: 20, lineHeight: 26, fontWeight: '700' },
  peopleGrid: { gap: 10 },
  personCard: { width: 104, borderWidth: 1, borderRadius: 8, overflow: 'hidden', paddingBottom: 8 },
  personImage: { width: '100%', aspectRatio: 2 / 3 },
  personPlaceholder: { alignItems: 'center', justifyContent: 'center' },
  personName: { paddingHorizontal: 7, paddingTop: 7, fontSize: 12, fontWeight: '600' },
  personRole: { paddingHorizontal: 7, paddingTop: 2, fontSize: 10, lineHeight: 14 },
  linkGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  linkChip: { minHeight: 36, borderWidth: 1, borderRadius: 18, flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 12 },
  linkLogo: { width: 16, height: 16 },
});
