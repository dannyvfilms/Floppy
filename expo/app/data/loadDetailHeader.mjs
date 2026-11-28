// Run independent reads together; one unavailable optional source must not
// prevent the rest of the header from appearing.
export async function loadDetailHeader(identity, loaders, noTracking, timeoutMs = 5000) {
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
  const [tracking, progress, scores, checkin] = await Promise.all([
    read(loaders.tracking, { ...noTracking, unavailable: true }),
    read(loaders.progress, null),
    read(loaders.scores, { chips: [], graphs: {}, gameLengths: null }),
    read(loaders.checkin, null),
  ]);
  return { tracking, progress, scores, checkin: tracking.tracked ? checkin?.actions || [] : [] };
}

/** Keep tracker edits on their physical rows while showing the permanent episode's plays. */
export function episodeTrackingForDetail(model, physical) {
  const count = model?.floppy?.watch_count;
  if (model?.floppy?.floppy_kind !== 'episode' || !Number.isInteger(count)) return physical;
  const entries = model.trackingEntries?.entries || [];
  const latest = entries[0];
  return {
    ...physical,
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
