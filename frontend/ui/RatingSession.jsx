import React, { useState } from 'react';
import { StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { PageHeading, PageState } from '../pages/PageChrome';
import { ArtworkImage } from './ArtworkImage';
import { Button } from './Button';
import { GroupedRow, RowGroup } from './GroupedRows';
import { MediaCard } from './MediaCard';
import { NumberPickerRow } from './NumberPickerRow';
import { Rail as SharedRail } from './Rail';
import { RatingStars } from './RatingStars';
import { actionIcons } from './actionIcons';
import { ratingCardModel } from './cardModels';
import { Tabs } from './controls/Navigation';
import { useInlineNumbers } from './inlineNumbers';
import { CRITERION_PREFIX, criterionStep, formatResult } from './ratingScaleModel';
import { draftScore, fromDisplay, scoreLabel, setCriterion, setOverall, toDisplay, usesStars } from './ratingSessionModel';

export const ratingSessionLabels = {
  back: 'Back',
  direct: 'Rate',
  compare: 'Compare',
  mode: 'Rating method',
  rating: 'Rating',
  notRated: 'Not rated',
  confirm: 'Confirm',
  keep: 'Keep rating',
  skip: 'Skip',
  undo: 'Undo',
  more: 'I liked it more',
  same: 'About the same',
  less: 'I liked it less',
  forget: "Don't remember",
};

const REFERENCE_WIDTH = 110;
const SIDE_BY_SIDE = 760;

const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

function dayLabel(value) {
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

function facts(row) {
  return [row.year, ...(row.platforms?.length ? row.platforms.slice(0, 2) : row.genres?.slice(0, 2) || [])]
    .filter(Boolean).join(' · ');
}

function Stars({ criterion, label, value, size, palette, renderStar, onSelect }) {
  const colors = { lit: '#facc15', unlit: palette.surfaceMuted, muted: palette.textMuted, focusStyle: palette.focusStyle };
  return <RatingStars scaleMax={Number(criterion.max)} value={value} label={label} showLabels={false}
    onSelect={onSelect} renderStar={lit => renderStar(lit, size, colors)} palette={colors} />;
}

/** One score for the whole title, on the viewer's own scale. */
function ScoreEditor({ state, palette, text, renderStar, compact }) {
  const { scale } = state;
  const shown = toDisplay(state.score, scale);
  return <View style={styles.scoreEditor}>
    <Text accessibilityLiveRegion="polite" style={[styles.score, { color: shown == null ? palette.textMuted : palette.text }]}>
      {shown == null ? text.notRated : `${scoreLabel(state.score, scale)} / ${scale.max}`}
    </Text>
    <View style={{ maxWidth: scale.max * 42 }}>
      <Stars renderStar={renderStar} criterion={{ min: 1, max: scale.max }} label={text.rating} value={shown} size={compact ? 26 : 32} palette={palette}
        onSelect={value => state.change(setOverall(state.draft, fromDisplay(value, scale), scale))} />
    </View>
  </View>;
}

/** The custom scale: each criterion, and the result they work out to. */
function CriteriaEditor({ state, palette, text, renderWheel, renderStar, showActive, compact }) {
  const { scale, draft } = state;
  const [open, setOpen] = useState(null);
  const inline = useInlineNumbers();
  const { criteria } = scale.custom;
  const result = state.score;
  const calculated = draftScore({ ...draft, score_is_manual: '' }, scale);
  return <View style={styles.criteria}>
    <RowGroup variant="inset" palette={palette} title={scale.custom.name}>
      {criteria.map((criterion, index) => {
        const value = draft[CRITERION_PREFIX + criterion.id];
        const active = showActive && index === state.active;
        // The arrow marks where a typed number goes.
        const label = active ? `› ${criterion.name}` : criterion.name;
        const set = next => state.change(setCriterion(draft, criterion.id, next));
        return usesStars(criterion)
          ? <GroupedRow key={criterion.id} label={label} wrap palette={palette} accessibilityLabel={criterion.name}>
            {/* A phone gives the stars a line of their own, so every row matches and each star is easier to hit. */}
            <View style={[styles.criterionStars, { width: compact ? '100%' : Number(criterion.max) * 26 }, compact && styles.criterionStarsBelow]}>
              <Stars renderStar={renderStar} criterion={criterion} label={criterion.name} value={value === '' ? null : Number(value)} size={compact ? 24 : 20}
                palette={palette} onSelect={next => { state.setActive(index); set(next); }} />
            </View>
          </GroupedRow>
          : <NumberPickerRow key={criterion.id} label={label} min={criterion.min} max={criterion.max}
            step={inline ? 1 : criterionStep(criterion)} palette={palette} inline={inline} value={value}
            placeholder={text.notRated} renderWheel={renderWheel}
            open={open === criterion.id} onOpenChange={next => setOpen(next ? criterion.id : null)}
            onChange={set} onClear={() => set('')} />;
      })}
    </RowGroup>
    <RowGroup variant="inset" palette={palette}>
      <NumberPickerRow label={text.rating} min={0} max={10} step={0.5} decimal palette={palette} inline={inline}
        value={result ?? ''} display={formatResult(result)} startAt={result ?? 5} placeholder={text.notRated}
        renderWheel={renderWheel} open={open === 'rating'} onOpenChange={next => setOpen(next ? 'rating' : null)}
        onChange={next => state.change({ ...draft, score: next, score_is_manual: '1' })}
        onClear={calculated == null || draft.score_is_manual ? () => state.change(setOverall(draft, null, scale)) : undefined} />
    </RowGroup>
  </View>;
}

function Comparison({ state, palette, text, newTab, onOpen }) {
  const { compare, row, scale } = state;
  if (compare.status === 'none') {
    return <Text style={[styles.copy, { color: palette.textSecondary }]}>
      {compare.seen.length ? 'There are no more titles to compare with. Rate this one directly.'
        : 'Rate a few more titles like this one first, then Floppy can compare them.'}
    </Text>;
  }
  if (compare.status === 'error') {
    return <PageState state="error" palette={palette} error={{ title: 'The comparison could not load' }} onRetry={state.retryCompare} />;
  }
  const { anchor } = compare;
  return <View style={styles.comparison}>
    <View style={styles.anchor}>
      {anchor ? <MediaCard variant="grid" readOnly width={140} palette={palette}
        model={ratingCardModel(anchor, { scoreText: scoreLabel(anchor.score, scale), newTab })}
        onOpen={onOpen && anchor.url ? () => onOpen(anchor) : undefined} />
        : <PageState state="loading" palette={palette} labels={{ loading: 'Finding a title…' }} />}
    </View>
    <View style={styles.answers}>
      <Text accessibilityLiveRegion="polite" style={[styles.question, { color: palette.text }]}>
        {anchor ? `How does ${row.title} compare with ${anchor.title}?` : ' '}
      </Text>
      {['more', 'same', 'less'].map(value => <Button key={value} label={text[value]} tone="surface" size="lg" width="full"
        palette={palette} disabled={!anchor} onPress={() => state.answer(value)} />)}
      <Button label={text.forget} tone="ghost" size="lg" width="full" disabled={!anchor} onPress={() => state.answer('skip')}
        palette={{ ...palette, ghost: ghost(palette) }} />
    </View>
  </View>;
}

const ghost = palette => ({ background: 'transparent', pressed: palette.surfaceStrong, hovered: palette.surfaceStrong,
  text: palette.textSecondary, border: 'transparent' });

function References({ state, palette, Rail, newTab, onOpen }) {
  const { similar, scale, score, row } = state;
  const near = scoreLabel(similar.score ?? score, scale);
  // One line stands in for the row while there is nothing to show, at the same height, so rating never moves the buttons.
  const note = score == null ? 'Pick a rating to see what else you rated around it.'
    : similar.status === 'error' ? 'Your similar ratings could not load.'
      : similar.status === 'ready' && !similar.rows.length ? `You have not rated anything else around ${near} yet.` : null;
  return <View style={styles.references}>
    {similar.rows.length && !note ? <Rail title={`You also rated around ${near}`} items={similar.rows}
      itemWidth={REFERENCE_WIDTH} itemGap={12} palette={palette} key={row.id}
      renderItem={item => <MediaCard variant="grid" readOnly width={REFERENCE_WIDTH} palette={palette}
        model={ratingCardModel(item, { scoreText: scoreLabel(item.score, scale), newTab })}
        onOpen={onOpen && item.url ? () => onOpen(item) : undefined} />} />
      : <Text style={[styles.copy, { color: palette.textMuted }]}>{note || ' '}</Text>}
  </View>;
}

/** Rapid Rating: one title at a time. `state` is useRatingSession; the adapters own keys, links and the wheel. */
export function RatingSession({
  state, labels, palette, Rail = SharedRail, renderWheel, renderStar, onOpen, newTab = false, keyboardHint,
}) {
  const text = { ...ratingSessionLabels, ...labels };
  const { width: viewport } = useWindowDimensions();
  const [available, setAvailable] = useState(0);
  const wide = (available || viewport) >= SIDE_BY_SIDE;
  const { row, scale } = state;
  const artWidth = wide ? 220 : 72;
  const back = <Button label={text.back} icon={actionIcons.chevronLeft} tone="surface" size="lg" palette={palette} onPress={state.end} />;
  const failed = state.failures.length ? <View accessibilityRole="alert" style={[styles.failure, { borderColor: palette.danger }]}>
    <Text style={[styles.copy, styles.failureText, { color: palette.text }]}>
      {state.failures.length === 1 ? `Your rating for ${[state.failures[0].row.title, state.failures[0].row.subtitle].filter(Boolean).join(', ')} was not saved.`
        : `${state.failures.length} ratings were not saved.`}
    </Text>
    <Button label="Try again" tone="surface" palette={palette} onPress={state.retry} />
  </View> : null;
  const undo = <Button label={text.undo} tone="surface" size="lg" palette={palette} disabled={!state.canUndo} onPress={state.undo} />;

  if (!row) {
    const finished = [state.rated && `rated ${plural(state.rated, 'title', 'titles')}`,
      state.kept && `kept ${plural(state.kept, 'rating', 'ratings')}`,
      state.skipped && `skipped ${state.skipped}`].filter(Boolean).join(', ');
    return <View style={styles.root}>
      <View style={styles.bar}>{back}{state.canUndo ? undo : null}</View>
      {failed}
      <PageState state={state.status === 'done' ? 'empty' : state.status} palette={palette}
        labels={{ loading: 'Loading more titles…' }}
        empty={{ title: 'That is everything', body: finished ? `You ${finished}.` : undefined, actionLabel: 'Back to Ratings' }}
        error={{ title: 'More titles could not load' }} onRetry={state.loadMore} onEmptyAction={state.end} />
    </View>;
  }

  const detail = [facts(row), row.consumed_at && `Finished ${dayLabel(row.consumed_at)}`,
    row.score != null && `Rated ${scoreLabel(row.score, scale)}${row.rated_at ? ` on ${dayLabel(row.rated_at)}` : ''}`].filter(Boolean);
  const heading = <View style={styles.heading}>
    <PageHeading title={row.title} palette={palette} titleStyle={wide ? undefined : styles.compactTitle} />
    {row.subtitle ? <Text style={[styles.subtitle, { color: palette.textSecondary }]}>{row.subtitle}</Text> : null}
    {detail.map(line => <Text key={line} style={[styles.copy, { color: palette.textMuted }]}>{line}</Text>)}
  </View>;
  const editor = <View style={styles.editor}>
    <Tabs label={text.mode} selected={state.mode} onSelect={state.chooseMode} palette={palette}
      items={[{ key: 'direct', label: text.direct }, { key: 'compare', label: text.compare }]} />
    {state.mode === 'compare' ? <Comparison state={state} palette={palette} text={text} newTab={newTab} onOpen={onOpen} /> : <>
      {state.suggested ? <Text accessibilityLiveRegion="polite" style={[styles.copy, { color: palette.textSecondary }]}>
        Suggested from your comparisons. Change it or confirm it.
      </Text> : null}
      {scale.custom ? <CriteriaEditor key={row.id} state={state} palette={palette} text={text} renderWheel={renderWheel} renderStar={renderStar}
        showActive={Boolean(keyboardHint)} compact={!wide} />
        : <ScoreEditor renderStar={renderStar} state={state} palette={palette} text={text} compact={!wide} />}
    </>}
    <View style={styles.actions}>
      {state.mode === 'direct' ? <Button label={state.unchanged ? text.keep : text.confirm} size="lg" palette={palette}
        disabled={state.score == null} onPress={state.confirm} /> : null}
      <Button label={text.skip} tone="surface" size="lg" palette={palette} onPress={state.skip} />
      {undo}
    </View>
    {keyboardHint ? <Text style={[styles.hint, { color: palette.textMuted }]}>{keyboardHint}</Text> : null}
  </View>;
  const art = <View style={{ width: artWidth, aspectRatio: 2 / 3, borderRadius: 8, overflow: 'hidden' }}>
    <ArtworkImage key={row.id} src={row.image} title={row.title} loading="eager" style={StyleSheet.absoluteFill} palette={palette} />
  </View>;

  return <View style={styles.root} testID="rating-session" onLayout={event => setAvailable(event.nativeEvent.layout.width)}>
    <View style={styles.bar}>
      {back}
      <Text accessibilityLiveRegion="polite" style={[styles.copy, { color: palette.textMuted }]}>
        {`${state.index + 1} of ${state.total}`}
      </Text>
    </View>
    {failed}
    {wide ? <View style={styles.wide}>{art}<View style={styles.wideBody}>{heading}{editor}</View></View>
      : <><View style={styles.narrow}>{art}<View style={styles.narrowHeading}>{heading}</View></View>{editor}</>}
    {state.mode === 'direct' ? <References state={state} palette={palette} Rail={Rail} newTab={newTab} onOpen={onOpen} /> : null}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 20, minWidth: 0 },
  bar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  wide: { flexDirection: 'row', gap: 28, alignItems: 'flex-start' },
  wideBody: { flex: 1, minWidth: 0, gap: 20, maxWidth: 640 },
  narrow: { flexDirection: 'row', gap: 14, alignItems: 'flex-start' },
  narrowHeading: { flex: 1, minWidth: 0 },
  heading: { gap: 4, minWidth: 0 },
  compactTitle: { fontSize: 22, lineHeight: 28 },
  subtitle: { fontSize: 16, lineHeight: 22, fontWeight: '600' },
  copy: { fontSize: 14, lineHeight: 20 },
  hint: { fontSize: 12, lineHeight: 17 },
  editor: { gap: 16, minWidth: 0 },
  scoreEditor: { gap: 12 },
  score: { fontSize: 28, lineHeight: 34, fontWeight: '700' },
  criteria: { gap: 12 },
  criterionStars: { paddingVertical: 8 },
  criterionStarsBelow: { paddingTop: 0 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  comparison: { flexDirection: 'row', gap: 20, alignItems: 'flex-start', minHeight: 270 },
  anchor: { width: 140 },
  answers: { flex: 1, minWidth: 0, maxWidth: 320, gap: 10 },
  question: { fontSize: 16, lineHeight: 22, fontWeight: '600' },
  references: { minHeight: 250 },
  failure: { flexDirection: 'row', alignItems: 'center', gap: 12, borderWidth: 1, borderRadius: 8, padding: 12 },
  failureText: { flex: 1 },
});
