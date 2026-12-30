import { uiCount, uiLabels, uiMessage, uiText } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { PageHeading, PageState } from '../pages/PageChrome';
import { ArtworkImage } from './ArtworkImage';
import { Button } from './Button';
import { GroupedRow, RowGroup } from './GroupedRows';
import { MediaCard } from './MediaCard';
import { NumberPickerRow, NumberStepper } from './NumberPickerRow';
import { Rail as SharedRail } from './Rail';
import { RatingComparison } from './RatingComparison';
import { RatingStars } from './RatingStars';
import { ratingCardModel } from './cardModels';
import { Tabs } from './controls/Navigation';
import { PageBack } from './PageBack';
import { useInlineNumbers } from './inlineNumbers';
import { CRITERION_PREFIX, criterionStep, formatResult, formatScore } from './ratingScaleModel';
import { COMPARE_GAP, COMPARE_MIDDLE, comparisonSize, draftScore, fromDisplay, scoreLabel, setCriterion, setOverall, toDisplay, usesStars } from './ratingSessionModel';

export const ratingSessionLabels = uiLabels({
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
  overall: 'Set it yourself',
  calculated: 'Use calculated',
  question: 'Which did you like more?',
  more: 'This one',
  less: 'That one',
  same: 'About the same',
  forget: "Don't remember",
});

const REFERENCE_WIDTH = 110;
const SIDE_BY_SIDE = 760;
const WIDE_BODY = 900;
const STAR = 28;
// Room for the facts and the overall score beside the parts.
const SUMMARY_WIDTH = 170;

