import React, { useState } from 'react';
import { StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { PageHeading, PageState } from '../pages/PageChrome';
import { ArtworkImage } from './ArtworkImage';
import { Button } from './Button';
import { GroupedRow, GroupSurface, RowGroup } from './GroupedRows';
import { MediaCard } from './MediaCard';
import { NumberPickerRow, NumberStepper } from './NumberPickerRow';
import { Rail as SharedRail } from './Rail';
import { ComparisonConfidence, RatingComparison } from './RatingComparison';
import { RatingStars } from './RatingStars';
import { ratingCardModel } from './cardModels';
import { Tabs } from './controls/Navigation';
import { PageBack } from './PageBack';
import { textRoles } from './textRoles';
import { useInlineNumbers } from './inlineNumbers';
import { CRITERION_PREFIX, criterionStep, formatResult, formatScore } from './ratingScaleModel';
import { comparisonSize, draftScore, fromDisplay, scoreLabel, setCriterion, setOverall, toDisplay, usesStars } from './ratingSessionModel';

export const ratingSessionLabels = {
  back: 'Back',
  direct: 'Rate',
  compare: 'Compare',
  mode: 'Rating method',
  rating: 'Rating',
  ratingSoFar: 'Rating so far',
  notRated: 'Not rated',
  confirm: 'Confirm',
  keep: 'Keep rating',
  skip: 'Skip',
  undo: 'Undo',
  overall: 'Set it yourself',
  calculated: 'Use calculated',
  question: 'Which did you like more?',
  more: 'This one',
  less: 'That one',
  same: 'About the same',
  forget: "Don't remember",
};

const REFERENCE_WIDTH = 110;
const SIDE_BY_SIDE = 760;
const WIDE_BODY = 900;
const PANE_GAP = 32;
const STAR = 28;
// Room for the facts and the overall score beside the parts.
const SUMMARY_WIDTH = 170;

const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

function dayLabel(value) {
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

function facts(row) {
  return [row.year, ...(row.platforms?.length ? row.platforms.slice(0, 2) : row.genres?.slice(0, 2) || [])]
    .filter(Boolean).join(' · ');
}

function Stars({ criterion, label, value, size, palette, renderStar, onSelect, step }) {
  const colors = { lit: '#facc15', unlit: palette.surfaceMuted, muted: palette.textMuted, focusStyle: palette.focusStyle };
  return <RatingStars scaleMax={Number(criterion.max)} value={value} label={label} showLabels={false}
    step={step} onSelect={onSelect} renderStar={lit => renderStar(lit, size, colors)} palette={colors} />;
}

/** One score for the whole title, on the viewer's own scale. */
function ScoreEditor({ state, palette, text, renderStar, compact, inline, valueLabel }) {
  const { scale } = state;
  const shown = toDisplay(state.score, scale);
  const size = inline ? 20 : compact ? 22 : 30;
  const value = shown == null ? text.notRated : `${scoreLabel(state.score, scale)} / ${scale.max}`;
  return <View style={[styles.scoreEditor, inline && styles.scoreInline]}>
    <Text accessibilityLabel={valueLabel ? `${valueLabel}: ${value}` : undefined}
      accessibilityLiveRegion="polite" style={[inline ? textRoles.metric : textRoles.display, { color: shown == null ? palette.textMuted : palette.text }]}>
      {value}
    </Text>
    <View style={[{ width: scale.max * (size + 7), maxWidth: '100%' }, inline && styles.inlineStars]}>
      <Stars renderStar={renderStar} criterion={{ min: 1, max: scale.max }} label={text.rating} value={shown} size={size} palette={palette}
        onSelect={value => state.change(setOverall(state.draft, fromDisplay(value, scale), scale))} />
    </View>
  </View>;
}

/** How wide the lines of a custom scale are: name, control, number. */
function partsWidth(criteria) {
  const control = Math.max(...criteria.map(item => (usesStars(item) ? Number(item.max) * STAR + 44 : 170)));
  return 24 + 110 + 16 + control;
}

/** The custom scale beside the artwork: the facts and the result in one column, a plain line for each part in the next.
    One part, or too little room, stacks them. */
function CriteriaColumns({ state, palette, text, renderStar, showActive, facts: known, columns }) {
  const { scale, draft, score } = state;
  const manual = Boolean(draft.score_is_manual);
  const [setting, setSetting] = useState(false);
  const own = setting || manual;
  return <View style={columns ? styles.columnsWide : styles.columns}>
    <View style={columns ? styles.summary : styles.summaryStacked}>
      {known}
      <View style={styles.result}>
        {own ? <NumberStepper label={text.rating} min={0} max={10} step={0.5} value={score ?? ''} palette={palette}
          onChange={next => state.change(setOverall(draft, next === '' ? null : next, scale))} />
          : <Text accessibilityLiveRegion="polite" style={[textRoles.display, { color: score == null ? palette.textMuted : palette.text }]}>
            {score == null ? text.notRated : `${formatResult(score)} / 10`}
          </Text>}
        <Button label={own ? text.calculated : text.overall} tone="surface" onPress={() => {
          if (manual) state.change(setOverall(draft, null, scale));
          setSetting(!own);
        }} />
      </View>
    </View>
    <View style={styles.parts}>
      {scale.custom.criteria.map((criterion, index) => {
        const value = draft[CRITERION_PREFIX + criterion.id];
        // The tint marks where a typed number goes.
        const active = showActive && index === state.active;
        const set = next => { state.setActive(index); state.change(setCriterion(draft, criterion.id, next)); };
        return <View key={criterion.id} style={[styles.part, active && { backgroundColor: palette.surfaceMuted }]}>
          <Text numberOfLines={2} style={[styles.partName, { color: palette.text }]}>{criterion.name}</Text>
          {usesStars(criterion) ? <>
            <View style={{ width: Number(criterion.max) * STAR }}>
              <Stars renderStar={renderStar} criterion={criterion} step={0.5} label={criterion.name} value={value === '' ? null : Number(value)}
                size={22} palette={active ? { ...palette, surfaceMuted: palette.border } : palette} onSelect={set} />
            </View>
            <Text style={[styles.partValue, { color: palette.textSecondary }]}>{value === '' ? '' : formatScore(Number(value))}</Text>
          </> : <NumberStepper label={criterion.name} min={criterion.min} max={criterion.max} step={criterionStep(criterion)}
            value={value} palette={palette} onChange={set} />}
        </View>;
      })}
    </View>
  </View>;
}

/** The custom scale on a phone: the same grouped rows as the track form. */
function CriteriaRows({ state, palette, text, renderWheel, renderStar }) {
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
        const label = criterion.name;
        const set = next => state.change(setCriterion(draft, criterion.id, next));
        return usesStars(criterion)
          ? <GroupedRow key={criterion.id} label={label} wrap palette={palette} accessibilityLabel={criterion.name}>
            {/* The stars get a line of their own, so every row matches and each star is easier to hit. */}
            <View style={styles.criterionStars}>
              <Stars renderStar={renderStar} criterion={criterion} step={0.5} label={criterion.name} value={value === '' ? null : Number(value)} size={24}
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

function References({ state, palette, Rail, newTab, onOpen, separated, embedded = false, itemWidth = REFERENCE_WIDTH }) {
  const { similar, scale, score, row } = state;
  const near = scoreLabel(similar.score ?? score, scale);
  const note = score == null ? 'Nearby ratings appear once you have a score.'
    : similar.status === 'error' ? 'Your similar ratings could not load.'
      : similar.status === 'ready' && !similar.rows.length ? `You have not rated anything else around ${near} yet.` : null;
  return <View style={[styles.references, separated && styles.referenceDivider, { borderTopColor: palette.border }]}>
    {similar.rows.length && !note ? <Rail title={`You also rated around ${near}`} items={similar.rows}
      itemWidth={itemWidth} itemGap={12} palette={palette} key={row.id}
      renderItem={item => <MediaCard variant="grid" readOnly embedded={embedded} width={itemWidth} palette={palette}
        model={ratingCardModel(item, { scoreText: scoreLabel(item.score, scale), newTab })}
        onOpen={onOpen && item.url ? () => onOpen(item) : undefined} />} />
      : <Text style={[textRoles.secondary, { color: palette.textMuted }]}>{note || 'Loading nearby ratings…'}</Text>}
  </View>;
}

/** Rapid Rating: one title at a time. `state` is useRatingSession; the adapters own keys, links and the wheel. */
export function RatingSession({
  state, labels, palette, Rail = SharedRail, renderWheel, renderStar, onOpen, newTab = false, keyboardHint,
}) {
  const text = { ...ratingSessionLabels, ...labels };
  const { width: viewport, height } = useWindowDimensions();
  const [available, setAvailable] = useState(0);
  const width = available || Math.max(0, viewport - 32);
  const wide = width >= SIDE_BY_SIDE;
  const { row, scale, compare } = state;
  const comparing = state.mode === 'compare';
  const split = wide && (comparing || !scale?.custom);
  const layoutWidth = Math.min(width, split ? 1160 : WIDE_BODY);
  const scorePane = split ? Math.min(400, Math.round(layoutWidth * 0.36)) : layoutWidth;
  const stageWidth = split ? layoutWidth - scorePane - PANE_GAP : layoutWidth;
  const inlineScore = comparing && !split && scorePane >= 300 && scorePane < 520;
  const shortCompare = comparing && !split && height < 720;
  const comparePair = comparing && ['idle', 'loading', 'asking'].includes(compare.status);
  const pairedPanel = split && comparePair;
  const scoreHeading = !shortCompare || !inlineScore || scale.custom;
  const artWidth = wide ? Math.min(240, Math.round(stageWidth * 0.4)) : 88;
  // Draws nothing on the Duo, whose rail shows Back; there the rail ends the session.
  const back = <PageBack label={text.back} compact palette={palette} onPress={state.end} />;
  const failed = state.failures.length ? <View accessibilityRole="alert" style={[styles.failure, { borderColor: palette.danger }]}>
    <Text style={[textRoles.body, styles.failureText, { color: palette.text }]}>
      {state.failures.length === 1 ? `Your rating for ${[state.failures[0].row.title, state.failures[0].row.subtitle].filter(Boolean).join(', ')} was not saved.`
        : `${state.failures.length} ratings were not saved.`}
    </Text>
    <Button label="Try again" tone="surface" onPress={state.retry} />
  </View> : null;
  // Alternatives stay quiet so the one commit of the step stands alone at the trailing edge (C-ACTION.2).
  const aside = (label, onPress, disabled) => <Button label={label} tone="text-quiet" size="lg" paddingX={12} disabled={disabled} onPress={onPress} />;
  const undo = aside(text.undo, state.undo, !state.canUndo);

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
  const beside = wide && Boolean(scale.custom);
  const room = Math.min(width - artWidth - 28, WIDE_BODY);
  const columns = beside && scale.custom.criteria.length > 1 && room >= partsWidth(scale.custom.criteria) + SUMMARY_WIDTH + 28;
  const details = detail.length > 0 ? <Text style={[textRoles.secondary, { color: palette.textMuted }]}>{detail.join(' · ')}</Text> : null;
  const heading = <View style={styles.heading}>
    <PageHeading title={row.title} palette={palette} titleStyle={wide ? textRoles.pageTitle : textRoles.sectionTitle} />
    {row.subtitle ? <Text style={[textRoles.label, { color: palette.textSecondary }]}>{row.subtitle}</Text> : null}
    {beside ? null : details}
  </View>;
  const size = comparisonSize({ width: stageWidth, height, split });
  const actions = <View style={styles.footer}>
    <View style={styles.actions}>
      <View style={styles.asides}>
        {undo}
        {aside(text.skip, state.skip)}
      </View>
      <Button label={state.unchanged ? text.keep : text.confirm} size="lg"
        disabled={state.score == null} onPress={state.confirm} />
    </View>
    {keyboardHint ? <Text style={[textRoles.meta, { color: palette.textMuted }]}>{keyboardHint}</Text> : null}
  </View>;
  const art = <View style={{ width: artWidth, aspectRatio: 2 / 3, borderRadius: 8, overflow: 'hidden' }}>
    <ArtworkImage key={row.id} src={row.image} title={row.title} loading="eager" style={StyleSheet.absoluteFill} palette={palette} />
  </View>;
  const score = <View style={[styles.editor, shortCompare && styles.compactGap]}>
    {scoreHeading ? <Text role="heading" aria-level={2} style={[textRoles.sectionTitle, { color: palette.text }]}>
      {comparing ? text.ratingSoFar : text.rating}
    </Text> : null}
    {comparing && scale.custom
      ? <NumberStepper label={text.rating} min={0} max={10} step={0.5} value={state.score ?? ''} palette={palette}
        onChange={next => state.change(setOverall(state.draft, next === '' ? null : next, scale))} />
      : <ScoreEditor renderStar={renderStar} state={state} palette={palette} text={text} compact={scorePane < 365} inline={inlineScore}
        valueLabel={scoreHeading ? undefined : text.ratingSoFar} />}
    {comparePair ? <ComparisonConfidence compare={compare} palette={palette} inline={inlineScore} /> : null}
    {actions}
  </View>;
  const references = <References state={state} palette={palette} Rail={Rail} newTab={newTab} onOpen={onOpen}
    separated={!split || pairedPanel} embedded={pairedPanel} itemWidth={pairedPanel && height < 720 ? 88 : REFERENCE_WIDTH} />;
  const comparison = comparing ? <RatingComparison state={state} text={text} palette={palette} facts={facts}
    size={size} compact={shortCompare} columnGap={PANE_GAP}
    aside={pairedPanel ? <View style={{ width: scorePane }}>
      <GroupSurface padded palette={palette} style={styles.stretchSurface}>{score}{references}</GroupSurface>
    </View> : null} /> : null;

  return <View style={[styles.root, shortCompare && styles.shortGap]} testID="rating-session" onLayout={event => setAvailable(event.nativeEvent.layout.width)}>
    {failed}
    <View style={styles.modeRow}>
      {back ? <View style={[styles.lead, { borderBottomColor: palette.border }]}>{back}</View> : null}
      <View style={styles.modes}>
        <Tabs label={text.mode} selected={state.mode} onSelect={state.chooseMode} palette={palette}
          items={[{ key: 'direct', label: text.direct }, { key: 'compare', label: text.compare }]} />
      </View>
      <View style={[styles.place, { borderBottomColor: palette.border }]}>
        <Text accessibilityLiveRegion="polite" style={[textRoles.label, { color: palette.textMuted }]}>
          {`${state.index + 1} of ${state.total}`}
        </Text>
      </View>
    </View>
    {pairedPanel ? <View style={styles.wideLayout}>{comparison}</View>
      : <View style={split ? [styles.wideLayout, styles.panes] : [styles.stacked, shortCompare && styles.shortGap]}>
      <View style={split ? styles.stage : undefined}>
        {comparing ? comparison
          : <View style={wide ? styles.wide : styles.narrow}>
            {art}
            <View style={beside ? styles.wideBody : styles.narrowHeading}>
              {heading}
              {beside ? <CriteriaColumns key={row.id} state={state} palette={palette} text={text} renderStar={renderStar}
                showActive={Boolean(keyboardHint)} facts={details} columns={columns} /> : null}
              {beside ? actions : null}
            </View>
          </View>}
      </View>
      <View style={[styles.ratingPane, split && { width: scorePane }]}>
        {split ? <GroupSurface padded palette={palette}>{score}</GroupSurface> : comparing || !scale.custom ? score : !beside ? <>
          <CriteriaRows key={row.id} state={state} palette={palette} text={text} renderWheel={renderWheel} renderStar={renderStar} />
          {actions}
        </> : null}
        {references}
      </View>
    </View>}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 20, minWidth: 0 },
  wideLayout: { width: '100%', maxWidth: 1160, alignSelf: 'center' },
  panes: { flexDirection: 'row', alignItems: 'flex-start', gap: PANE_GAP },
  stretchSurface: { flexGrow: 1 },
  stacked: { gap: 20, width: '100%', maxWidth: WIDE_BODY, alignSelf: 'center' },
  stage: { flex: 1, minWidth: 0 },
  ratingPane: { gap: 20, minWidth: 0 },
  bar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  modeRow: { flexDirection: 'row', alignItems: 'stretch' },
  modes: { flex: 1, minWidth: 0 },
  lead: { justifyContent: 'center', borderBottomWidth: 1 },
  // Carries the line under the tabs on to the edge.
  place: { justifyContent: 'center', paddingLeft: 12, borderBottomWidth: 1 },
  wide: { flexDirection: 'row', gap: 28, alignItems: 'flex-start' },
  wideBody: { flex: 1, minWidth: 0, maxWidth: WIDE_BODY, gap: 16 },
  narrow: { flexDirection: 'row', gap: 14, alignItems: 'flex-start' },
  narrowHeading: { flex: 1, minWidth: 0 },
  heading: { gap: 4, minWidth: 0 },
  editor: { gap: 12, minWidth: 0 },
  compactGap: { gap: 8 },
  shortGap: { gap: 14 },
  scoreEditor: { gap: 6 },
  scoreInline: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', columnGap: 12 },
  inlineStars: { flexShrink: 1, minWidth: 200 },
  criteria: { gap: 12 },
  criterionStars: { width: '100%', paddingBottom: 8 },
  columns: { gap: 14 },
  columnsWide: { flexDirection: 'row', alignItems: 'flex-start', gap: 28 },
  summary: { flex: 1, minWidth: 0, maxWidth: 260, gap: 14 },
  summaryStacked: { gap: 10 },
  result: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 16, minHeight: 40 },
  // Out by its own padding, so the names line up with the score above.
  parts: { gap: 2, marginLeft: -12, alignSelf: 'flex-start' },
  part: { flexDirection: 'row', alignItems: 'center', gap: 16, minHeight: 44, paddingHorizontal: 12, borderRadius: 8 },
  partName: { width: 110, fontSize: 16, lineHeight: 21, fontWeight: '600' },
  partValue: { minWidth: 28, fontSize: 16, lineHeight: 21, fontVariant: ['tabular-nums'] },
  footer: { gap: 12 },
  actions: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, minHeight: 44 },
  // Out by the buttons' own padding, so the first label lines up with the content above.
  asides: { flexDirection: 'row', alignItems: 'center', marginLeft: -12 },
  references: { minWidth: 0 },
  referenceDivider: { borderTopWidth: 1, paddingTop: 16 },
  failure: { flexDirection: 'row', alignItems: 'center', gap: 12, borderWidth: 1, borderRadius: 8, padding: 12 },
  failureText: { flex: 1 },
});
