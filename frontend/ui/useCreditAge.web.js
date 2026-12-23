import { useEffect, useState } from 'react';
import { loadCreditAge } from './creditAgeLoader';

// A web rail renders every card, so ask only once a card scrolls near.
export function useCreditAge(person, fetchAge, ref) {
  const [label, setLabel] = useState('');
  const url = person?.showCreditAge === false ? '' : person?.ageUrl || '';
  useEffect(() => {
    const card = ref.current;
    if (!url || !card || !('IntersectionObserver' in window)) return undefined;
    let active = true;
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      loadCreditAge(url, fetchAge).then(value => { if (active) setLabel(value); });
    }, { rootMargin: '120px' });
    observer.observe(card);
    return () => { active = false; observer.disconnect(); };
  }, [url, fetchAge, ref]);
  return label ? { ...person, ageLabel: label } : person;
}
