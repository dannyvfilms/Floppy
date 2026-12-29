import React from 'react';
import { ActivityIndicator, Image, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { MarkdownPreview } from './MarkdownPreview';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { MediaCard } from './MediaCard';
import { relatedCardModel } from './cardModels';
import { ProviderLogo } from './ProviderLogo';
import { Modal } from './Modal';
import { actionIcons } from './actionIcons';
import { RowGroup, GroupedRow, GroupHeading } from './GroupedRows';
import { DetailTrackSplit } from './DetailTrackSplit';
import { DetailActivitySubtitle } from './DetailActivitySubtitle';

// Shared presentation for the detail page's own controls: the track action bar,
// provider score chips and series graph, the collection and notes blocks, the
// related grid, comic issue cards and anime episode cards. Props only: the screen
// adapter owns every request, dialog and permission, and passes colors in `palette`.

function QuickButton({ item, palette, inline }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={item.label} onPress={item.onPress}
    disabled={item.disabled}
    style={({ pressed }) => [styles.quick, inline ? styles.quickInline : null, {
      backgroundColor: pressed ? palette.surfaceMuted : palette.surface,
      borderColor: item.active ? palette.accent : (palette.surfaceBorder || palette.border),
      opacity: item.disabled ? 0.5 : 1,
    }]}>
    <Icon spec={actionIcons[item.icon]} size={16} color={item.active ? palette.accent : palette.text} />
  </Pressable>;
}

/** The detail page's quick-action buttons on their own, for pages that have no track control (a person). */
export function DetailQuickRow({ items = [], palette, inline = true }) {
  if (!items.length) return null;
  return <View style={styles.quickRow}>
    {items.map(item => <QuickButton key={item.key} item={item} palette={palette} inline={inline} />)}
  </View>;
}

// quickPalette recolours only the quick buttons (an active heart is rose, the track button stays accent).
export function DetailActionBar({ primary, edit, quick = [], palette, quickPalette, inlineAt = 768 }) {
  const { width } = useWindowDimensions();
  const inline = width >= inlineAt;
  return <View style={[styles.actionBar, inline ? styles.actionBarInline : null]}>
    <DetailTrackSplit primary={primary} edit={edit} palette={palette} inline={inline} />
    {quick.length ? <View style={styles.quickRow}>
      {quick.map(item => <QuickButton key={item.key} item={item} palette={quickPalette || palette} inline={inline} />)}
    </View> : null}
  </View>;
}

export function ScoreChip({ chip, palette, onPress, compact, style: extraStyle, countStyle }) {
  const accent = (palette.scoreAccents || {})[chip.key] || (palette.scoreAccents || {}).provider;
  const count = chip.count ? String(chip.count) : '';
  if (compact) {
    const pillStyle = [styles.scorePill, { backgroundColor: accent ? accent.fill : palette.surface, borderColor: accent ? accent.border : palette.border }];
    const pillBody = <>
      <View style={[styles.scorePillLogo, accent ? { borderColor: accent.border, backgroundColor: accent.fill } : null]}>
        {chip.logo ? <ProviderLogo source={chip.logo} style={styles.scoreLogoImage} />
          : <Text style={[styles.scoreBrand, { color: palette.text }]}>{String(chip.label).slice(0, 4).toUpperCase()}</Text>}
      </View>
      <Text style={[styles.scorePillText, { color: palette.text }]}>{chip.value}</Text>
      {count ? <Text style={[styles.scorePillText, { color: palette.textMuted }, countStyle]}>{`| ${count}`}</Text> : null}
    </>;
    if (!onPress) return <View accessible accessibilityLabel={`${chip.label} ${chip.value}`} style={[pillStyle, extraStyle]}>{pillBody}</View>;
    return <Pressable accessibilityRole="button" accessibilityLabel={`${chip.label} ${chip.value}`} onPress={onPress} style={pillStyle}>{pillBody}</Pressable>;
  }
  const body = <>
    <View style={[styles.scoreLogo, accent ? { borderColor: accent.border, backgroundColor: accent.fill } : null]}>
      {chip.logo ? <ProviderLogo source={chip.logo} style={styles.scoreLogoImage} />
        : <Text style={[styles.scoreBrand, { color: palette.text }]}>{String(chip.label).slice(0, 4).toUpperCase()}</Text>}
    </View>
    <View style={styles.scoreText}>
      {chip.visibleLabel ? <Text numberOfLines={1} style={[styles.scoreLabel, { color: palette.text }]}>{chip.visibleLabel}</Text> : null}
      <Text style={[styles.scoreValue, { color: palette.text }]}>{chip.value}</Text>
      {count ? <Text numberOfLines={1} style={[styles.scoreLabel, { color: palette.textSecondary }]}>{count}</Text> : null}
    </View>
  </>;
  const style = [styles.scoreChip, {
    backgroundColor: accent ? accent.fill : palette.surface,
    borderColor: accent ? accent.border : palette.border,
  }, extraStyle];
  if (!onPress) return <View accessible accessibilityLabel={`${chip.label} ${chip.value}`} style={style}>{body}</View>;
  return <Pressable accessibilityRole="button" accessibilityLabel={`${chip.label} ${chip.value}`} onPress={onPress} style={style}>{body}</Pressable>;
}

export function DetailScoreRow({ children, chips = [], progressSlot, palette, graphs, graphTitle = 'Series Graph', onOpenLink, ratingWide = false, compact = false }) {
  const [graphKey, setGraphKey] = React.useState('');
  if (!children && !chips.length && !progressSlot) return null;
  // The web row scrolls sideways: progress card, then each source's card, then the viewer's rating.
  return <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.scoreScroll}>
    {progressSlot ? <View style={{ width: 2 * SCORE_CARD_WIDTH + 8 }}>{progressSlot}</View> : null}
    {chips.map(chip => <ScoreChip key={chip.key} chip={chip} palette={palette} compact={compact}
      onPress={chip.graph && graphs?.[chip.graph] ? () => setGraphKey(chip.graph)
        : (chip.url && onOpenLink ? () => onOpenLink(chip.url) : null)} />)}
    {children ? <View style={compact ? null : { width: ratingWide ? 2 * SCORE_CARD_WIDTH + 8 : SCORE_CARD_WIDTH }}>{children}</View> : null}
    <DetailSeriesGraph graph={graphs?.[graphKey]} title={graphTitle} palette={palette} onClose={() => setGraphKey('')} />
  </ScrollView>;
}

