import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
import { ArtworkPicker } from './ArtworkPicker.web.jsx';
// The extension keeps the browser build from resolving this to its form adapter.
import { CoverEditor } from './ArtworkPicker.jsx';
import { FilePicker } from './controls/FilePicker';
import { createWebRequest } from './webRequest.web';

export function mountArtworkPicker(host, props) {
  return mountRoot(host, <ArtworkPicker host={host} props={props} />);
}

function readImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ uri: reader.result, base64: reader.result });
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

// The browser's cover editor for anything with a cover endpoint (GET, POST, DELETE): a list or a tag.
export function WebCoverDialog({ url, csrfToken, labels, palette, onSaved, onClose }) {
  const request = useMemo(() => createWebRequest({ csrfToken }), [csrfToken]);
  const [custom, setCustom] = useState(false);
  const [dropped, setDropped] = useState(null);
  const [dragActive, setDragActive] = useState(false);
  const load = useCallback(async () => {
    const answer = await request(url);
    setCustom(Boolean(answer.custom));
    return {
      current: answer.current || '',
      candidates: (answer.candidates || []).map((row, index) => ({ ...row, id: row.id ?? `${index}-${row.image}`, uri: row.image })),
    };
  }, [request, url]);
  useEffect(() => {
    const over = event => { event.preventDefault(); setDragActive(true); };
    const leave = event => { if (!event.relatedTarget) setDragActive(false); };
    const drop = event => {
      event.preventDefault();
      setDragActive(false);
      const file = event.dataTransfer?.files?.[0];
      if (file) readImage(file).then(setDropped, () => {});
    };
    document.addEventListener('dragover', over);
    document.addEventListener('dragleave', leave);
    document.addEventListener('drop', drop);
    return () => {
      document.removeEventListener('dragover', over);
      document.removeEventListener('dragleave', leave);
      document.removeEventListener('drop', drop);
    };
  }, []);
  // The editor asks for a picture as a promise; the shared file picker answers it. Cancelling answers nothing.
  const files = useRef(null);
  const waiting = useRef(null);
  const chooseImage = () => new Promise((resolve, reject) => {
    waiting.current = { resolve, reject };
    files.current.querySelector('input[type="file"]').click();
  });
  const picked = event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) readImage(file).then(waiting.current?.resolve, waiting.current?.reject);
  };
  return <><View ref={files} style={{ display: 'none' }}>
    <FilePicker label={labels.choose} accept="image/jpeg,image/png,image/webp" onChange={picked} />
  </View><CoverEditor open palette={palette} labels={labels} supportsDrag dragActive={dragActive} dropped={dropped}
    load={load} chooseImage={chooseImage}
    save={cover => request(url, { method: 'POST', body: cover.base64 ? { cover_base64: cover.base64 } : { cover_url: cover.url } })}
    remove={custom ? () => request(url, { method: 'DELETE' }) : undefined}
    onSaved={() => { onSaved?.(); onClose(); }}
    onClose={onClose} /></>;
}
