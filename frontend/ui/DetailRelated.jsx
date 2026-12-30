import { uiLabels, uiText } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Rail } from './Rail';
import { MediaCard } from './MediaCard';
import { dlcCardModel } from './cardModels';
import { RatingStars } from './RatingStars';
import { ToolbarMenu } from './StatisticsToolbar';
import {
  normalizeRelatedMode, relatedModeLabel, relatedModeOptions,
  selectRelatedSections, selectSteamDlcs,
} from './relatedTitleModel';
import { RECOMMENDATION_SOURCES } from './recommendationSources';
import { themePalette } from './themePalette';

const DEFAULT_LABELS = uiLabels({
  showMore: 'Show more',
  showLess: 'Show less',
  dlcs: 'DLCs',
  empty: 'No related media available.',
  loading: 'Loading related media…',
  altTitle: 'Show alternative title',
  nextEpisode: 'Jump to next episode',
  noStatus: 'No Status',
  rate: 'Rate',
  close: uiText('Close'),
  relatedTitle: 'Related titles',
  relatedAll: 'All',
  relatedNone: 'Nothing in this category for this title.',
  relatedCategories: {},
});

const DEFAULT_PALETTE = themePalette([
  'card', 'text', 'textSecondary', 'textMuted', 'border', 'link', 'star', 'placeholder',
], {
  chipBackground: 'rgba(24, 24, 27, 0.92)',
  chipText: '#ffffff',
  progressTrack: 'rgba(24, 24, 27, 0.6)',
  progressFill: '#6366f1',
  progressPaused: 'rgba(99, 102, 241, 0.4)',
  rating: { lit: '#facc15', unlit: '#52525b', muted: '#a1a1aa', focusStyle: {} },
});

function resolvePalette(palette) {
  return {
    ...DEFAULT_PALETTE,
    ...(palette || {}),
    rating: { ...DEFAULT_PALETTE.rating, ...(palette?.rating || {}) },
  };
}

function resolveLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function defaultRenderRating({ value, label, scaleMax, palette, onSelect }) {
  return <RatingStars scaleMax={scaleMax} value={value} label={label} onSelect={onSelect}
    palette={palette}
    renderStar={lit => <Text style={[styles.star, { color: lit ? palette.lit : palette.unlit }]}>★</Text>} />;
}

function RelatedCard({ item, width, labels, palette, onOpen, onOpenLink, onAction, onRate, renderRating, renderActionIcon }) {
  const model = item?.model || item;
  if (!model) return null;
  const card = <MediaCard
    model={model}
    width={width}
    labels={labels}
    palette={palette}
    style={undefined}
    onOpen={onOpen ? () => onOpen(model) : undefined}
    onOpenLink={onOpenLink}
    onAction={onAction ? action => onAction(model, action) : undefined}
    onRate={onRate ? score => onRate(model, score) : undefined}
    renderRating={renderRating}
    renderActionIcon={renderActionIcon} />;
  return <View style={[styles.cardWrap, { width }, item?.active && styles.activeCard, item?.active && { borderColor: palette.link }]}>
    {card}
  </View>;
}

// One shelf (S-SHELF): the section's title and a single horizontal rail of the shared media card.
function RelatedSection({
  section,
  cardWidth,
  labels,
  palette,
  onOpen,
  onOpenLink,
  onAction,
  onRate,
  renderRating,
  renderActionIcon,
  RailComponent,
  railPalette,
  web = false,
}) {
  const items = section.items || [];
  if (!items.length) return null;
  return <RailComponent title={section.label} items={items} itemWidth={cardWidth} itemGap={16}
    windowCards={!web} palette={railPalette}
    renderItem={item => <RelatedCard item={item} width={cardWidth} labels={labels} palette={palette}
      onOpen={onOpen} onOpenLink={onOpenLink} onAction={onAction} onRate={onRate}
      renderRating={renderRating} renderActionIcon={renderActionIcon} />} />;
}

function SteamDlcCard({ dlc, width, palette, onOpen }) {
  return <MediaCard variant="grid" model={dlcCardModel(dlc)} width={width}
    palette={{ ...palette, card: palette.surface }} onOpen={onOpen} onAction={onOpen} />;
}

function SteamDlcSection({ dlcs, cardWidth, labels, palette, railPalette, RailComponent, onOpenExternal, web = false }) {
  if (!dlcs?.length) return null;
  // DLC art is landscape, so it takes the wider 16:9 shelf step (S-SHELF).
  const width = cardWidth * 2;
  return <RailComponent title={labels.dlcs} items={dlcs.map((dlc, index) => ({ ...dlc, id: `${dlc.url}-${index}` }))}
    itemWidth={width} itemGap={16} windowCards={!web} palette={railPalette}
    renderItem={dlc => <SteamDlcCard dlc={dlc} width={width} palette={palette}
      onOpen={onOpenExternal ? () => onOpenExternal(dlc.url) : undefined} />} />;
}

// The same header dropdown Related Titles uses. iOS passes its Liquid Glass `Menu`.
export function RecommendationSourceMenu({ sources = RECOMMENDATION_SOURCES, selected, onSelect,
  label, closeLabel = uiText('Close'), palette, Menu = ToolbarMenu }) {
  const current = sources.find(source => source.value === selected) || sources[0];
  return <Menu id="recommendation-source" label={current.label}
    accessibilityLabel={`${label}: ${current.label}`} compact align="end"
    items={sources.map(source => ({
      value: source.value, label: source.label, checked: source.value === current.value,
      onPress: () => onSelect(source.value),
    }))}
    closeLabel={closeLabel} palette={palette} />;
}

