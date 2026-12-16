import React, { useCallback, useEffect, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { Button } from '../ui/Button';
import { GroupedRow, GroupedSelectRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { Spinner } from '../ui/Spinner';
import { ToggleChip } from '../ui/ToggleChip';

// The review-then-send flow on any provider's Sync tab: choose who to send to,
// review what would change, confirm, follow progress. The server describes it
// (copy and URLs) and `request(step, values)` carries it, so a new provider
// needs no interface of its own and web and native draw the same rows.
const PAGE = 50;
const POLL_MS = 2000;

const fill = (text, values) => String(text || '').replace(/\{(\w+)\}/g, (match, key) => values[key] ?? match);
const writable = plan => new Set(plan.writes.filter(write => !write.warning).map(write => write.id));

export function ProviderSendView({ send, request, palette, buttonPalette }) {
  const labels = send.labels;
  const rows = { ...palette, surface: palette.surface ?? palette.background };
  const [stage, setStage] = useState('loading');
  const [targets, setTargets] = useState({ users: [], servers: [] });
  const [form, setForm] = useState({ user: '', server: '', pin: '' });
  const [plan, setPlan] = useState(null);
  const [ticked, setTicked] = useState(new Set());
  const [shown, setShown] = useState(PAGE);
  const [status, setStatus] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [round, setRound] = useState(0);
  const alive = useRef(true);
  const call = useRef(request);
  call.current = request;

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  // One request at a time; a refusal or a failure shows beside the button that made it.
  const ask = useCallback(async (step, values) => {
    setBusy(true);
    setError('');
    try {
      const reply = await call.current(step, values);
      if (!alive.current) return null;
      if (reply?.error || reply?.detail) {
        setError(reply.error || reply.detail);
        return null;
      }
      return reply;
    } catch (reason) {
      if (alive.current) setError(reason?.message || labels.failed);
      return null;
    } finally {
      if (alive.current) setBusy(false);
    }
  }, [labels.failed]);

  // A send carries on after the page is left, so pick it back up before offering a new one.
  useEffect(() => {
    let active = true;
    (async () => {
      setStage('loading');
      let running = null;
      try { running = await call.current('status'); } catch { /* the targets call reports failures */ }
      if (!active) return;
      if (running?.done === false) {
        setStatus(running);
        setStage('sending');
        return;
      }
      const reply = await ask('targets');
      if (!active) return;
      if (reply) {
        setTargets(reply);
        setForm(current => ({
          ...current,
          user: current.user || reply.users[0]?.value || '',
          server: current.server || reply.servers[0]?.value || '',
        }));
      }
      setStage('setup');
    })();
    return () => { active = false; };
  }, [ask, round]);

  useEffect(() => {
    if (stage !== 'sending') return undefined;
    const timer = setTimeout(async () => {
      try {
        const reply = await call.current('status');
        if (!alive.current) return;
        if (reply?.error && reply.done === undefined) {
          setError(reply.error);
          setStage('setup');
          return;
        }
        setStatus(reply);
        if (reply?.done) setStage('done');
      } catch {
        if (alive.current) setStatus(current => ({ ...current }));
      }
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [stage, status]);

  const user = targets.users.find(item => item.value === form.user);
  const posted = () => ({ user_uuid: form.user, machine_identifier: form.server, ...(form.pin ? { pin: form.pin } : {}) });

  async function review() {
    const reply = await ask('preview', posted());
    if (!reply) return;
    setPlan(reply);
    setTicked(writable(reply));
    setShown(PAGE);
    setStage('review');
  }

  async function start() {
    setConfirming(false);
    const reply = await ask('send', {
      ...posted(),
      // The previewed user and server, never pickers changed since.
      user_uuid: plan.target.uuid,
      machine_identifier: plan.server.id,
      writes: [...ticked].join(','),
    });
    if (!reply) return;
    setStatus(reply);
    setStage(reply.done ? 'done' : 'sending');
  }

  function restart() {
    setPlan(null);
    setStatus(null);
    setError('');
    setRound(value => value + 1);
  }

  const note = text => <Text style={[styles.note, { color: palette.textMuted }]}>{text}</Text>;
  const failure = error ? <Text accessibilityRole="alert" accessibilityLiveRegion="polite"
    style={[styles.note, { color: palette.danger }]}>{error}</Text> : null;
  const waiting = text => <View style={styles.waiting} accessibilityLiveRegion="polite">
    <Spinner size={16} color={palette.textMuted} />
    <Text style={[styles.note, styles.grow, { color: palette.textMuted }]}>{text}</Text>
  </View>;
  const action = props => <Button width="full" size="lg" palette={buttonPalette} {...props} />;
  const quiet = (label, onPress) => <Button tone="surface" label={label} palette={buttonPalette} onPress={onPress} />;

  let body;
  if (stage === 'loading') body = waiting(labels.loading);
  else if (stage === 'setup') {
    const empty = !targets.users.length || !targets.servers.length;
    body = empty ? <>
      {failure || note(labels.noTargets)}
      {quiet(labels.retry, restart)}
    </> : <>
      <RowGroup title={labels.title} palette={rows}>
        <GroupedSelectRow key="user" label={labels.user} palette={rows} value={form.user}
          options={targets.users.map(item => ({ value: item.value, label: item.owner ? `${item.label} (${labels.you})` : item.label }))}
          onChange={event => setForm({ ...form, user: event.target.value, pin: '' })} />
        <GroupedSelectRow key="server" label={labels.server} palette={rows} value={form.server}
          options={targets.servers}
          onChange={event => setForm({ ...form, server: event.target.value })} />
        {user?.pinRequired ? <GroupedTextRow key="pin" label={labels.pin} palette={rows} value={form.pin}
          keyboardType="number-pad" maxLength={4} onChangeText={pin => setForm({ ...form, pin })} /> : null}
      </RowGroup>
      {user?.pinRequired ? note(labels.pinHelp) : null}
      {note(labels.footer)}
      {busy ? waiting(labels.checking) : failure}
      {action({ label: labels.review, busy, disabled: Boolean(user?.pinRequired) && !form.pin, onPress: review })}
    </>;
  } else if (stage === 'review') {
    const count = ticked.size;
    body = <>
      <RowGroup title={`${plan.target.title} · ${plan.server.name}`} palette={rows}>
        <GroupedRow key="mark" label={labels.toMark} value={String(plan.writes.length)} palette={rows} />
        <GroupedRow key="already" label={labels.already} value={String(plan.alreadyWatched)} palette={rows} />
        {plan.ignored ? <GroupedRow key="ignored" label={labels.ignored} value={String(plan.ignored)} palette={rows} /> : null}
        {plan.failedLibraries.length ? <GroupedRow key="unread" multiline tone="danger" label={labels.unread}
          value={plan.failedLibraries.join(', ')} palette={rows} /> : null}
      </RowGroup>
      {plan.writes.length ? <>
        <RowGroup title={labels.items} palette={rows}>
          <View key="bulk" style={styles.bulk}>
            {quiet(labels.selectAll, () => setTicked(new Set(plan.writes.map(write => write.id))))}
            {quiet(labels.selectNone, () => setTicked(new Set()))}
          </View>
          {plan.writes.slice(0, shown).map(write => <View key={write.id} style={styles.item}>
            <ToggleChip checkbox label={write.title} palette={rows} value={ticked.has(write.id)}
              help={write.warning ? `${write.warning}. ${labels.floppyTitle}: ${write.floppyTitle}` : write.library}
              onChange={on => setTicked(current => {
                const next = new Set(current);
                if (on) next.add(write.id); else next.delete(write.id);
                return next;
              })} />
          </View>)}
          {plan.writes.length > shown ? <GroupedRow key="more" label={labels.showMore} tone="accent"
            value={String(plan.writes.length - shown)} palette={rows} onPress={() => setShown(shown + PAGE)} /> : null}
        </RowGroup>
        {note(labels.watchDate)}
      </> : note(labels.nothing)}
      <Disclosure label={labels.leftAlone} items={plan.notMatched} palette={rows} />
      {failure}
      {plan.writes.length ? action({
        label: fill(labels.send, { count }), busy, disabled: !count, onPress: () => setConfirming(true),
      }) : null}
      {quiet(labels.back, () => setStage('setup'))}
      <ConfirmDialog visible={confirming} systemAlert title={labels.confirmTitle}
        message={fill(labels.confirm, { count, user: plan.target.title })}
        confirmLabel={labels.confirmAction} cancelLabel={labels.cancel}
        palette={rows} buttonPalette={buttonPalette}
        onCancel={() => setConfirming(false)} onConfirm={start} />
    </>;
  } else if (stage === 'sending') {
    body = <>
      {waiting(fill(labels.sending, { current: status?.current ?? 0, total: status?.total ?? 0 }))}
      {note(labels.leaveHelp)}
    </>;
  } else {
    const result = status?.result;
    body = <>
      {status?.error ? <Text accessibilityRole="alert" style={[styles.note, { color: palette.danger }]}>{status.error}</Text> : null}
      {result?.stopped ? <Text accessibilityRole="alert" style={[styles.note, { color: palette.danger }]}>{result.stopped}</Text> : null}
      {result ? <>
        <RowGroup title={status.user_title} palette={rows}>
          <GroupedRow key="sent" label={labels.marked} value={String(result.sent.length)} palette={rows} />
          {result.skipped.length ? <GroupedRow key="skipped" label={labels.notSent} value={String(result.skipped.length)} palette={rows} /> : null}
          {result.stale ? <GroupedRow key="stale" label={labels.stale} value={String(result.stale)} palette={rows} /> : null}
          {result.failedLibraries.length ? <GroupedRow key="unread" multiline tone="danger" label={labels.unread}
            value={result.failedLibraries.join(', ')} palette={rows} /> : null}
        </RowGroup>
        <Disclosure label={labels.notSent} items={result.skipped} palette={rows} />
        <Disclosure label={labels.marked} items={result.sent.map(title => ({ title }))} palette={rows} />
      </> : null}
      {action({ label: labels.again, onPress: restart })}
    </>;
  }

  return <View style={styles.stack} testID="provider-send">{body}</View>;
}

/** A closed group of titles, with the reason under each; nothing when empty. */
function Disclosure({ label, items, palette }) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(PAGE);
  if (!items?.length) return null;
  return <RowGroup palette={palette}>
    <GroupedRow key="head" label={label} value={String(items.length)} expanded={open} palette={palette}
      onPress={() => setOpen(!open)} />
    {open ? items.slice(0, shown).map((item, index) => <View key={index} style={styles.item}>
      <Text style={[styles.title, { color: palette.text }]}>{item.title}</Text>
      {item.reason ? <Text style={[styles.note, { color: palette.textMuted }]}>{item.reason}</Text> : null}
    </View>) : null}
    {open && items.length > shown ? <GroupedRow key="more" label="+" tone="accent" accessibilityLabel={label}
      value={String(items.length - shown)} palette={palette} onPress={() => setShown(shown + PAGE)} /> : null}
  </RowGroup>;
}

const styles = StyleSheet.create({
  stack: { gap: 16, width: '100%', maxWidth: 720, minWidth: 0 },
  note: { fontSize: 13, lineHeight: 18 },
  grow: { flex: 1 },
  waiting: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  bulk: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, paddingVertical: 8 },
  item: { minHeight: 44, justifyContent: 'center', paddingVertical: 8, flexDirection: 'column' },
  title: { fontSize: 14, lineHeight: 20 },
});
