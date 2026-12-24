import React, { useCallback, useEffect, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { ArtworkImage } from '../ui/ArtworkImage';
import { Button } from '../ui/Button';
import { ExpandableRow, GroupBody, GroupNote, GroupedRow, GroupedSelectRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { Icon } from '../ui/Icon';
import { IconButton } from '../ui/IconButton';
import { PageBack } from '../ui/PageBack';
import { ProgressBar } from '../ui/ProgressBar';
import { Spinner } from '../ui/Spinner';
import { ToggleChip } from '../ui/ToggleChip';
import { actionIcons } from '../ui/actionIcons';
import { episodeChoices, matchValues, syncSelection } from './trackerSyncCore';

// Two-way sync with a tracker that keeps its own list (MyAnimeList): review a full
// sync, follow it, and match episodes the tracker files differently. The server
// describes it and `request(step, { values, query })` carries it: values post,
// query reads. Web and native draw the same rows; only the transport differs.
const PAGE = 50;
const POLL_MS = 1500;
const RETRY_MS = 5000;
const PREVIEW_LIMIT_MS = 900000;

const fill = (text, values) => String(text || '').replace(/\{(\w+)\}/g, (match, key) => values[key] ?? match);

export function TrackerSyncView({ model, request, settings, onConnect, onOpenTitle, palette }) {
  const { labels, reportOnly } = model;
  const [report, setReport] = useState(model.report);
  const [issues, setIssues] = useState(model.report?.mapping_issues || []);
  const [manual, setManual] = useState(model.manual);
  const [ignored, setIgnored] = useState(model.ignored);
  const [step, setStep] = useState(null);
  const [progress, setProgress] = useState(null);
  const [changes, setChanges] = useState([]);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const alive = useRef(true);
  const run = useRef(0);
  const call = useRef(request);
  call.current = request;

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; run.current += 1; };
  }, []);

  // A refetched page brings the server's newer lists (native reloads after each save).
  useEffect(() => {
    setReport(model.report);
    setIssues(model.report?.mapping_issues || []);
    setManual(model.manual);
    setIgnored(model.ignored);
  }, [model]);

  const active = Boolean(report?.is_active);
  useEffect(() => {
    if (!active) return undefined;
    let timer;
    let stopped = false;
    const poll = async delay => {
      timer = setTimeout(async () => {
        try {
          const next = await call.current('status', {});
          if (stopped) return;
          setReport(next);
          setIssues(next.mapping_issues || []);
          if (next.is_active) poll(POLL_MS);
        } catch { if (!stopped) poll(RETRY_MS); }
      }, delay);
    };
    poll(POLL_MS);
    return () => { stopped = true; clearTimeout(timer); };
  }, [active]);

  const ask = useCallback(async (name, payload, key = name) => {
    setBusy(key);
    setError('');
    setNotice('');
    try { return await call.current(name, payload); } catch (reason) {
      if (alive.current) setError(reason?.message || labels.failedRequest);
      return null;
    } finally { if (alive.current) setBusy(''); }
  }, [labels.failedRequest]);

  // The comparison runs in the background: queue it, then read its token until it answers.
  const compare = useCallback(async () => {
    const mine = ++run.current;
    const current = () => alive.current && run.current === mine;
    const started = Date.now();
    setError('');
    setNotice('');
    setProgress({ percent: 0, message: labels.checking });
    try {
      let reply = await call.current('preview', { values: {} });
      const { token } = reply;
      while (reply.pending) {
        await new Promise(resolve => { setTimeout(resolve, POLL_MS); });
        if (!current()) return null;
        if (Date.now() - started > PREVIEW_LIMIT_MS) throw new Error(labels.slow);
        reply = await call.current('preview', { query: { token } });
        if (!current()) return null;
        if (reply.pending) setProgress({ percent: reply.progress || 0, message: reply.message || labels.checking });
      }
      if (!current()) return null;
      setIssues(reply.mapping_issues || []);
      setChanges(reply.changes || []);
      return reply;
    } catch (reason) {
      if (current()) setError(reason?.message || labels.failedRequest);
      return null;
    } finally { if (current()) setProgress(null); }
  }, [labels]);

  const close = () => {
    run.current += 1;
    setProgress(null);
    setError('');
    setStep(null);
  };
  function review() {
    setChanges([]);
    setStep({ kind: 'review' });
    compare();
  }

  async function start(name, values) {
    const reply = await ask(name, { values });
    if (!reply) return;
    setStep(null);
    setNotice(labels.queued);
    try {
      const next = await call.current('status', {});
      if (alive.current) setReport(next);
    } catch { /* the next visit reads it */ }
  }

  async function ignore(entry) {
    if (!await ask('ignore', { values: { item_id: entry.item_id, ignored: 'true' } }, `ignore-${entry.item_id}`)) return;
    setIssues(rows => rows.filter(row => row.item_id !== entry.item_id));
    setIgnored(rows => [...rows, { item_id: entry.item_id, title: entry.title }]);
  }
  async function restore(entry) {
    if (!await ask('ignore', { values: { item_id: entry.item_id, ignored: 'false' } }, `ignore-${entry.item_id}`)) return;
    setIgnored(rows => rows.filter(row => row.item_id !== entry.item_id));
    if (model.canSync) await compare();
  }
  async function revert(entry) {
    if (!await ask('revert', { values: { reference_id: entry.reference_ids } }, `revert-${entry.key}`)) return;
    setManual(rows => rows.filter(row => row.key !== entry.key));
    if (model.canSync) await compare();
  }

  const failure = error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null;
  const working = progress ? <View style={styles.progress} accessibilityLiveRegion="polite">
    <ProgressBar percent={progress.percent} label={progress.message} palette={{ fill: palette.accent }} />
    <GroupNote palette={palette}>{progress.message}</GroupNote>
  </View> : null;

  if (step?.kind === 'review') return <View style={styles.stack} testID="tracker-review">
    <PageBack label={labels.back} palette={palette} onPress={close} />
    {working || (error && !changes.length ? <>
      {failure}
      <Button label={labels.retryCheck} tone="surface" width="full" onPress={compare} />
    </> : <Review changes={changes} model={model} palette={palette} busy={busy === 'sync'} failure={failure}
      onOpenTitle={onOpenTitle} onConfirm={values => start('sync', values)} />)}
  </View>;

  if (step?.kind === 'match') return <View style={styles.stack} testID="tracker-match">
    <PageBack label={labels.back} palette={palette} onPress={close} />
    <Match key={`${step.entry.item_id}-${step.season.season}-${step.episode}`} step={step} model={model} palette={palette}
      request={(...args) => call.current(...args)}
      onSaved={reply => {
        setManual(rows => reply.manual_mappings || rows);
        close();
        if (model.canSync) compare();
      }} />
  </View>;

  const last = <LastSync report={report} model={model} palette={palette} />;
  if (reportOnly) return <View style={styles.stack} testID="tracker-sync">{last}</View>;
  if (!model.connected) return <View style={styles.stack} testID="tracker-sync">
    <GroupNote palette={palette}>{labels.connect}</GroupNote>
    <Button label={labels.openConnection} width="full" onPress={onConnect} />
  </View>;

  return <View style={styles.stack} testID="tracker-sync">
    {model.error ? <GroupNote tone="danger" palette={palette}>{model.error}</GroupNote> : null}
    {last}
    {notice ? <GroupNote tone="success" palette={palette}>{notice}</GroupNote> : null}
    {failure}
    <View style={styles.actions}>
      <Button label={labels.review} width="full" disabled={!model.canSync || active || Boolean(busy) || Boolean(progress)} onPress={review} />
      {!active && report?.retryable ? <Button label={labels.retry} tone="surface" width="full" busy={busy === 'retry'}
        disabled={!model.canSync || Boolean(busy)} onPress={() => start('retry', {})} /> : null}
      <GroupNote palette={palette}>{model.canSync ? labels.reviewHelp : labels.off}</GroupNote>
    </View>
    {working}
    <RowGroup title={labels.issues} palette={palette} testID="tracker-issues">
      {issues.length ? issues.map((entry, index) => <Issue key={entry.item_id ?? `row-${index}`} entry={entry} labels={labels} palette={palette}
        busy={busy === `ignore-${entry.item_id}`} onIgnore={() => ignore(entry)}
        onMatch={(season, episode) => { setError(''); setStep({ kind: 'match', entry, season, episode }); }} />)
        : <GroupedRow key="none" label={labels.noIssues} palette={palette} />}
    </RowGroup>
    <RowGroup title={labels.manual} palette={palette} testID="tracker-manual">
      {manual.length ? manual.map(entry => <GroupedRow key={entry.key} label={entry.title} palette={palette} wrap
        detail={fill(labels.manualDetail, { season: entry.season, episodes: entry.episodes.join(', '), malId: entry.mal_id, malEpisodes: entry.mal_episodes.join(', ') })}>
        <Button label={labels.revert} accessibilityLabel={`${labels.revert}, ${entry.title}`} tone="surface" size="base"
          busy={busy === `revert-${entry.key}`} onPress={() => revert(entry)} />
      </GroupedRow>) : <GroupedRow key="none" label={labels.noManual} palette={palette} />}
    </RowGroup>
    <RowGroup title={labels.ignored} palette={palette} testID="tracker-ignored">
      {ignored.length ? ignored.map(entry => <GroupedRow key={entry.item_id} label={entry.title} palette={palette}>
        <Button label={labels.restore} accessibilityLabel={`${labels.restore}, ${entry.title}`} tone="surface" size="base"
          busy={busy === `ignore-${entry.item_id}`} onPress={() => restore(entry)} />
      </GroupedRow>) : <GroupedRow key="none" label={labels.noIgnored} palette={palette} />}
    </RowGroup>
    {settings}
  </View>;
}