/** The web "View series graph" popover: one coloured cell per episode (or season) rating. */
export function DetailSeriesGraph({ graph, title, palette, onClose }) {
  if (!graph) return null;
  const columns = graph.seasons || [];
  return <Modal transparent animationType="fade" visible onRequestClose={onClose}>
    <View style={[styles.graphScrim, { backgroundColor: palette.overlay }]}>
      <View style={[styles.graphCard, { backgroundColor: palette.surface, borderColor: palette.border }]}>
        <View style={styles.blockHeader}>
          <Text accessibilityRole="header" style={[styles.blockTitle, { color: palette.text }]}>{graph.title || title}</Text>
          <Pressable accessibilityRole="button" accessibilityLabel="Close" onPress={onClose} style={styles.roundButton}>
            <Icon spec={actionIcons.close || actionIcons.x} size={18} color={palette.textMuted} />
          </Pressable>
        </View>
        <ScrollView horizontal><ScrollView style={styles.graphScroll}>
          <View style={styles.graphRow}>
            <Text style={[styles.graphCorner, { color: palette.textMuted }]}>{graph.row_label || ''}</Text>
            {columns.map(column => <Text key={column.label} style={[styles.graphHead, { color: palette.textMuted }]}>{column.label}</Text>)}
          </View>
          {(graph.episode_rows || []).map(row => <View key={row.ep} style={styles.graphRow}>
            <Text style={[styles.graphCorner, { color: palette.textMuted }]}>{row.ep}</Text>
            {row.cells.map((cell, index) => <View key={index} accessible
              accessibilityLabel={cell.score == null ? 'No rating' : `${cell.score}`}
              style={[styles.graphCell, { backgroundColor: cell.score == null ? palette.surfaceMuted : cell.color }]}>
              <Text style={[styles.graphCellText, { color: palette.accentContrast }]}>{cell.score == null ? '' : String(cell.score)}</Text>
            </View>)}
          </View>)}
        </ScrollView></ScrollView>
        <View style={styles.graphLegend}>
          {(graph.legend || []).map(entry => <View key={entry.label} style={styles.graphLegendItem}>
            <View style={[styles.graphSwatch, { backgroundColor: entry.color }]} />
            <Text style={[styles.scoreLabel, { color: palette.textMuted }]}>{entry.label}</Text>
          </View>)}
        </View>
      </View>
    </View>
  </Modal>;
}

const PHONE_HERO_MAX = 768;
// PWA phone score cards use a fixed 375px baseline, with progress spanning two cards.
const SCORE_CARD_HEIGHT = 375 / 4;
const SCORE_CARD_WIDTH = SCORE_CARD_HEIGHT * 16 / 9;

// `grouped` titles the block like the grouped cards (small muted heading) instead of the large one.
export function DetailBlock({ title, action, palette, grouped = false, children }) {
  return <View style={styles.block}>
    <View style={styles.blockHeader}>
      {grouped ? <View accessibilityRole="header"><GroupHeading title={title} palette={palette} /></View>
        : <Text accessibilityRole="header" style={[styles.blockTitle, { color: palette.text }]}>{title}</Text>}
      {action ? <Pressable accessibilityRole="button" accessibilityLabel={action.label} onPress={action.onPress}
        style={({ pressed }) => [styles.roundButton, {
          backgroundColor: pressed ? palette.accent : palette.accentStrong,
        }]}>
        <Icon spec={actionIcons[action.icon || 'plus']} size={20} color={palette.accentContrast} />
      </Pressable> : null}
    </View>
    {children}
  </View>;
}

