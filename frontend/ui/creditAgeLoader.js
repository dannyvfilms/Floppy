// One request per card address: the same person in cast and crew asks once. A
// failed request is forgotten, so the next visit can try again.
const asked = new Map();

export function loadCreditAge(url, fetchAge) {
  let answer = asked.get(url);
  if (!answer) {
    answer = Promise.resolve(fetchAge(url)).then(data => data?.ageLabel || '')
      .catch(() => { asked.delete(url); return ''; });
    asked.set(url, answer);
  }
  return answer;
}