export function DetailRelated({
  model,
  labels,
  palette,
  status = 'ready',
  mode,
  onModeChange,
  // iOS passes the Liquid Glass menu; web and Android keep the shared anchored dropdown.
  Menu = ToolbarMenu,
  // The surface palette Statistics hands the same menu; each surface supplies its own theme.
  menuPalette: suppliedMenuPalette,
  onOpen,
  onOpenLink,
  onOpenExternal,
  onAction,
  onRate,
  renderRating = defaultRenderRating,
  renderActionIcon,
  // The shelf row and its look come from the same Rail the other detail shelves use; native
  // injects its windowed rail, web its drag-scroll one. `cardWidth` is the shelf step.
  RailComponent = Rail,
  railPalette,
  cardWidth = 144,
  web = false,
}) {
  const copy = resolveLabels(labels);
  const colors = resolvePalette(palette);
  const sections = (model?.sections || []).filter(section => section?.items?.length);
  const steamDlcs = model?.steamDlcs || [];
  const mediaType = model?.mediaType || '';
  const modeOptions = relatedModeOptions({
    sections, steamDlcs, supportedCategories: model?.supportedCategories || [], mediaType,
  });
  const [internalMode, setInternalMode] = useState('all');
  const activeMode = normalizeRelatedMode(mode ?? internalMode, modeOptions);
  const pickMode = value => {
    setInternalMode(value);
    onModeChange?.(value);
  };
  const visibleSections = selectRelatedSections(sections, activeMode, mediaType);
  const visibleSteamDlcs = selectSteamDlcs(steamDlcs, activeMode);
  // Standalone callers without a theme get the card palette mapped onto the surface one.
  const menuPalette = suppliedMenuPalette || {
    ...colors,
    surface: colors.card,
    surfaceStrong: colors.placeholder,
    surfaceMuted: colors.placeholder,
    background: colors.card,
    accent: colors.progressFill || colors.link,
    accentStrong: colors.progressFill || colors.link,
    accentContrast: '#ffffff',
    danger: colors.danger || '#ef4444',
    overlay: 'rgba(0, 0, 0, 0.5)',
    radius: 12,
    radiusSmall: 8,
  };
  // The rail reads the same keys Home's shelves give it; standalone callers get them from the card palette.
  const shelfPalette = railPalette || { text: colors.text, textSecondary: colors.textSecondary, textMuted: colors.textMuted,
    surface: colors.card, border: colors.border, accent: colors.link, focus: colors.link };
  const modeHeader = modeOptions.length > 1 ? <View style={styles.headerRow}>
    <Text accessibilityRole="header" aria-level={2} style={[styles.sectionTitle, { color: colors.text }]}>
      {copy.relatedTitle}
    </Text>
    <Menu id="related-titles" label={relatedModeLabel(activeMode, copy)}
      accessibilityLabel={`${copy.relatedTitle}: ${relatedModeLabel(activeMode, copy)}`}
      compact align="end"
      items={modeOptions.map(value => ({
        value, label: relatedModeLabel(value, copy), checked: value === activeMode,
        onPress: () => pickMode(value),
      }))}
      closeLabel={copy.close} palette={menuPalette} />
  </View> : null;

  if (status === 'loading') {
    return <View style={styles.state}>
      <Text style={[styles.stateText, { color: colors.textMuted }]}>{copy.loading}</Text>
      <View style={[styles.stateBar, { backgroundColor: colors.placeholder }]} />
    </View>;
  }

  if (!sections.length && !steamDlcs.length) {
    return <View style={styles.state}>
      <Text style={[styles.stateText, { color: colors.textMuted }]}>{copy.empty}</Text>
    </View>;
  }

  return <View style={[styles.root, web && styles.rootWeb]}>
    {modeHeader}
    {activeMode !== 'all' && !visibleSections.length && !visibleSteamDlcs.length
      ? <Text style={[styles.stateText, { color: colors.textMuted }]}>{copy.relatedNone}</Text> : null}
    {visibleSections.map(section => <RelatedSection key={section.id || section.label}
      section={section}
      cardWidth={cardWidth}
      labels={copy}
      palette={colors}
      onOpen={onOpen}
      onOpenLink={onOpenLink}
      onAction={onAction}
      onRate={onRate}
      renderRating={renderRating}
      renderActionIcon={renderActionIcon}
      RailComponent={RailComponent}
      railPalette={shelfPalette}
      web={web} />)}
    <SteamDlcSection dlcs={visibleSteamDlcs} cardWidth={cardWidth} labels={copy} palette={colors}
      railPalette={shelfPalette} RailComponent={RailComponent} onOpenExternal={onOpenExternal} web={web} />
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 24, width: '100%' },
  rootWeb: { gap: 32, marginBottom: 32 },
  headerRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, width: '100%' },
  sectionTitle: { fontSize: 20, fontWeight: '700', lineHeight: 28 },
  activeCard: { borderWidth: 2, borderRadius: 10 },
  cardWrap: { minWidth: 0 },
  steamArtwork: {
    aspectRatio: 460 / 215,
    borderRadius: 8,
    borderWidth: 1,
    overflow: 'hidden',
    alignItems: 'center',
    justifyContent: 'center',
  },
  steamPlaceholder: { paddingHorizontal: 10, textAlign: 'center', fontSize: 12, fontWeight: '600' },
  steamTitle: { fontSize: 13, fontWeight: '500', lineHeight: 18 },
  state: { gap: 8, width: '100%' },
  stateText: { fontSize: 13, lineHeight: 19 },
  stateBar: { height: 8, width: '60%', borderRadius: 4 },
  star: { fontSize: 16 },
});