export function DetailEmpty({ text, palette }) {
  return <Text style={[styles.empty, { color: palette.textMuted }]}>{text}</Text>;
}

export function DetailLoading({ text, palette }) {
  return <View accessibilityLiveRegion="polite" style={styles.loading}>
    <ActivityIndicator color={palette.accent} />
    <Text style={[styles.empty, { color: palette.textMuted }]}>{text}</Text>
  </View>;
}

export function DetailNotesBlock({ title, notes, editLabel, onEdit, palette }) {
  if (!notes.length) return null;
  return <View style={styles.block}>
    <Text accessibilityRole="header" style={[styles.blockTitle, { color: palette.text }]}>{title}</Text>
    {notes.map(note => <View key={note.id} style={styles.noteGroup}>
      <Text style={[styles.noteDate, { color: palette.textMuted }]}>{note.date}
        {note.reviewVisibility && note.reviewVisibility !== 'private'
          ? ` · ${note.reviewVisibility === 'public' ? 'Public' : 'Unlisted'}`
          : ''}
      </Text>
      <View style={[styles.note, { backgroundColor: palette.surface, borderColor: palette.border }]}>
        <View style={{ flex: 1 }}><MarkdownPreview markdown={note.text} palette={palette} /></View>
        {onEdit ? <Pressable accessibilityRole="button" accessibilityLabel={editLabel}
          onPress={() => onEdit(note)} style={styles.noteEdit}>
          <Icon spec={actionIcons.edit} size={16} color={palette.textSecondary} />
        </Pressable> : null}
      </View>
    </View>)}
  </View>;
}

// `actionRow` (set by the iOS screen) adds the add action as the list's last row, in the accent colour
// (the system action-row look), instead of the round + button web and Android keep in the heading.
// With no collection data that row is all that shows.
export function DetailCollectionBlock({ counts = [], entries, empty, palette, actionRow }) {
  const rows = [
    ...counts.map(count => <GroupedRow key={`count-${count.label}`} icon={actionIcons.cube} label={count.label} value={count.value} palette={palette} />),
    ...entries.map(entry => <GroupedRow key={entry.id} icon={actionIcons.disc} label={entry.title} value={entry.date || undefined} palette={palette} />),
  ];
  if (actionRow) rows.push(<GroupedRow key="action" icon={actionIcons[actionRow.icon || 'plus']} tone="accent"
    label={actionRow.label} palette={palette} onPress={actionRow.onPress} />);
  else if (!rows.length) rows.push(<GroupedRow key="empty" icon={actionIcons.info} label={empty} palette={palette} />);
  return <RowGroup palette={palette}>{rows}</RowGroup>;
}

const EPISODE_ACTION_ICONS = { watch: 'eyeClosed', unwatch: 'eye', collection: 'cube', lists: 'listAdd', history: 'history' };

