// Run independent reads together; one unavailable optional source must not
// prevent the rest of the header from appearing.
// `onPart` receives each answer as soon as it is usable: `scores`, `progress`,
// and `actions` (tracking with its check-in choices, which belong together).
export async function loadDetailHeader(identity, loaders, noTracking, timeoutMs = 5000, onPart) {
  const read = async (loader, fallback) => {
    let timer;
    try {
      return await Promise.race([
        Promise.resolve().then(() => loader(identity)).catch(() => fallback),
        new Promise(resolve => { timer = setTimeout(() => resolve(fallback), timeoutMs); }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  };
  const part = (name, pending) => pending.then(value => { onPart?.(name, value); return value; });
  const tracking = read(loaders.tracking, { ...noTracking, unavailable: true });
  const progress = part('progress', read(loaders.progress, null));
  const scores = part('scores', read(loaders.scores, { chips: [], graphs: {}, gameLengths: null }));
  const actions = part('actions', Promise.all([tracking, read(loaders.checkin, null)])
    .then(([state, checkin]) => ({ tracking: state, checkin: state.tracked ? checkin?.actions || [] : [] })));
  const [header, progressCard, scoreRows] = await Promise.all([actions, progress, scores]);
  return { ...header, progress: progressCard, scores: scoreRows };
}

export function episodeTrackingForDetail(model, physicalTracker) {
  const count = model?.floppy?.watch_count;
  if (model?.floppy?.floppy_kind !== 'episode' || !Number.isInteger(count)) return physicalTracker;
  const entries = model.trackingEntries?.entries || [];
  const latest = entries[0];
  return {
    ...physicalTracker,
    plays: count,
    noteTarget: latest ? { id: latest.id, identity: latest.identity, text: latest.notes } : null,
    history: entries.map(entry => ({
      id: entry.id,
      identity: entry.identity,
      editable: entry.editable,
      title: entry.statusLabel || 'Play',
      date: entry.finishedLabel || entry.startedLabel,
      detail: [entry.progressLabel && `Progress ${entry.progressLabel}`, entry.scoreLabel && `Score ${entry.scoreLabel}`].filter(Boolean).join(' · '),
    })),
    notes: entries.filter(entry => entry.notes.trim()).map(entry => ({
      id: entry.id,
      identity: entry.identity,
      editable: entry.editable,
      text: entry.notes,
      date: entry.finishedLabel || entry.startedLabel,
    })),
  };
}
