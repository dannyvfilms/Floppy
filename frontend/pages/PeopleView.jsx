import React, { useState } from 'react';
import { ActivityIndicator, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from '../ui/Button';
import { Rail } from '../ui/Rail';
import { DetailQuickRow } from '../ui/DetailPage';
import { DetailSynopsis } from '../ui/DetailComposition';
import { favoriteAction, favoriteColor } from '../ui/FavoriteButton';
import { GroupedRow, RowGroup } from '../ui/GroupedRows';
import { RefreshNotice } from '../ui/RefreshNotice';
import { TagPreview } from '../ui/TagManagement';
import { personTagPreview } from '../ui/personTagsCore';
import {
  CreditCard,
  MediaGallery,
  MediumExtras,
  PersonalMediaList,
  PersonCard,
  StudioHero,
  mergeLabels,
  mergePalette,
} from '../ui/People';
import { DetailView } from './DetailView';

// One People/studio composition for web and native. Section order is shared:
// hero, watched credits, filmography/bibliography, cast, crew, gallery and
// medium extras. The web page mounts the same view in `hero`, `cast` and
// `extras` parts over its server fallback; the native screen mounts `full`.
// Demo profile selection and the lightbox overlay stay in the native adapter.

export const peopleLabels = {
  loading: 'Loading profile…',
  retry: 'Try again',
  error: 'The profile could not be loaded.',
  watchedContent: 'Watched Content',
  readContent: 'Read Content',
  filmography: 'Filmography',
  followDirector: 'Follow films',
  openFollowedList: 'Film list',
  followFailed: "Couldn't follow. Try again.",
  bibliography: 'Bibliography',
  cast: 'Cast',
  crew: 'Crew',
  trailers: 'Trailers and photos',
  mediumExtras: 'Medium extras',
  noWatched: 'No watched titles yet.',
  noRead: 'No read titles yet.',
  noFilmography: 'No filmography available.',
  noBibliography: 'No bibliography available.',
  noCast: 'No cast available.',
  noCrew: 'No crew available.',
  noTitles: 'No titles available.',
  showMore: 'Show more',
};

// A person is a media detail page without tracking: the same header (portrait
// beside name and facts), quick actions and synopsis the media page uses, fed
// from the person. Favorite, Tags, Lists and History are the only actions.
function PersonIntro({ person, labels, palette, variant, showBiography, canViewHistory, headingLevel,
  personTags, onToggleFavorite, onOpenTags, onOpenTag, onAddToLists, followDirector, onFollowDirector,
  onViewHistory, onOpenSource }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const wide = useWindowDimensions().width >= 768;
  const favorited = Boolean(personTags?.favorited);
  const actions = [
    personTags && onToggleFavorite ? favoriteAction({ favorited, labels: copy, pending: Boolean(personTags?.busy), onToggle: onToggleFavorite }) : null,
    personTags && onOpenTags ? { key: 'tags', label: copy.tags, icon: 'tag', onPress: onOpenTags } : null,
    onAddToLists ? { key: 'lists', label: copy.addToLists, icon: 'listAdd', onPress: onAddToLists } : null,
    // Directors only: a list of their films that updates itself.
    followDirector && onFollowDirector
      ? { key: 'follow', label: followDirector.listId ? copy.openFollowedList : copy.followDirector,
        icon: 'bellRinging', onPress: onFollowDirector } : null,
    onViewHistory && canViewHistory
      ? { key: 'history', label: person.isAuthor ? copy.viewReads : copy.viewPlays, icon: 'history', onPress: onViewHistory }
      : null,
  ].filter(Boolean);
  const model = {
    title: person.name,
    artwork: { src: person.imageUrl, fallback: person.imageFallback, aspect: 'poster' },
    facts: [
      person.knownForDepartment ? { label: copy.knownFor, value: person.knownForDepartment } : null,
      person.birthDate ? { label: copy.born, value: person.birthDate } : null,
      person.deathDate ? { label: copy.died, value: person.deathDate } : null,
      person.placeOfBirth ? { label: copy.placeOfBirth, value: person.placeOfBirth } : null,
    ].filter(Boolean),
    synopsis: { text: text(person.biography), previewLines: 4 },
  };
  // The heart already shows Favorites, so the chips list only the viewer's other tags.
  const ordinaryTags = (personTags?.tags || []).filter(tag => !tag.reserved);
  const assigned = ordinaryTags.filter(tag => tag.hasTag);
  const showSource = person.sourceUrl && onOpenSource;
  // Wide screens put actions and biography beside the portrait, as the media page does.
  const quick = actions.length ? <DetailQuickRow items={actions}
    palette={{ ...colors, surfaceBorder: colors.border, accent: favoriteColor(colors) }} /> : null;
  const synopsis = showBiography ? <DetailSynopsis model={model} palette={colors} hideWhenEmpty
    labels={{ readMore: copy.showMore, showLess: copy.showLess, noSynopsis: copy.noBiography }} /> : null;
  // A person keeps the portrait beside the name, as on the web person page.
  return <DetailView model={model} palette={colors} stackedHeader={false}
    labels={{ readMore: copy.showMore, showLess: copy.showLess, noSynopsis: copy.noBiography }}
    headerSlot={wide ? <>{quick}{synopsis}</> : null}
    actionsSlot={wide ? <></> : quick || <></>}
    renderSynopsis={wide ? () => null : () => synopsis}
    sectionsSlot={<>
      {assigned.length && onOpenTag ? <TagPreview sections={personTagPreview(ordinaryTags, { title: copy.yourTags, empty: copy.addTags })}
        palette={colors} onOpen={onOpenTags} onOpenEntry={onOpenTag} /> : null}
      {showSource ? <RowGroup palette={colors} variant={variant}>
        <GroupedRow label={copy.source} value={person.sourceLabel || copy.source} chevron
          onPress={() => onOpenSource(person.sourceUrl)} palette={colors} />
      </RowGroup> : null}
    </>} />;
}

function text(value) {
  return value === null || value === undefined ? '' : String(value);
}

function countLabel(count, singular, plural) {
  return count === 1 ? `1 ${singular}` : `${count} ${plural}`;
}

// The web's credit grid: auto-fill columns of at least 150 wide, 16 apart (two
// on a phone), under a heading row with the title count at the right.
const CREDIT_MIN_WIDTH = 150;
const CREDIT_GAP = 16;

function CreditGrid({ items, title, summary, emptyLabel, renderItem, renderGrid, palette, sectionStyle, moreLabel, loadingMore = false, onLoadMore }) {
  const [width, setWidth] = useState(0);
  const columns = Math.max(1, Math.floor((width + CREDIT_GAP) / (CREDIT_MIN_WIDTH + CREDIT_GAP)));
  const cardWidth = width ? (width - CREDIT_GAP * (columns - 1)) / columns : 0;
  return <View style={[styles.creditSection, sectionStyle]}>
    <View style={styles.creditHeading}>
      <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.text || '#fafafa' }]}>{title}</Text>
      <Text style={[styles.creditCount, { color: palette.textMuted || '#a1a1aa' }]}>{summary}</Text>
    </View>
    {items.length ? <View style={styles.creditGrid} onLayout={event => setWidth(event.nativeEvent.layout.width)}>
      {cardWidth && renderGrid && items.every(entry => entry.card) ? renderGrid(items, cardWidth) : cardWidth ? items.map((entry, index) => <View key={`${entry?.id ?? ''}-${index}`} style={{ width: cardWidth }}>
        {renderItem(entry)}
      </View>) : null}
    </View> : <View style={[styles.creditEmpty, { backgroundColor: palette.surface || '#27272a' }]}>
      <Text style={[styles.creditEmptyText, { color: palette.textMuted || '#a1a1aa' }]}>{emptyLabel}</Text>
    </View>}
    {items.length && onLoadMore ? <View style={styles.creditMore}>
      <Button label={moreLabel} tone="surface" busy={loadingMore}
        disabled={loadingMore} onPress={onLoadMore} />
    </View> : null}
  </View>;
}