function EpisodeCard({ episode, palette, labels, renderRating, onOpen, onAction, onRate, nativeAnime = false, list = false }) {
  const [rating, setRating] = React.useState(false);
  const [expanded, setExpanded] = React.useState(false);
  const actions = episode.actions || [];
  const byKey = key => actions.find(action => action.key === key);
  const toggle = byKey('watch') || byKey('unwatch');
  const watchedLabel = episode.watched ? (episode.playsLabel || 'Watched') : 'Unwatched';
  const collection = byKey('collection');
  const pill = [styles.episodePill, { backgroundColor: palette.surfaceStrong }];
  const circle = (key, color) => {
    const action = byKey(key);
    if (!action) return null;
    return <Pressable key={key} accessibilityRole="button" accessibilityLabel={action.label} disabled={action.disabled}
      onPress={() => onAction?.(action.key, episode)}
      style={[styles.episodeAction, { backgroundColor: color, opacity: action.disabled ? 0.5 : 1 }]}>
      <Icon spec={actionIcons[EPISODE_ACTION_ICONS[key]]} size={16} color={palette.accentContrast} />
    </Pressable>;
  };
  if (nativeAnime && list) return <View style={[styles.animeEpisodeRow, { backgroundColor: palette.surface }]}>
    <Text style={[styles.activity, { color: palette.textMuted, width: 36 }]}>{episode.code}</Text>
    <Pressable accessibilityRole="link" onPress={() => onOpen?.(episode)} style={{ flex: 1 }}>
      <Text numberOfLines={1} style={[styles.linkText, { color: palette.text }]}>{episode.title}</Text>
      <Text numberOfLines={1} style={[styles.activity, { color: palette.textMuted }]}>{episode.subtitle}</Text>
    </Pressable>
    <Pressable accessibilityRole="button" accessibilityLabel="Track Episode" onPress={() => onAction?.('track', episode)} style={pill}>
      <DetailActivitySubtitle text={watchedLabel} style={styles.linkText} color={palette.text} />
    </Pressable>
  </View>;
  return <View style={[styles.episodeCard, { backgroundColor: palette.surface }]}>
    {nativeAnime ? <View style={[styles.episodeBanner, { backgroundColor: palette.surfaceStrong }]}>
      <Pressable accessibilityRole="link" accessibilityLabel={episode.title} onPress={() => onOpen?.(episode)}
        style={StyleSheet.absoluteFill}>
        {episode.image?.src ? <Image source={{ uri: episode.image.src }} resizeMode="cover" style={StyleSheet.absoluteFill}
          accessible={false} /> : null}
        {[40, 52, 64, 76, 88].map(top => <View key={top} pointerEvents="none"
          style={[styles.episodeShade, { backgroundColor: palette.background, top: `${top}%` }]} />)}
      </Pressable>
      <View style={styles.episodeBannerText}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          <Pressable accessibilityRole="link" onPress={() => onOpen?.(episode)} style={{ flexShrink: 1 }}>
            <Text numberOfLines={1} style={[styles.episodeTitle, { color: palette.text }]}>{episode.title}</Text>
          </Pressable>
          {episode.canRate ? <Pressable accessibilityRole="button" accessibilityLabel={labels.rate}
            accessibilityState={{ expanded: rating }} onPress={() => setRating(value => !value)}
            style={{ padding: 4 }}>
            <Icon spec={actionIcons.star} size={14} color={palette.warning} />
          </Pressable> : null}
        </View>
        {episode.subtitle ? <Text style={[styles.activity, styles.episodeSubtitle, { color: palette.textSecondary }]}>{episode.subtitle}</Text> : null}
      </View>
    </View> : <Pressable accessibilityRole="link" accessibilityLabel={episode.title} onPress={() => onOpen?.(episode)}
      style={[styles.episodeBanner, { backgroundColor: palette.surfaceStrong }]}>
      {episode.image?.src ? <Image source={{ uri: episode.image.src }} resizeMode="cover" style={StyleSheet.absoluteFill}
        accessible={false} /> : null}
      {[40, 52, 64, 76, 88].map(top => <View key={top} pointerEvents="none"
        style={[styles.episodeShade, { backgroundColor: palette.background, top: `${top}%` }]} />)}
      <View style={styles.episodeBannerText}>
        <Text numberOfLines={2} style={[styles.episodeTitle, { color: palette.text }]}>{episode.title}</Text>
        {episode.subtitle ? <Text style={[styles.activity, styles.episodeSubtitle, { color: palette.textSecondary }]}>{episode.subtitle}</Text> : null}
      </View>
    </Pressable>}
    {toggle && !nativeAnime ? <Pressable accessibilityRole="button" accessibilityLabel={toggle.label} disabled={toggle.disabled}
      onPress={() => onAction?.(toggle.key, episode)}
      style={[styles.episodeEye, { backgroundColor: palette.background, opacity: toggle.disabled ? 0.5 : 0.85 }]}>
      <Icon spec={actionIcons[EPISODE_ACTION_ICONS[toggle.key]]} size={16} color={toggle.key === 'unwatch' ? palette.accent : palette.text} />
    </Pressable> : null}
    <View style={styles.episodeBody}>
      {rating && episode.canRate && renderRating ? <View style={[styles.note, { backgroundColor: palette.surfaceStrong, borderColor: palette.border }]}>
        {renderRating({
          value: episode.score,
          label: labels.rate,
          scaleMax: episode.scaleMax || 10,
          palette: palette.rating,
          onSelect: score => { setRating(false); onRate?.(episode, score); },
        })}
      </View> : null}
      {nativeAnime ? <View>
        <Text numberOfLines={nativeAnime && !expanded ? 3 : undefined} style={[styles.noteText, { color: palette.textSecondary }]}>{episode.overview}</Text>
        {nativeAnime && episode.overview?.length > 126 ? <Pressable accessibilityRole="button" onPress={() => setExpanded(value => !value)}>
          <Text style={{ color: palette.accent, fontSize: 13, fontWeight: '600' }}>{expanded ? 'Show less' : 'Read more'}</Text>
        </Pressable> : null}
      </View> : <Text style={[styles.noteText, { color: palette.textSecondary }]}>{episode.overview}</Text>}
      {episode.watched && episode.endedLabel ? <Text style={[styles.activity, { color: palette.textMuted }]}>
        {episode.endedLabel}
      </Text> : null}
      <View style={styles.episodeFooter}>
        {nativeAnime ? <Pressable accessibilityRole="button" accessibilityLabel="Track Episode" onPress={() => onAction?.('track', episode)} style={pill}>
          <DetailActivitySubtitle text={watchedLabel} style={styles.linkText} color={palette.text} />
        </Pressable> : <View style={pill}><DetailActivitySubtitle text={watchedLabel} style={styles.linkText} color={palette.text} /></View>}
        {/* The cube button, as on the web rows: accent once collected, quiet until then. */}
        {collection ? <IconButton icon={actionIcons.cube} label={collection.label} size={32} disabled={collection.disabled}
          palette={{ ...palette, surface: episode.collected ? palette.accent : palette.surfaceStrong,
            surfaceHover: episode.collected ? palette.accent : palette.surfaceStrong,
            text: episode.collected ? palette.accentContrast : palette.text }}
          onPress={() => onAction?.('collection', episode)} /> : null}
        {circle('lists', palette.success)}
        {circle('history', palette.warning)}
        {!nativeAnime && episode.canRate ? <Pressable accessibilityRole="button" accessibilityLabel={labels.rate}
          accessibilityState={{ expanded: rating }} onPress={() => setRating(value => !value)}
          style={[styles.episodeAction, { backgroundColor: palette.surfaceStrong }]}>
          <Icon spec={actionIcons.star} size={18} color={episode.score == null ? palette.textSecondary : palette.warning} />
        </Pressable> : null}
      </View>
    </View>
  </View>;
}

