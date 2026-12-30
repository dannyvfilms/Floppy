import { uiText } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { historyFromPayload, rssFeedUrl, rssFromPayload, schedulesFromPayload } from './settingsTransportCore.js';
import { SettingsDataView } from '../pages/SettingsDataView';
import { SettingsPage } from '../pages/SettingsView';
import { CopyField } from '../ui/CopyField';
import { RssFeedCard } from './DataSettings';

export async function loadExports(transport) {
  const [schedules, history, rss, backup] = await Promise.all([
    transport.loadSchedules(),
    transport.loadExportHistory(),
    transport.canManageCredentials ? transport.loadRss() : Promise.resolve({ sessionRequired: true }),
    transport.loadBackupStatus().catch(() => ({ sections: [] })),
  ]);
  return { schedules, history, rss, backup };
}

const BLANK = { busy: false, error: '', success: '' };

function stamp() {
  return new Date().toISOString().replace(/[:T]/g, '-').slice(0, 19);
}

// Downloads, schedules, history and the RSS feed, on every platform. The host
// loads `data` and supplies file saving, the clipboard and the palette.
// `onPortable` is web only: native cannot save a binary ZIP yet.
export function ExportsController({ transport, data, page = 'data', onOpenRss, onPortable, palette, copyText, saveTextFile, resolveAsset = url => url, heading = true }) {
  const initialSchedules = schedulesFromPayload(data.schedules);
  const [schedules, setSchedules] = useState(initialSchedules.schedules);
  const [history, setHistory] = useState(() => historyFromPayload(data.history));
  const [exportModel, setExportModel] = useState({
    frequency: 'once', time: '03:00',
    mediaTypes: initialSchedules.mediaTypes,
    selectedMediaTypes: initialSchedules.mediaTypes.map(type => type.value), includeLists: true, includeCollection: true,
  });
  const [exportStatus, setExportStatus] = useState(BLANK);
  const [scheduleStatus, setScheduleStatus] = useState({ ...BLANK, busyId: '' });
  const rss = rssFromPayload(data.rss);
  const [rssValues, setRssValues] = useState(() => {
    const first = rss.mediaTypes[0];
    return { mediaType: first?.value || '', rowKey: first?.rows?.[0]?.key || '', skipPlanning: true, skipCollected: true };
  });
  const [preview, setPreview] = useState({ state: 'idle', items: [] });
  const [siteStatus, setSiteStatus] = useState(BLANK);
  const rssRows = (rss.mediaTypes.find(type => type.value === rssValues.mediaType)?.rows || [])
    .map(row => ({ value: row.key, label: row.title }));

  useEffect(() => {
    if (!rssValues.mediaType || !rssValues.rowKey) return undefined;
    let active = true;
    setPreview(current => ({ ...current, state: 'loading' }));
    transport.loadRssPreview(rssValues)
      .then(payload => {
        if (!active) return;
        const items = payload?.items || [];
        setPreview({ state: items.length ? 'ready' : 'empty', items });
      })
      .catch(() => { if (active) setPreview({ state: 'empty', items: [] }); });
    return () => { active = false; };
  }, [transport, rssValues]);

  async function refreshSchedules() {
    const [list, runs] = await Promise.all([transport.loadSchedules(), transport.loadExportHistory()]);
    setSchedules(schedulesFromPayload(list).schedules);
    setHistory(historyFromPayload(runs));
  }

  async function submitExport() {
    setExportStatus({ busy: true, error: '', success: '' });
    try {
      const scheduled = exportModel.frequency !== 'once';
      if (scheduled) await transport.createSchedule(exportModel);
      const csv = await transport.exportNow(exportModel);
      await saveTextFile({ name: `floppy_${stamp()}.csv`, text: typeof csv === 'string' ? csv : '', mimeType: 'text/csv' });
      if (scheduled) await refreshSchedules();
      setExportStatus({
        busy: false, error: '',
        success: scheduled ? uiText('Export saved. The first CSV is ready and the schedule is active.') : uiText('Export ready. Save the CSV from the file viewer.'),
      });
    } catch (cause) {
      setExportStatus({ busy: false, error: cause?.message || uiText('Could not start the export.'), success: '' });
    }
  }

  async function deleteSchedule(schedule) {
    setScheduleStatus({ busy: false, busyId: schedule.id, error: '', success: '' });
    try {
      await transport.deleteSchedule({ id: schedule.id });
      setSchedules(current => current.filter(item => item.id !== schedule.id));
      setScheduleStatus({ busy: false, busyId: '', error: '', success: uiText('Backup schedule deleted.') });
    } catch (cause) {
      setScheduleStatus({ busy: false, busyId: '', error: cause?.message || uiText('Could not delete the schedule.'), success: '' });
      throw cause;
    }
  }

  async function exportLetterboxd() {
    setSiteStatus({ busy: true, error: '', success: '' });
    try {
      const csv = await transport.exportLetterboxd();
      await saveTextFile({ name: `letterboxd_${stamp()}.csv`, text: typeof csv === 'string' ? csv : '', mimeType: 'text/csv' });
      setSiteStatus({ busy: false, error: '', success: uiText('Letterboxd export ready.') });
    } catch (cause) {
      setSiteStatus({ busy: false, error: cause?.message || uiText('Could not export for Letterboxd.'), success: '' });
    }
  }

  const rssModel = {
    sessionRequired: Boolean(data.rss?.sessionRequired),
    mediaTypes: rss.mediaTypes.map(type => ({ value: type.value, label: type.label })),
    rows: rssRows,
    values: rssValues,
    feedUrl: rssFeedUrl(rss.template, rssValues),
    preview: { state: preview.state, title: '', items: preview.items },
  };

  const rssProps = {
    model: rssModel,
    onChange: values => {
      const type = rss.mediaTypes.find(entry => entry.value === values.mediaType);
      const rowValid = type?.rows?.some(row => row.key === values.rowKey);
      setRssValues({ ...values, rowKey: rowValid ? values.rowKey : (type?.rows?.[0]?.key || '') });
    },
  };
  const feed = rssModel.feedUrl ? <View style={{ flex: 1, minWidth: 0 }}><CopyField variant="inline" label={uiText("Feed URL")}
    value={rssModel.feedUrl} palette={palette} onCopy={async () => { await copyText(rssModel.feedUrl); return true; }} /></View> : null;
  if (page === 'rss') return <SettingsPage heading={false} palette={palette}>
    <RssFeedCard {...rssProps} feedSlot={feed} palette={palette} />
  </SettingsPage>;

  return <SettingsDataView
    heading={heading}
    onOpenRss={onOpenRss}
    sites={{ ...siteStatus, onLetterboxd: exportLetterboxd, onPortable, letterboxdLogo: initialSchedules.letterboxdLogo ? resolveAsset(initialSchedules.letterboxdLogo) : undefined }}
    schedule={{ backup: data.backup?.sections || [], model: exportModel, ...exportStatus, onChange: setExportModel, onSubmit: submitExport }}
    scheduled={{ schedules, ...scheduleStatus, onDelete: deleteSchedule }}
    history={{ results: history }}
    palette={palette} />;
}