function LastSync({ report, model, palette }) {
  const { labels } = model;
  const [open, setOpen] = useState('');
  const [shown, setShown] = useState(PAGE);
  if (!report || report.status === 'idle') return <RowGroup title={labels.title} palette={palette}>
    <GroupedRow key="never" label={labels.never} palette={palette} />
  </RowGroup>;
  const results = report.results || [];
  const section = (outcome, label, count, tone) => {
    const rows = results.filter(row => row.outcome === outcome);
    const expanded = open === outcome;
    return [
      <GroupedRow key={outcome} label={label} tone={count ? tone : undefined} palette={palette}
        expanded={rows.length ? expanded : undefined}
        onPress={rows.length ? () => { setOpen(expanded ? '' : outcome); setShown(PAGE); } : undefined}>
        <View style={styles.trailing}>
          <Text style={[styles.count, { color: palette.textSecondary }]}>{String(count)}</Text>
          {rows.length ? <View style={expanded ? styles.open : undefined}><Icon spec={actionIcons.chevronDown} size={16} color={palette.textMuted} /></View> : null}
        </View>
      </GroupedRow>,
      ...(expanded ? rows.slice(0, shown).map((row, index) => <GroupBody key={`${outcome}-${index}`} style={styles.result}>
        <Text style={[styles.title, { color: palette.text }]}>{row.title}</Text>
        {row.reason ? <Text style={[styles.note, { color: tone ? palette.danger : palette.textMuted }]}>{row.reason}</Text> : null}
      </GroupBody>) : []),
      expanded && rows.length > shown ? <GroupedRow key={`${outcome}-more`} label={labels.showMore} tone="accent" palette={palette}
        value={String(rows.length - shown)} onPress={() => setShown(shown + PAGE)} /> : null,
    ];
  };
  return <RowGroup title={labels.title} palette={palette} testID="tracker-last">
    <GroupedRow key="status" label={labels.status} value={report.status_label} palette={palette} />
    {report.is_active ? <GroupBody key="progress">
      <ProgressBar percent={report.total ? report.processed / report.total * 100 : 0} label={labels.status} palette={{ fill: palette.accent }} />
      <Text accessibilityLiveRegion="polite" style={[styles.note, { color: palette.textMuted }]}>{report.total
        ? fill(labels.progress, { current: report.processed, total: report.total }) : labels.preparing}</Text>
    </GroupBody> : null}
    {section('succeeded', labels.sent, report.succeeded)}
    {section('failed', labels.failed, report.failed, 'danger')}
  </RowGroup>;
}