/** Server-declared child sort chips (issue #1958); tapping the active sort flips its direction. */
export function DetailChildSortBar({ options, sort, direction, onChange, palette }) {
  if (!options?.length || !onChange) return null;
  return <View style={styles.sortRow}>
    {options.map(option => {
      const active = sort === option.value;
      const nextDirection = active ? (direction === 'desc' ? 'asc' : 'desc') : (option.direction || 'asc');
      return <Pressable key={option.value} accessibilityRole="button"
        accessibilityLabel={option.label} accessibilityState={{ selected: active }}
        onPress={() => onChange(option.value, nextDirection)}
        style={[styles.sortChip, { backgroundColor: active ? palette.accentStrong : palette.surfaceStrong, borderColor: palette.border }]}>
        <Text style={[styles.linkText, { color: active ? palette.accentContrast : palette.text }]}>
          {option.label}{active ? (direction === 'desc' ? ' ↓' : ' ↑') : ''}
        </Text>
      </Pressable>;
    })}
  </View>;
}

/** The season page's episode cards, in the web's banner-over-details shape. */
export function DetailEpisodeCards({ title, count, order, orderLabel, onOrderChange, episodes, labels, renderRating, palette, onOpen, onAction, onRate, nativeAnime = false, loadMore, onMore, loadingMore, sortOptions, sort, direction, onSortChange }) {
  const [layout, setLayout] = React.useState('grid');
  const [collapsed, setCollapsed] = React.useState(false);
  return <View style={styles.block}>
    <View style={styles.blockHeader}>
      <Text accessibilityRole="header" style={[styles.blockTitle, { color: palette.text }]}>{title}</Text>
      {nativeAnime ? <View style={styles.railControls}>
        {[['grid', 'fourSquare', 'Card view'], ['list', 'list', 'List view']].map(([value, icon, label]) => <Pressable key={value}
          accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ selected: layout === value }}
          onPress={() => setLayout(value)} style={[styles.roundButton, { backgroundColor: layout === value ? palette.accentStrong : palette.surface }]}>
          <Icon spec={actionIcons[icon]} size={16} color={layout === value ? palette.accentContrast : palette.textMuted} />
        </Pressable>)}
        <Pressable accessibilityRole="button" accessibilityLabel="Toggle section" accessibilityState={{ expanded: !collapsed }}
          onPress={() => setCollapsed(value => !value)} style={styles.railControl}>
          <View style={collapsed ? null : styles.flipped}><Icon spec={actionIcons.chevronDown} size={16} color={palette.textMuted} /></View>
        </Pressable>
      </View> : onOrderChange && !onSortChange ? <Pressable accessibilityRole="button" accessibilityLabel={orderLabel}
        accessibilityState={{ selected: order === 'desc' }} onPress={onOrderChange}
        style={[styles.roundButton, { backgroundColor: palette.surfaceStrong }]}>
        <Icon spec={actionIcons.arrowsUpDown} size={18} color={palette.text} />
      </Pressable> : null}
    </View>
    {collapsed ? null : <>
      <DetailChildSortBar options={sortOptions} sort={sort} direction={direction} onChange={onSortChange} palette={palette} />
      {episodes.map(episode => <EpisodeCard key={episode.key} episode={episode} palette={palette} labels={labels}
        nativeAnime={nativeAnime} list={layout === 'list'}
        renderRating={renderRating} onOpen={onOpen} onAction={onAction} onRate={onRate} />)}
      {loadMore ? <Pressable accessibilityRole="button" disabled={loadingMore} onPress={onMore}
        style={[styles.linkButton, { alignSelf: 'center', backgroundColor: palette.surfaceStrong }]}>
        <Text style={[styles.linkText, { color: palette.text }]}>{loadingMore ? 'Loading…' : `Show ${loadMore.label}`}</Text>
      </Pressable> : null}
    </>}
  </View>;
}

