// The watch-together endpoints, shared by web and native. `request(path, { method, body, query })` comes from
// the platform (webRequest.web.js, or the signed-in native transport).
const ROOT = '/api/v1/watch-together/';

export function createWatchTogether(request) {
  const entryPath = entry => `${ROOT}entries/${encodeURIComponent(entry.type)}/${encodeURIComponent(entry.id)}/`;
  return {
    search: async text => (await request(`${ROOT}people/`, { query: { search: text } }))?.results || [],
    invitations: async () => {
      const payload = await request(ROOT);
      return { waiting: payload?.results || [], always: payload?.always || [] };
    },
    answer: (id, accept, always = false) => request(`${ROOT}${id}/`, { method: 'POST', body: { accept, always } }),
    stopAlways: id => request(`${ROOT}people/${id}/always/`, { method: 'DELETE' }),
    entryPeople: async entry => (await request(entryPath(entry)))?.selected || [],
    shareEntry: (entry, people) => request(entryPath(entry), {
      method: 'PUT', body: { people: people.map(person => person.id) },
    }),
  };
}

/** Invitations grouped by who sent them, so one person is one card. */
export function groupInvitations(waiting) {
  const groups = new Map();
  for (const entry of waiting) {
    if (!groups.has(entry.from)) groups.set(entry.from, []);
    groups.get(entry.from).push(entry);
  }
  return [...groups].map(([from, entries]) => ({ from, entries }));
}

export function invitationDetail(entry, locale) {
  if (!entry.date) return entry.status;
  const day = new Date(entry.date);
  if (Number.isNaN(day.getTime())) return entry.status;
  return `${entry.status}, ${new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric', year: 'numeric' }).format(day)}`;
}

// The names are already in the row, so the note stays one line however many people are picked (C-ROW.9).
export const SHARED_NOTES = {
  asked: 'Asked first. Never gets your score or notes.',
  added: 'Added for them, without score or notes.',
  mixed: 'Some are asked first. No score or notes.',
};

export function sharedNote(people, labels) {
  if (!people.length) return '';
  const always = people.filter(person => person.always).length;
  const key = !always ? 'asked' : always === people.length ? 'added' : 'mixed';
  return labels?.[key] || SHARED_NOTES[key];
}