function Issue({ entry, labels, palette, busy, onIgnore, onMatch }) {
  return <ExpandableRow label={entry.title} palette={palette}
    action={<Button label={labels.ignore} accessibilityLabel={`${labels.ignore}, ${entry.title}`} tone="surface" size="base"
      busy={busy} onPress={onIgnore} />}>
    <Text key="reason" style={[styles.note, { color: palette.textMuted }]}>{entry.reason}</Text>
    {(entry.seasons || []).map(season => <View key={season.season} style={styles.season}>
      <Text style={[styles.note, { color: palette.text }]}>{fill(labels.season, { season: season.season })}</Text>
      <View style={styles.wrap}>
        {season.all_unmapped ? <Button label={labels.wholeSeason} size="base" onPress={() => onMatch(season, null)} /> : null}
        {season.episodes.map(episode => <Button key={episode} label={fill(labels.episode, { episode })} tone="surface" size="base"
          onPress={() => onMatch(season, episode)} />)}
      </View>
    </View>)}
  </ExpandableRow>;
}

function Review({ changes, model, palette, busy, failure, onOpenTitle, onConfirm }) {
  const { labels } = model;
  const [ticked, setTicked] = useState(() => new Set(changes.map(entry => entry.key)));
  const [pulled, setPulled] = useState(new Set());
  const [shown, setShown] = useState(PAGE);
  const flip = (set, key, on) => { const next = new Set(set); if (on) next.add(key); else next.delete(key); return next; };
  if (!changes.length) return <GroupNote palette={palette}>{labels.nothing}</GroupNote>;
  const value = item => (item === null || item === undefined || item === '' ? labels.notSet : String(item).replaceAll('_', ' '));
  const groups = [['floppy', labels.pull], ['mal', labels.push]].map(([target, title]) => ({
    target, title, rows: changes.filter(entry => entry.changes.some(change => change.target === target)),
  })).filter(group => group.rows.length);
  const count = changes.filter(entry => ticked.has(entry.key)).length;
  return <>
    <View style={styles.wrap}>
      <Button label={count === changes.length ? labels.selectNone : labels.selectAll} tone="surface" size="base"
        onPress={() => setTicked(new Set(count === changes.length ? [] : changes.map(entry => entry.key)))} />
    </View>
    {groups.map(group => <RowGroup key={group.target} title={`${group.title} (${group.rows.length})`} palette={palette}>
      {group.rows.slice(0, shown).map(entry => <GroupBody key={entry.key}>
        <View style={styles.entry}>
          <View style={styles.grow}>
            <ToggleChip checkbox label={entry.title} palette={palette} value={ticked.has(entry.key)}
              help={[
                group.target === 'mal' && entry.not_on_list ? labels.notOnList : '',
                ...entry.changes.filter(change => change.target === group.target)
                  .map(change => `${change.field}: ${value(change.from)} \u2192 ${value(change.to)}`),
              ].filter(Boolean).join('\n')}
              onChange={on => setTicked(set => flip(set, entry.key, on))} />
          </View>
          {entry.url && onOpenTitle ? <IconButton icon={actionIcons.externalLink} size={44} iconSize={18} palette={palette}
            label={fill(labels.openTitle, { title: entry.title })} onPress={() => onOpenTitle(entry.url)} /> : null}
        </View>
        {group.target === 'mal' && !entry.not_on_list ? <View style={styles.pull}>
          <ToggleChip checkbox label={labels.pullInstead} palette={palette} disabled={!ticked.has(entry.key)}
            value={pulled.has(entry.key)} onChange={on => setPulled(set => flip(set, entry.key, on))} />
        </View> : null}
      </GroupBody>)}
      {group.rows.length > shown ? <GroupedRow key="more" label={labels.showMore} tone="accent" palette={palette}
        value={String(group.rows.length - shown)} onPress={() => setShown(shown + PAGE)} /> : null}
    </RowGroup>)}
    {failure}
    <Button label={count === 1 ? labels.confirmOne : fill(labels.confirm, { count })} width="full" size="lg" busy={busy}
      disabled={!count || busy} onPress={() => onConfirm(syncSelection(changes, ticked, pulled))} />
  </>;
}