/** The web related-media grid (franchise collection, DLC): three cards a row, current title outlined. */
export function DetailRelatedGrid({ title, items, palette, onOpen, current, moreLabel = 'Show more', lessLabel = 'Show less' }) {
  const [all, setAll] = React.useState(false);
  if (!items.length) return null;
  const shown = all ? items : items.slice(0, 6);
  return <View style={styles.block}>
    <Text accessibilityRole="header" style={[styles.blockTitle, { color: palette.text }]}>{title}</Text>
    <View style={styles.relatedGrid}>
      {shown.map(item => <View key={item.key} style={styles.relatedCell}>
        <MediaCard variant="grid" width="100%" palette={{ ...palette, card: palette.surface }}
          model={relatedCardModel(item, Boolean(current && String(item.identity?.mediaId) === String(current)))}
          onOpen={onOpen ? () => onOpen(item) : undefined} />
      </View>)}
    </View>
    {items.length > 6 ? <Pressable accessibilityRole="button" onPress={() => setAll(value => !value)} style={styles.showMore}>
      <Text style={[styles.linkText, { color: palette.link }]}>{all ? lessLabel : moreLabel}</Text>
    </Pressable> : null}
  </View>;
}


/** The comic "Issues" cards: cover, title, issue number and date, with Track and Lists. */
export function DetailIssueCards({ title = 'Issues', rows, total, loading, error, layout, onLayout, onOpen, onTrack, onLists, onMore, palette, labels = {}, sortOptions, sort, direction, onSortChange }) {
  const [collapsed, setCollapsed] = React.useState(false);
  const toggle = (value, icon, label) => <Pressable accessibilityRole="button" accessibilityLabel={label}
    accessibilityState={{ selected: layout === value }} onPress={() => onLayout(value)}
    style={[styles.roundButton, { backgroundColor: layout === value ? palette.accentStrong : palette.surfaceStrong }]}>
    <Icon spec={actionIcons[icon]} size={16} color={layout === value ? palette.accentContrast : palette.textMuted} />
  </Pressable>;
  return <View style={styles.block}>
    <View style={styles.blockHeader}>
      <Text accessibilityRole="header" style={[styles.blockTitle, { color: palette.text }]}>{title}</Text>
      <View style={styles.railControls}>
        {toggle('grid', 'fourSquare', 'Card view')}
        {toggle('list', 'list', 'List view')}
        <Pressable accessibilityRole="button" accessibilityLabel="Toggle section" accessibilityState={{ expanded: !collapsed }}
          onPress={() => setCollapsed(value => !value)} style={styles.railControl}>
          <View style={collapsed ? null : styles.flipped}><Icon spec={actionIcons.chevronDown} size={18} color={palette.text} /></View>
        </Pressable>
      </View>
    </View>
    {collapsed ? null : <>
      <DetailChildSortBar options={sortOptions} sort={sort} direction={direction} onChange={onSortChange} palette={palette} />
      {rows.map(issue => <View key={issue.key} style={[styles.issueCard, { backgroundColor: palette.surface, borderColor: palette.border }]}>
        <Pressable accessibilityRole="link" accessibilityLabel={issue.title} onPress={() => onOpen(issue)}
          style={layout === 'list' ? styles.issueRow : null}>
          <View style={[layout === 'list' ? styles.issueThumb : styles.issueCover, { backgroundColor: palette.placeholder }]}>
            {issue.image ? <Image source={{ uri: issue.image }} resizeMode="cover" style={StyleSheet.absoluteFill} accessible={false} /> : null}
            {issue.read ? <View style={[styles.issueRead, { backgroundColor: palette.success }]}>
              <Icon spec={actionIcons.check || actionIcons.eye} size={12} color={palette.accentContrast} />
            </View> : null}
          </View>
          <View style={styles.issueText}>
            <Text numberOfLines={1} style={[styles.episodeTitle, { color: palette.text }]}>{issue.title}</Text>
            <Text style={[styles.activity, { color: palette.textMuted }]}>{issue.subtitle}</Text>
          </View>
        </Pressable>
        <View style={styles.issueActions}>
          <Pressable accessibilityRole="button" onPress={() => (onTrack || onOpen)(issue)}
            style={[styles.issueButton, { backgroundColor: palette.accentStrong }]}>
            <Text style={[styles.linkText, { color: palette.accentContrast }]}>{labels.track || 'Track'}</Text>
          </Pressable>
          <Pressable accessibilityRole="button" onPress={() => onLists(issue)}
            style={[styles.issueButton, { borderColor: palette.border, borderWidth: 1 }]}>
            <Text style={[styles.linkText, { color: palette.text }]}>{labels.lists || 'Lists'}</Text>
          </Pressable>
        </View>
      </View>)}
      {loading ? <ActivityIndicator color={palette.accent} /> : null}
      {error ? <Text style={[styles.empty, { color: palette.danger }]}>{error}</Text> : null}
      {rows.length < total ? <Pressable accessibilityRole="button" onPress={onMore} style={styles.showMore}>
        <Text style={[styles.linkText, { color: palette.link }]}>{`Show ${Math.min(20, total - rows.length)} more`}</Text>
      </Pressable> : null}
    </>}
  </View>;
}

