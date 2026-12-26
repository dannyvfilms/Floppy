import { useEffect, useState } from 'react';

// Draft values plus which fields are locked against provider refreshes. Editing a field locks
// it; unlocking puts the loaded value back, so nothing typed is saved and the provider takes over.
export function useFieldLocks(fields) {
  const loaded = () => ({
    values: Object.fromEntries(fields.map(field => [field.name, field.value ?? ''])),
    locked: new Set(fields.filter(field => field.locked).map(field => field.name)),
  });
  const [draft, setDraft] = useState(loaded);
  // Only new fields from the server replace the draft, so a failed save keeps what was typed.
  const signature = JSON.stringify(fields.map(field => [field.name, field.value, field.locked]));
  useEffect(() => { setDraft(loaded()); }, [signature]);

  const change = (name, value) => setDraft(current => ({
    values: { ...current.values, [name]: value },
    locked: new Set(current.locked).add(name),
  }));
  const toggle = name => setDraft(current => {
    const locked = new Set(current.locked);
    if (!locked.delete(name)) return { values: current.values, locked: locked.add(name) };
    const original = fields.find(field => field.name === name)?.value ?? '';
    return { values: { ...current.values, [name]: original }, locked };
  });
  return { values: draft.values, locked: draft.locked, change, toggle };
}

export const lockedInput = locked => [...locked].sort().join(',');
