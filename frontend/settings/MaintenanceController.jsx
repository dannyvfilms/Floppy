import { uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { View } from 'react-native';
import { LibraryMaintenanceCard } from './DataSettings';

// Library repair and deletion for the Advanced page, on every platform.
export function MaintenanceController({ transport, data, palette }) {
  const [model, setModel] = useState(data);
  const [status, setStatus] = useState({ busy: false, error: '', success: '' });

  async function run(body, message) {
    setStatus({ busy: true, error: '', success: '' });
    try {
      const result = await transport.runLibraryMaintenance(body);
      setStatus({ busy: false, error: '', success: result?.messages?.[0] || message });
      setModel(await transport.loadLibraryMaintenance());
    } catch (cause) {
      setStatus({ busy: false, error: cause?.message || uiText('The action failed.'), success: '' });
      throw cause;
    }
  }

  return <View><LibraryMaintenanceCard palette={palette} {...status}
    mediaTypes={model?.media_types || []}
    importSources={model?.import_sources || []}
    duplicateAnimeCount={model?.duplicate_anime_count || 0}
    onRepairAnime={() => run({ action: 'repair_anime_libraries' }, uiText('Repair started.')).catch(() => {})}
    onDeleteSource={row => run({ action: 'delete_import_source', media_type: row.media_type, source: row.source }, uiText('Entries deleted.'))}
    onDelete={({ mediaType, deleteMetadata }) => run(
      { action: 'delete_media_type', media_type: mediaType, delete_metadata: deleteMetadata }, uiText('Library entries deleted.'))} /></View>;
}