const styles = StyleSheet.create({
  poster: { borderRadius: 10, overflow: 'hidden', alignItems: 'center', justifyContent: 'center' },
  posterPlaceholder: { padding: 8, fontSize: 12, lineHeight: 16, textAlign: 'center' },
  hero: { flexDirection: 'row', gap: 16, alignItems: 'center', minWidth: 0 },
  heroBody: { flex: 1, minWidth: 0, gap: 6 },
  seasonSwitch: { flexDirection: 'row', alignItems: 'center', gap: 4, alignSelf: 'flex-start' },
  parent: { fontSize: 13, fontWeight: '600' },
  title: { fontSize: 24, lineHeight: 30, fontWeight: '700', flexShrink: 1 },
  activity: { fontSize: 13, lineHeight: 18 },
  actionBar: { gap: 12 },
  actionBarInline: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap' },
  quickRow: { flexDirection: 'row', gap: 8 },
  quick: { flex: 1, minHeight: 44, borderRadius: 12, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  quickInline: { flexGrow: 0, flexShrink: 0, flexBasis: 44, width: 44 },
  quickGlyph: { fontSize: 18, fontWeight: '600' },
  linkRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  linkButton: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 8 },
  sortRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  sortChip: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 6, minHeight: 36, justifyContent: 'center' },
  linkText: { fontSize: 13, fontWeight: '500' },
  scoreScroll: { gap: 8, alignItems: 'center', paddingRight: 16 },
  scoreRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, alignItems: 'center' },
  scoreChip: { width: SCORE_CARD_WIDTH, height: SCORE_CARD_HEIGHT, flexDirection: 'row', alignItems: 'center', gap: 10, borderWidth: 1, borderRadius: 12, padding: 12 },
  scoreLogo: { width: 36, height: 36, borderRadius: 18, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  scoreLogoImage: { width: 14, height: 14 },
  scorePill: { height: 32, flexDirection: 'row', alignItems: 'center', gap: 6, borderWidth: 1, borderRadius: 16, paddingRight: 12 },
  scorePillLogo: { width: 32, height: 32, marginLeft: -1, borderRadius: 16, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  scorePillText: { fontSize: 14, fontWeight: '600' },
  scoreText: { flex: 1, minWidth: 0, gap: 2 },
  scoreBrand: { fontSize: 9, fontWeight: '800', letterSpacing: 1 },
  scoreValue: { fontSize: 18, lineHeight: 24, fontWeight: '600' },
  graphScrim: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 16 },
  graphCard: { width: '100%', maxWidth: 560, maxHeight: '85%', borderWidth: 1, borderRadius: 16, padding: 16, gap: 12 },
  graphScroll: { maxHeight: 420 },
  graphRow: { flexDirection: 'row', alignItems: 'center', gap: 2, marginBottom: 2 },
  graphCorner: { width: 28, fontSize: 11, textAlign: 'center' },
  graphHead: { width: 40, fontSize: 11, fontWeight: '700', textAlign: 'center' },
  graphCell: { width: 40, height: 26, borderRadius: 4, alignItems: 'center', justifyContent: 'center' },
  graphCellText: { fontSize: 11, fontWeight: '700' },
  graphLegend: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  graphLegendItem: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  graphSwatch: { width: 10, height: 10, borderRadius: 2 },
  heroFrame: { overflow: 'hidden', justifyContent: 'flex-end', marginTop: -44 },
  heroImage: { position: 'absolute', top: 0, left: 0, right: 0 },
  heroFade: { position: 'absolute', left: 0, right: 0, bottom: 0 },
  heroContent: { alignItems: 'center', justifyContent: 'flex-end', gap: 4, paddingHorizontal: 16, paddingBottom: 12 },
  heroLogo: { width: '70%', height: 96, marginBottom: 6 },
  heroTitle: { fontSize: 36, lineHeight: 40, fontWeight: '800', textAlign: 'center' },
  heroSeason: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingVertical: 4 },
  heroSeasonText: { fontSize: 18, lineHeight: 24, fontWeight: '600' },
  heroMeta: { fontSize: 14, lineHeight: 20, textAlign: 'center' },
  backdropBlock: { gap: 10 },
  backdrop: { width: '100%', borderRadius: 12, overflow: 'hidden', justifyContent: 'flex-end', alignItems: 'center' },
  backdropLogo: { width: '60%', height: '45%', marginBottom: 12 },
  trailer: { flexDirection: 'row', alignItems: 'center', gap: 8, alignSelf: 'flex-start' },
  thumb: { width: 128, aspectRatio: 16 / 9, borderRadius: 8, overflow: 'hidden' },
  lightbox: { width: '100%', height: '80%' },

  scoreLabel: { fontSize: 12 },
  card: { borderRadius: 8, padding: 16, gap: 16 },
  cardTitle: { fontSize: 17, fontWeight: '700', textAlign: 'center' },
  lengthCard: { gap: 2, padding: 16 },
  lengthValue: { fontSize: 20, fontWeight: '700' },
  infoGrid: { flexDirection: 'row', flexWrap: 'wrap', rowGap: 12 },
  infoCell: { alignItems: 'center', gap: 2 },
  infoLabel: { fontSize: 14, fontWeight: '600', textAlign: 'center' },
  infoValue: { fontSize: 14, textAlign: 'center' },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, justifyContent: 'center' },
  chip: { borderWidth: 1, borderRadius: 14, paddingHorizontal: 12, paddingVertical: 5 },
  chipText: { fontSize: 13 },
  block: { gap: 10 },
  blockHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  blockTitle: { fontSize: 20, fontWeight: '700', flexShrink: 1 },
  roundButton: { width: 36, height: 36, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
  roundGlyph: { fontSize: 20, fontWeight: '600', lineHeight: 22 },
  empty: { fontSize: 14, lineHeight: 20 },
  loading: { alignItems: 'center', gap: 8, paddingVertical: 16 },
  skeleton: { gap: 16 },
  noteGroup: { gap: 6 },
  noteDate: { fontSize: 12 },
  note: { borderWidth: 1, borderRadius: 10, padding: 16, flexDirection: 'row', alignItems: 'flex-start', gap: 8 },
  noteEdit: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
  noteText: { flex: 1, minWidth: 0, fontSize: 14, lineHeight: 20 },
  repeatsToggle: { flexDirection: 'row', gap: 8, minHeight: 40, borderRadius: 8, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 12 },
  flipped: { transform: [{ rotate: '180deg' }] },
  historyRow: { borderWidth: 1, borderRadius: 10, padding: 12, flexDirection: 'row', alignItems: 'center', gap: 8 },
  historyBody: { flex: 1, minWidth: 0, gap: 2 },
  episodeCard: { borderRadius: 12, overflow: 'hidden' },
  episodeBanner: { width: '100%', aspectRatio: 16 / 9, justifyContent: 'flex-end' },
  episodeShade: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, opacity: 0.2 },
  episodeBannerText: { padding: 16, gap: 2 },
  episodeTitle: { fontSize: 22, lineHeight: 28, fontWeight: '700' },
  episodeSubtitle: { fontSize: 14 },
  episodeEye: { position: 'absolute', top: 12, right: 12, width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
  episodeBody: { padding: 16, gap: 12 },
  animeEpisodeRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 8 },
  episodePill: { height: 32, borderRadius: 16, paddingHorizontal: 12, alignItems: 'center', justifyContent: 'center' },
  episodeFooter: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', flexWrap: 'wrap', gap: 8 },
  episodeAction: { width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center' },
  rail: { gap: 16 },
  railItem: { gap: 4 },
  railControls: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  railControl: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
  overlayCard: { borderRadius: 12, overflow: 'hidden', justifyContent: 'flex-end' },
  overlayPlaceholder: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, alignItems: 'center', justifyContent: 'center' },
  overlayShade: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0 },
  overlayTitle: { fontSize: 14, fontWeight: '700', paddingHorizontal: 10, paddingBottom: 8 },
  relatedGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  relatedCell: { width: '31.5%', flexGrow: 0 },
  issueCard: { borderWidth: 1, borderRadius: 12, overflow: 'hidden' },
  issueCover: { width: '100%', aspectRatio: 16 / 9, overflow: 'hidden' },
  issueThumb: { width: 64, height: 64, overflow: 'hidden', borderRadius: 8 },
  issueRow: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12 },
  issueText: { padding: 12, gap: 4, flexShrink: 1 },
  issueActions: { flexDirection: 'row', gap: 8, paddingHorizontal: 12, paddingBottom: 12 },
  issueButton: { height: 36, borderRadius: 8, paddingHorizontal: 20, alignItems: 'center', justifyContent: 'center' },
  issueRead: { position: 'absolute', top: 8, left: 8, width: 22, height: 22, borderRadius: 11, alignItems: 'center', justifyContent: 'center' },
  showMore: { alignSelf: 'flex-start', paddingVertical: 8 },
  listCard: { gap: 4, alignItems: 'center' },
  railTitle: { fontSize: 13, fontWeight: '600' },
  stepper: { flexDirection: 'row', gap: 8 },
  seasonRow: { gap: 8 },
  seasonChip: { borderWidth: 1, borderRadius: 16, paddingHorizontal: 12, paddingVertical: 6, gap: 2, alignItems: 'center' },
  step: { flex: 1, minHeight: 40, borderWidth: 1, borderColor: 'transparent', borderRadius: 8, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 8 },
});
