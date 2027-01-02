import React from 'react';
import { Image, Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { SettingsMenu } from './SettingsMenu';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';
import { ArtworkImage } from './ArtworkImage';
// Use the universal implementation because the platform card adapters only export MediaCard.
import { CornerChip } from './MediaCard.jsx';
import { getCardMenu } from './cardMenuHost';
import { buildCardMenu } from './cardMenu';

// One History entry as a list row: a wide thumbnail, then the title, what was
// played and the date. It offers the same actions as the grid card, through the
// same press-and-hold menu.

const GAP = 12;

function videoClock(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const remainder = total % 60;
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`
    : `${minutes}:${String(remainder).padStart(2, '0')}`;
}

export function videoWatchLabel(history) {
  if (history.watch_seconds == null) return history.unknown_label || 'Watch time unknown';
  const total = Math.max(0, Math.floor(history.watch_seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const seconds = total % 60;
  const duration = [hours && `${hours}h`, minutes && `${minutes}m`, (seconds || !total) && `${seconds}s`]
    .filter(Boolean).join(' ');
  const runtime = history.published_runtime_seconds;
  const percent = runtime > 0 ? ` (${Math.round(total / runtime * 100)}%)` : '';
  return `${history.is_estimate ? '~' : ''}${duration}${percent}`;
}

// The title is the thing itself or what contains it (show, podcast, album); the
// line under it says which part: "S1 • E3 - Reboot", a podcast episode, or the
// track. A film shows its release year.
export function historyRowText(entry) {
  const number = [
    entry.seasonNumber == null ? '' : `S${entry.seasonNumber}`,
    entry.episodeNumber == null ? '' : `E${entry.episodeNumber}`,
  ].filter(Boolean).join(' • ');
  if (entry.mediaType === 'episode' || entry.mediaType === 'podcast') {
    const showTitle = entry.show?.title || '';
    return {
      title: showTitle || entry.title,
      detail: [number, showTitle ? entry.title : ''].filter(Boolean).join(' - '),
    };
  }
  if (entry.mediaType === 'music') {
    return { title: entry.title, detail: [entry.album?.title || entry.album?.artist_name, entry.subtitle].filter(Boolean).join(' · ') };
  }
  if (entry.mediaType === 'video') return { title: entry.title, detail: entry.subtitle || '' };
  return {
    title: entry.title,
    detail: entry.releaseYear ? String(entry.releaseYear) : entry.subtitle || '',
  };
}

// Wide art fills the frame. Anything else (album and podcast covers, or a
// poster with no wide art) is shown whole over a heavily blurred copy of
// itself, so the frame is a wash of its own colours and nothing is cropped.
function RowArtwork({ entry, title, palette }) {
  const poster = entry.image?.src || '';
  const wide = entry.landscape || (entry.mediaType === 'video' ? poster : '');
  const wash = !wide && Boolean(poster) && !poster.startsWith('data:');
  return <>
    {wash ? <Image source={{ uri: poster }} blurRadius={40} resizeMode="cover" accessible={false}
      style={[StyleSheet.absoluteFill, styles.wash]} /> : null}
    <ArtworkImage src={wide || poster} fallback={wide ? poster : ''} title={title} variant="media-card"
      loading="lazy" palette={wash ? { ...palette, placeholder: 'transparent' } : palette}
      resizeMode={wide ? 'cover' : 'contain'} style={StyleSheet.absoluteFill} />
  </>;
}

// `linkProps` makes the row a real link where the platform has one (web: `href`).
export function HistoryRow({ entry, actions, actionLabel, watchAnchor, palette, onOpen, onAction, dateLabel, width, ranking, linkProps }) {
  const { width: viewportWidth } = useWindowDimensions();
  if (ranking) return <RowBody testID={entry.testID} style={[styles.rankingRow, ranking.style]}
    onPress={onOpen ? () => onOpen(entry) : undefined} palette={palette}>
    <View aria-hidden accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
      style={[styles.thumbnail, styles.rankingThumbnail, {
        width: ranking.narrow ? 104 : 116, backgroundColor: palette.surface,
      }]}>
      {entry.image?.src ? <RowArtwork entry={entry} title={entry.title} palette={palette} />
        : <Icon spec={actionIcons[entry.typeIcon] || actionIcons.image} size={22} color={entry.typeColor} />}
    </View>
    <View style={styles.rankingCopy}>
      {entry.typeLabel ? <View style={styles.rankingTypeRow}>
        {entry.typeIcon ? <Icon spec={actionIcons[entry.typeIcon]} size={13} color={entry.typeColor} /> : null}
        <Text numberOfLines={1} style={[styles.rankingType, { color: entry.typeColor }]}>{entry.typeLabel}</Text>
      </View> : null}
      <Text numberOfLines={1} style={[styles.rankingTitle, { color: palette.text }]}>{entry.title}</Text>
      {/* A subtitle written as separate lines keeps them: dates, then the other figure. */}
      {entry.subtitle ? <Text numberOfLines={String(entry.subtitle).includes('\n') ? 2 : 1}
        style={[styles.rankingType, { color: palette.textMuted }]}>
        {entry.subtitle}
      </Text> : null}
    </View>
    {ranking.accessory}
  </RowBody>;

  const thumbnail = Math.round(Math.min(180, Math.max(120, viewportWidth * 0.3)));
  const { title, detail } = historyRowText(entry);
  const video = entry.mediaType === 'video' ? entry.videoHistory : null;
  const videoDetail = video ? [video.channel, dateLabel || entry.dateLine].filter(Boolean).join(' · ') : '';
  const watchLabel = video ? videoWatchLabel(video) : '';
  const NativeCardMenu = getCardMenu();
  const menu = NativeCardMenu ? buildCardMenu({ title }, { actions }) : [];

  const items = actions?.items || [];
  const hasMenu = items.length > 0 && Boolean(onAction);
  // The native long-press host needs an explicit width even beside the menu.
  const bodyWidth = width && hasMenu ? Math.max(0, width - 44) : width;
  const row = ({ onLongPress } = {}) => <RowBody onLongPress={onLongPress} width={bodyWidth}
    style={hasMenu ? styles.withMenu : null} linkProps={linkProps}
    accessibilityLabel={[title, video ? videoDetail : detail, video ? watchLabel : dateLabel].filter(Boolean).join(', ')}
    actions={actions?.items} onAction={onAction}
    onPress={onOpen ? () => onOpen(entry) : undefined} palette={palette}>
    <View style={[styles.thumbnail, { width: thumbnail, backgroundColor: palette.surfaceStrong }]}>
      <RowArtwork entry={entry} title={title} palette={palette} />
      {video?.published_runtime_seconds > 0 ? <CornerChip
        chip={{ kind: 'runtime', text: videoClock(video.published_runtime_seconds) }}
        palette={palette} labels={{}} overlay /> : null}
    </View>
    {/* An explicit width too: inside the iOS menu host, long lines otherwise do not wrap. */}
    <View style={[styles.text, width ? { width: Math.max(0, bodyWidth - thumbnail - GAP) } : styles.flexText]}>
      <Text numberOfLines={1} style={[styles.title, { color: palette.text }]}>{title}</Text>
      {video ? <>
        {videoDetail ? <Text numberOfLines={2} style={[styles.detail, { color: palette.textMuted }]}>{videoDetail}</Text> : null}
        <Text numberOfLines={2} style={[styles.date, { color: palette.textSecondary }]}>{watchLabel}</Text>
      </> : <>
        {detail ? <Text numberOfLines={2} style={[styles.detail, { color: palette.textMuted }]}>{detail}</Text> : null}
        {dateLabel ? <Text numberOfLines={2}
          style={[styles.date, { color: palette.textSecondary }]}>{dateLabel}</Text> : null}
      </>}
    </View>
  </RowBody>;

  // The wrapper keeps the row at the list's width whatever its text measures, so a
  // long title truncates instead of widening and shifting the row.
  // The height is reserved too: the iOS menu host sizes itself a moment after it
  // mounts, and the rows below would otherwise jump.
  const reserved = Math.round((thumbnail * 9) / 16) + 2 * GAP + 1;
  return <View style={[width ? { width, minHeight: reserved, overflow: 'hidden' } : null,
    hasMenu && [styles.actionRow, { borderBottomColor: palette.border }]]}>
    <View style={hasMenu ? styles.flexText : null}>
    {menu.length ? <NativeCardMenu actions={menu} palette={palette}
      onPressAction={event => {
        const id = event.nativeEvent.event;
        if (id.startsWith('action-')) onAction?.(actions.items[Number(id.slice(7))]);
      }}>
      <MenuTarget render={row} />
    </NativeCardMenu> : row()}
    </View>
    {hasMenu ? <View style={styles.trigger}>
      <SettingsMenu watchAnchor={watchAnchor} label={`${title} · ${actionLabel || 'Actions'}`} icon={actionIcons.ellipsis} palette={palette}
        items={() => items.flatMap((action, index) => [
          ...(index && action.key === 'delete' ? [{ separator: true }] : []),
          { key: action.key, label: action.title, icon: action.icon, danger: action.key === 'delete',
            onSelect: () => onAction(action) },
        ])} />
    </View> : null}
  </View>;
}

// The menu host hands its long-press handler to its only child.
function MenuTarget({ render, onLongPress }) {
  return render({ onLongPress });
}

function RowBody({ children, onPress, onLongPress, accessibilityLabel, actions = [], onAction, palette, width, style, testID, linkProps }) {
  if (!onPress && !onLongPress && !actions.length && !linkProps) {
    return <View testID={testID} style={[styles.row, { borderBottomColor: palette.border }, style]}>{children}</View>;
  }
  return <Pressable testID={testID} accessibilityRole={linkProps ? 'link' : 'button'} {...linkProps}
    accessibilityLabel={accessibilityLabel}
    accessibilityActions={actions.map(action => ({ name: action.key, label: action.title }))}
    onAccessibilityAction={event => {
      const action = actions.find(item => item.key === event.nativeEvent.actionName);
      if (action) onAction?.(action);
    }}
    onPress={onPress} onLongPress={onLongPress}
    style={({ pressed }) => [styles.row, width ? { width } : null, { borderBottomColor: palette.border },
      pressed && styles.pressed, style]}>
    {children}
  </Pressable>;
}

const styles = StyleSheet.create({
  row: { width: '100%', flexDirection: 'row', alignItems: 'center', gap: GAP, paddingVertical: 12, borderBottomWidth: 1 },
  actionRow: { flexDirection: 'row', alignItems: 'center', borderBottomWidth: 1 },
  withMenu: { borderBottomWidth: 0 },
  trigger: { width: 44, alignItems: 'center' },
  rankingRow: { gap: 10 },
  rankingThumbnail: { aspectRatio: 5 / 3, alignItems: 'center', justifyContent: 'center' },
  rankingCopy: { flex: 1, minWidth: 0, gap: 1 },
  rankingTypeRow: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  rankingType: { fontSize: 11, lineHeight: 15, flexShrink: 1 },
  rankingTitle: { fontSize: 15, lineHeight: 18, fontWeight: '600' },
  pressed: { opacity: 0.7 },
  thumbnail: { aspectRatio: 16 / 9, borderRadius: 8, overflow: 'hidden' },
  // Scaled up so the blurred copy's soft edges fall outside the frame.
  wash: { transform: [{ scale: 1.4 }] },
  text: { minWidth: 0, gap: 3 },
  flexText: { flex: 1 },
  title: { fontSize: 16, lineHeight: 21 },
  detail: { fontSize: 13, lineHeight: 18 },
  date: { fontSize: 13, lineHeight: 18, fontWeight: '600' },
});