function Match({ step, model, palette, request, onSaved }) {
  const { labels } = model;
  const { entry, season, episode } = step;
  const whole = episode === null;
  const [query, setQuery] = useState(entry.title);
  const [results, setResults] = useState(null);
  const [chosen, setChosen] = useState(null);
  const [choices, setChoices] = useState(null);
  const [first, setFirst] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const latest = useRef(0);
  useEffect(() => () => { latest.current += 1; }, []);

  // The last request wins, so a slow search never replaces a newer choice.
  async function ask(name, payload, done) {
    const mine = ++latest.current;
    setBusy(name);
    setError('');
    try {
      const reply = await request(name, payload);
      if (latest.current === mine) done(reply);
    } catch (reason) {
      if (latest.current === mine) setError(reason?.message || labels.failedRequest);
    } finally { if (latest.current === mine) setBusy(''); }
  }
  const search = () => ask('search', { query: { q: query.trim() } }, reply => setResults(reply.results || []));
  function choose(result) {
    setChosen(result);
    setChoices(null);
    setFirst('');
    ask('episodes', { query: { mal_id: result.media_id } }, reply => {
      const options = episodeChoices(reply.episodes || [], whole ? season.episodes : null);
      setChoices(options);
      setFirst(options.length ? String(options[0]) : '');
    });
  }
  const where = fill(whole ? labels.matchSeason : labels.matchEpisode, { title: entry.title, season: season.season, episode });
  const failure = error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null;

  if (chosen) return <>
    <RowGroup title={labels.matchTitle} intro={where} palette={palette}>
      <Result key="chosen" result={chosen} palette={palette}
        onPress={busy === 'save' ? undefined : () => { latest.current += 1; setBusy(''); setError(''); setChosen(null); }} />
      {choices?.length ? <GroupedSelectRow key="episode" label={whole ? labels.firstEpisode : labels.malEpisode} palette={palette}
        value={first} options={choices.map(number => ({ value: String(number), label: fill(labels.episode, { episode: number }) }))}
        onChange={event => setFirst(event.target.value)} /> : null}
    </RowGroup>
    {choices && !choices.length ? <GroupNote palette={palette}>{labels.noEpisodes}</GroupNote> : null}
    {whole && choices?.length ? <GroupNote palette={palette}>{labels.sequential}</GroupNote> : null}
    {busy === 'episodes' ? <Spinner size={16} color={palette.textMuted} /> : null}
    {failure}
    <Button label={labels.save} width="full" size="lg" busy={busy === 'save'} disabled={!first || Boolean(busy)}
      onPress={() => ask('save', { values: matchValues(step, chosen, first) }, onSaved)} />
  </>;

  return <>
    <RowGroup title={labels.matchTitle} intro={where} palette={palette}>
      <GroupedTextRow key="query" label={labels.searchLabel} value={query} onChangeText={setQuery} palette={palette} />
    </RowGroup>
    <Button label={labels.search} width="full" busy={busy === 'search'} disabled={query.trim().length < 3 || busy === 'search'} onPress={search} />
    {failure}
    {results ? <RowGroup palette={palette} testID="tracker-results">
      {results.length ? results.map(result => <Result key={result.media_id} result={result} palette={palette} onPress={() => choose(result)} />)
        : <GroupedRow key="none" label={labels.noResults} palette={palette} />}
    </RowGroup> : null}
  </>;
}

function Result({ result, palette, onPress }) {
  return <View style={styles.entry}>
    {result.image ? <ArtworkImage src={result.image} title={result.title} palette={palette} style={styles.artwork} /> : null}
    <View style={styles.grow}>
      <GroupedRow label={result.title} detail={[result.year, `MAL ${result.media_id}`].filter(Boolean).join(' \u00b7 ')}
        palette={palette} chevron={Boolean(onPress)} onPress={onPress} />
    </View>
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 20, width: '100%', maxWidth: 720, minWidth: 0 },
  actions: { gap: 8 },
  progress: { gap: 8 },
  note: { fontSize: 13, lineHeight: 18 },
  trailing: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  count: { fontSize: 15 },
  open: { transform: [{ rotate: '180deg' }] },
  title: { fontSize: 14, lineHeight: 20 },
  result: { paddingVertical: 10, gap: 2 },
  season: { gap: 8, paddingVertical: 10 },
  wrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  entry: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  grow: { flex: 1, minWidth: 0 },
  pull: { paddingLeft: 28 },
  artwork: { width: 36, height: 52, borderRadius: 4 },
});