function dayLabel(value) {
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(uiText('en-US'), { month: 'short', day: 'numeric', year: 'numeric' });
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
function ScoreEditor({ state, palette, text, renderStar, compact, centered, inline }) {
  const { scale } = state;
  const shown = toDisplay(state.score, scale);
  return <View style={inline ? styles.scoreInline : [styles.scoreEditor, centered && styles.scoreCentered]}>
    <Text accessibilityLiveRegion="polite" style={[styles.score, inline && styles.scoreSmall, { color: shown == null ? palette.textMuted : palette.text }]}>
      {shown == null ? text.notRated : `${scoreLabel(state.score, scale)} / ${scale.max}`}
    </Text>
    <View style={{ width: centered ? scale.max * 26 : inline ? scale.max * 22 : undefined, maxWidth: scale.max * 42 }}>
      <Stars renderStar={renderStar} criterion={{ min: 1, max: scale.max }} label={text.rating} value={shown} size={inline ? 22 : compact || centered ? 26 : 32} palette={palette}
        onSelect={value => state.change(setOverall(state.draft, fromDisplay(value, scale), scale))} />
    </View>
  </View>;
}

/** The rating being worked out, open to correction where the comparison happens. */
function CompareTarget({ state, palette, text, renderStar, between }) {
  const { scale, draft, score } = state;
  if (!scale.custom) {
    return <ScoreEditor state={state} palette={palette} text={text} renderStar={renderStar} centered={between} inline={!between} />;
  }
  return <View style={styles.scoreCentered}>
    <NumberStepper label={text.rating} min={0} max={10} step={0.5} value={score ?? ''} palette={palette}
      onChange={next => state.change(setOverall(draft, next === '' ? null : next, scale))} />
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
          : <Text accessibilityLiveRegion="polite" style={[styles.score, { color: score == null ? palette.textMuted : palette.text }]}>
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

function References({ state, palette, Rail, newTab, onOpen }) {
  const { similar, scale, score, row } = state;
  const near = scoreLabel(similar.score ?? score, scale);
  // One line stands in for the row while there is nothing to show, at the same height, so rating never moves the buttons.
  const note = score == null ? (state.mode === 'compare'
    ? uiText('Answer to see what else you rated around it.')
    : uiText('Pick a rating to see what else you rated around it.'))
    : similar.status === 'error' ? uiText('Your similar ratings could not load.')
      : similar.status === 'ready' && !similar.rows.length ? uiMessage('You have not rated anything else around %(value_1)s yet.', near) : null;
  return <View style={styles.references}>
    {similar.rows.length && !note ? <Rail title={uiMessage('You also rated around %(value_1)s', near)} items={similar.rows}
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
  const { width: viewport, height } = useWindowDimensions();
  const [available, setAvailable] = useState(0);
  const wide = (available || viewport) >= SIDE_BY_SIDE;
  const { row, scale } = state;
  const artWidth = wide ? 220 : 72;
  // Draws nothing on the Duo, whose rail shows Back; there the rail ends the session.
  const back = <PageBack label={text.back} compact palette={palette} onPress={state.end} />;
  const failed = state.failures.length ? <View accessibilityRole="alert" style={[styles.failure, { borderColor: palette.danger }]}>
    <Text style={[styles.copy, styles.failureText, { color: palette.text }]}>
      {state.failures.length === 1 ? uiMessage('Your rating for %(value_1)s was not saved.', [state.failures[0].row.title, state.failures[0].row.subtitle].filter(Boolean).join(', '))
        : uiCount('%(count)s rating was not saved.', '%(count)s ratings were not saved.', state.failures.length)}
    </Text>
    <Button label={uiText("Try again")} tone="surface" onPress={state.retry} />
  </View> : null;
  // Alternatives stay quiet so the one commit of the step stands alone at the trailing edge (C-ACTION.2).
  const aside = (label, onPress, disabled) => <Button label={label} tone="text-quiet" size="lg" paddingX={12} disabled={disabled} onPress={onPress} />;
  const undo = aside(text.undo, state.undo, !state.canUndo);

  if (!row) {
    const finished = [state.rated && uiCount('rated %(count)s title', 'rated %(count)s titles', state.rated),
      state.kept && uiCount('kept %(count)s rating', 'kept %(count)s ratings', state.kept),
      state.skipped && uiMessage('skipped %(value_1)s', state.skipped)].filter(Boolean).join(', ');
    return <View style={styles.root}>
      <View style={styles.bar}>{back}{state.canUndo ? undo : null}</View>
      {failed}
      <PageState state={state.status === 'done' ? 'empty' : state.status} palette={palette}
        labels={{ loading: uiText('Loading more titles…') }}
        empty={{ title: uiText('That is everything'), body: finished ? uiMessage('You %(value_1)s.', finished) : undefined, actionLabel: uiText('Back to Ratings') }}
        error={{ title: uiText('More titles could not load') }} onRetry={state.loadMore} onEmptyAction={state.end} />
    </View>;
  }

  const detail = [facts(row), row.consumed_at && uiMessage('Finished %(value_1)s', dayLabel(row.consumed_at)),
    row.score != null && (row.rated_at
      ? uiMessage('Rated %(value_1)s on %(value_2)s', scoreLabel(row.score, scale), dayLabel(row.rated_at))
      : uiMessage('Rated %(value_1)s', scoreLabel(row.score, scale)))].filter(Boolean);
  const beside = wide && Boolean(scale.custom);
  const room = Math.min((available || viewport) - artWidth - 28, WIDE_BODY);
  const columns = beside && scale.custom.criteria.length > 1 && room >= partsWidth(scale.custom.criteria) + SUMMARY_WIDTH + 28;
  // Beside the artwork every line counts, so stacked facts share one.
  const lines = beside && !columns ? [detail.join(' · ')] : detail;
  const details = <View>{lines.map(line => <Text key={line} style={[styles.copy, { color: palette.textMuted }]}>{line}</Text>)}</View>;
  const heading = <View style={styles.heading}>
    <PageHeading title={row.title} palette={palette} titleStyle={wide ? undefined : styles.compactTitle} />
    {row.subtitle ? <Text style={[styles.subtitle, { color: palette.textSecondary }]}>{row.subtitle}</Text> : null}
    {beside ? null : details}
  </View>;
  const comparing = state.mode === 'compare';
  const size = comparisonSize({ width: available || viewport - 32, height });
  const commit = <Button label={state.unchanged ? text.keep : text.confirm} size="lg"
    disabled={state.score == null} onPress={state.confirm} />;
  const actions = <View style={[styles.footer, comparing && size.wide && { width: size.poster * 2 + COMPARE_MIDDLE + COMPARE_GAP * 2, alignSelf: 'center' },
    // The row ends where the stars do.
    !comparing && wide && !scale.custom && styles.footerStars]}>
    <View style={styles.actions}>
      <View style={styles.asides}>
        {undo}
        {aside(text.skip, state.skip)}
      </View>
      {commit}
    </View>
    {keyboardHint ? <Text style={[styles.hint, comparing && styles.hintCentered, { color: palette.textMuted }]}>{keyboardHint}</Text> : null}
  </View>;
  const editor = <View style={styles.editor}>
    {!scale.custom ? <ScoreEditor renderStar={renderStar} state={state} palette={palette} text={text} compact={!wide} />
      : wide ? <CriteriaColumns key={row.id} state={state} palette={palette} text={text} renderStar={renderStar} showActive={Boolean(keyboardHint)}
        facts={details} columns={columns} />
        : <CriteriaRows key={row.id} state={state} palette={palette} text={text} renderWheel={renderWheel} renderStar={renderStar} />}
    {actions}
  </View>;
  const art = <View style={{ width: artWidth, aspectRatio: 2 / 3, borderRadius: 8, overflow: 'hidden' }}>
    <ArtworkImage key={row.id} src={row.image} title={row.title} loading="eager" style={StyleSheet.absoluteFill} palette={palette} />
  </View>;

  return <View style={styles.root} testID="rating-session" onLayout={event => setAvailable(event.nativeEvent.layout.width)}>
    {failed}
    <View style={styles.modeRow}>
      {back ? <View style={[styles.lead, { borderBottomColor: palette.border }]}>{back}</View> : null}
      <View style={styles.modes}>
        <Tabs label={text.mode} selected={state.mode} onSelect={state.chooseMode} palette={palette}
          items={[{ key: 'direct', label: text.direct }, { key: 'compare', label: text.compare }]} />
      </View>
      <View style={[styles.place, { borderBottomColor: palette.border }]}>
        <Text accessibilityLiveRegion="polite" style={[styles.copy, { color: palette.textMuted }]}>
          {uiMessage('%(value_1)s of %(value_2)s', state.index + 1, state.total)}
        </Text>
      </View>
    </View>
    {comparing ? <>
      <RatingComparison state={state} text={text} palette={palette} facts={facts} size={size}
        target={<CompareTarget state={state} palette={palette} text={text} renderStar={renderStar} between={size.wide} />} />
      {actions}
    </> : wide ? <View style={styles.wide}>{art}<View style={[styles.wideBody, beside ? styles.wideBeside : { maxWidth: 640 }]}>{heading}{editor}</View></View>
      : <><View style={styles.narrow}>{art}<View style={styles.narrowHeading}>{heading}</View></View>{editor}</>}
    <References state={state} palette={palette} Rail={Rail} newTab={newTab} onOpen={onOpen} />
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 20, minWidth: 0 },
  bar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  modeRow: { flexDirection: 'row', alignItems: 'stretch' },
  modes: { flex: 1, minWidth: 0 },
  lead: { justifyContent: 'center', borderBottomWidth: 1 },
  // Carries the line under the tabs on to the edge.
  place: { justifyContent: 'center', paddingLeft: 12, borderBottomWidth: 1 },
  wide: { flexDirection: 'row', gap: 28, alignItems: 'flex-start' },
  wideBody: { flex: 1, minWidth: 0, gap: 20 },
  wideBeside: { maxWidth: WIDE_BODY, gap: 10 },
  narrow: { flexDirection: 'row', gap: 14, alignItems: 'flex-start' },
  narrowHeading: { flex: 1, minWidth: 0 },
  heading: { gap: 4, minWidth: 0 },
  compactTitle: { fontSize: 22, lineHeight: 28 },
  subtitle: { fontSize: 16, lineHeight: 22, fontWeight: '600' },
  copy: { fontSize: 14, lineHeight: 20 },
  hint: { fontSize: 12, lineHeight: 17 },
  editor: { gap: 16, minWidth: 0 },
  scoreEditor: { gap: 12 },
  scoreCentered: { alignSelf: 'center', alignItems: 'center' },
  // Phones: the score and its stars share one line under the confidence bar.
  scoreInline: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8 },
  score: { fontSize: 28, lineHeight: 34, fontWeight: '700' },
  scoreSmall: { fontSize: 20, lineHeight: 26 },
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
  footerStars: { maxWidth: 420 },
  actions: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8, minHeight: 44 },
  // Out by the buttons' own padding, so the first label lines up with the content above.
  asides: { flexDirection: 'row', alignItems: 'center', marginLeft: -12 },
  hintCentered: { textAlign: 'center' },
  references: { minHeight: 250 },
  failure: { flexDirection: 'row', alignItems: 'center', gap: 12, borderWidth: 1, borderRadius: 8, padding: 12 },
  failureText: { flex: 1 },
});