export function PeopleView({
  part = 'full',
  variant = 'native',
  playedLabel,
  kind = 'person',
  person = {},
  studio = {},
  counts = [],
  labels = {},
  palette = {},
  watched = [],
  filmography = [],
  cast = [],
  crew = [],
  gallery = [],
  galleryTitle = '',
  watchedTitle,
  creditsTitle,
  creditsSummary,
  // Credits arrive a page at a time: the full counts for the headings, and
  // onLoadMore* (absent at the end of a list) to ask for the next page.
  watchedTotal,
  filmographyTotal,
  onLoadMoreWatched,
  onLoadMoreFilmography,
  loadingMore = '',
  gameLengths,
  youtubeWatch,
  reading,
  isAuthor = false,
  showBiography = true,
  canViewHistory = true,
  headingLevel = 1,
  sourcePlacement = 'facts',
  hideArtwork = false,
  notice = '',
  actionPalette,
  actionSize,
  web = false,
  title,
  items = [],
  collapsed,
  onCollapsedChange,
  collapsible = false,
  viewAll,
  castWidth = 132,
  loading = false,
  error = '',
  onRetry,
  onOpenSource,
  onOpenWebsite,
  onViewHistory,
  onAddToLists,
  followDirector,
  onFollowDirector,
  personTags,
  onToggleFavorite,
  onOpenTags,
  onOpenTag,
  onOpenCredit,
  renderCreditGrid,
  renderPersonCard,
  onOpenPerson,
  onPlayGallery,
  onOpenLightbox,
  onOpenExtra,
  onOpenVideo,
  onRejectVideo,
  personalMedia = [],
  onOpenPersonalMedia,
  toolbar,
  children,
}) {
  const copy = { ...peopleLabels, ...(labels || {}) };
  const colors = palette || {};
  const showHero = part === 'full' || part === 'hero';
  const showCredits = part === 'full';
  const showCast = part === 'full' || part === 'cast';
  const showExtras = part === 'full' || part === 'extras';

  const hero = kind === 'studio'
    ? <StudioHero
      studio={studio}
      counts={counts}
      labels={labels}
      palette={colors}
      headingLevel={headingLevel}
      sourcePlacement={sourcePlacement}
      showBiography={showBiography}
      hideArtwork={hideArtwork}
      onOpenWebsite={onOpenWebsite} />
    : <PersonIntro
      person={person}
      labels={labels}
      palette={colors}
      variant={variant}
      headingLevel={headingLevel}
      showBiography={showBiography}
      canViewHistory={canViewHistory}
      personTags={personTags}
      onToggleFavorite={onToggleFavorite}
      onOpenTags={onOpenTags}
      onOpenTag={onOpenTag}
      onAddToLists={onAddToLists}
      followDirector={followDirector}
      onFollowDirector={onFollowDirector}
      onViewHistory={onViewHistory}
      onOpenSource={onOpenSource} />;

  const watchedHeading = watchedTitle || (isAuthor ? copy.readContent : copy.watchedContent);
  const creditsHeading = creditsTitle || (isAuthor ? copy.bibliography : copy.filmography);
  const railPalette = {
    ...colors,
    surfaceHover: colors.surfaceStrong || colors.surfaceHover,
    arrow: colors.textSecondary,
    arrowDisabled: colors.surfaceMuted,
    loading: colors.accent,
  };

  return <View style={styles.root}>
    {error ? <View style={[styles.notice, { borderColor: colors.danger || '#ef4444' }]}>
      <Text accessibilityLiveRegion="polite" style={[styles.noticeText, { color: colors.danger || '#ef4444' }]}>{error || copy.error}</Text>
      {onRetry ? <Button label={copy.retry} tone="surface" onPress={onRetry} /> : null}
    </View> : null}
    {loading ? <View accessibilityLiveRegion="polite" style={styles.loading}>
      <ActivityIndicator color={colors.accent || '#6366f1'} />
      <Text style={[styles.loadingText, { color: colors.textMuted || '#a1a1aa' }]}>{copy.loading}</Text>
    </View> : null}
    {!loading && showHero ? (part === 'hero' && kind !== 'studio' ? <View style={styles.heroGap}>{hero}</View> : hero) : null}
    {!loading && notice && (part === 'full' || part === 'hero')
      ? <RefreshNotice state="stale" message={notice} palette={colors}
        color={colors.textSecondary} background={colors.surfaceStrong} border={colors.border} /> : null}
    {!loading && (showCredits || part === 'hero') && toolbar ? toolbar : null}
    {!loading && showCredits && (watched.length || kind !== 'studio') ? <CreditGrid items={watched}
      renderGrid={renderCreditGrid}
      renderItem={entry => <CreditCard entry={entry} labels={labels} palette={colors} onOpen={onOpenCredit} />}
      title={watchedHeading}
      summary={countLabel(watchedTotal ?? watched.length, 'title', 'titles')}
      moreLabel={copy.showMore}
      loadingMore={loadingMore === 'watched'}
      onLoadMore={onLoadMoreWatched}
      emptyLabel={isAuthor ? copy.noRead : copy.noWatched}
      palette={colors} /> : null}
    {!loading && showCredits ? <CreditGrid items={filmography}
      sectionStyle={kind === 'studio' ? styles.studioCredits : undefined}
      renderGrid={renderCreditGrid}
      renderItem={entry => <CreditCard entry={entry} labels={labels} palette={colors} onOpen={onOpenCredit} />}
      title={creditsHeading}
      summary={creditsSummary || countLabel(filmographyTotal ?? filmography.length, 'title', 'titles')}
      moreLabel={copy.showMore}
      loadingMore={loadingMore === 'filmography'}
      onLoadMore={onLoadMoreFilmography}
      emptyLabel={kind === 'studio' ? copy.noTitles : isAuthor ? copy.noBibliography : copy.noFilmography}
      palette={colors} /> : null}
    {!loading && showCredits && cast.length ? <Rail items={cast}
      renderItem={member => <PersonCard person={member} labels={labels} palette={colors} onOpen={onOpenPerson} />}
      title={`${copy.cast}${title ? ` · ${title}` : ''}`}
      summary={countLabel(cast.length, 'person', 'people')}
      itemWidth={castWidth}
      emptyLabel={copy.noCast}
      palette={railPalette} /> : null}
    {!loading && showCredits && crew.length ? <Rail items={crew}
      renderItem={member => <PersonCard person={member} labels={labels} palette={colors} onOpen={onOpenPerson} />}
      title={`${copy.crew}${title ? ` · ${title}` : ''}`}
      summary={countLabel(crew.length, 'person', 'people')}
      itemWidth={castWidth}
      emptyLabel={copy.noCrew}
      palette={railPalette} /> : null}
    {!loading && showCast && !showCredits ? <Rail items={items}
      renderItem={entry => renderPersonCard ? renderPersonCard(entry) : <PersonCard person={entry} web={web} labels={labels} palette={colors}
        onOpen={onOpenPerson} />}
      title={title || copy.cast}
      itemWidth={castWidth}
      viewAll={viewAll}
      collapsible={collapsible}
      collapsed={collapsed}
      onCollapsedChange={onCollapsedChange}
      palette={railPalette} /> : null}
    {!loading && showExtras && personalMedia.length ? <PersonalMediaList items={personalMedia} palette={colors}
      variant={variant} onOpen={onOpenPersonalMedia} /> : null}
    {!loading && showExtras && gallery.length ? <View style={styles.section}>
      <Text accessibilityRole="header" style={[styles.sectionTitle, { color: colors.text || '#fafafa' }]}>{copy.trailers}</Text>
      {galleryTitle ? <Text style={[styles.sectionCopy, { color: colors.textMuted || '#a1a1aa' }]}>{galleryTitle}</Text> : null}
      <MediaGallery items={gallery} labels={labels} palette={colors}
        onPlay={onPlayGallery} onOpenLightbox={onOpenLightbox} />
    </View> : null}
    {!loading && showExtras && (gameLengths || youtubeWatch || reading || playedLabel) ? <View style={styles.section}>
      {/* Each extras card carries its own grouped heading. */}
      <MediumExtras gameLengths={gameLengths} youtubeWatch={youtubeWatch} reading={reading} variant={variant} playedLabel={playedLabel}
        labels={labels} palette={colors}
        onOpenSource={onOpenSource} onOpenItem={onOpenVideo || onOpenExtra} onRejectVideo={onRejectVideo} />
    </View> : null}
    {children || null}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 24, minWidth: 0 },
  // A hero mounted alone has no sibling gap below it, so it keeps its own.
  heroGap: { marginBottom: 24 },
  studioCredits: { marginTop: -24 },
  section: { gap: 10 },
  creditSection: { gap: 16 },
  creditHeading: { flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between', gap: 12 },
  creditCount: { fontSize: 12, lineHeight: 16 },
  creditGrid: { flexDirection: 'row', flexWrap: 'wrap', columnGap: CREDIT_GAP, rowGap: CREDIT_GAP },
  creditMore: { flexDirection: 'row', justifyContent: 'center' },
  creditEmpty: { padding: 24, borderRadius: 8, alignItems: 'center' },
  creditEmptyText: { fontSize: 14, lineHeight: 20, textAlign: 'center' },
  sectionTitle: { fontSize: 20, lineHeight: 26, fontWeight: '700' },
  sectionCopy: { fontSize: 13, lineHeight: 19 },
  notice: { gap: 8, borderWidth: 1, borderRadius: 8, padding: 12, alignItems: 'flex-start' },
  noticeText: { fontSize: 13, lineHeight: 18 },
  loading: { alignItems: 'center', justifyContent: 'center', gap: 10, paddingVertical: 48 },
  loadingText: { fontSize: 13 },
});
