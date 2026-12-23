import { useEffect, useState } from 'react';
import { loadCreditAge } from './creditAgeLoader';

// Native rails mount only the cards near the screen, so mounting is the signal.
export function useCreditAge(person, fetchAge) {
  const [label, setLabel] = useState('');
  const url = person?.showCreditAge === false ? '' : person?.ageUrl || '';
  useEffect(() => {
    if (!url || !fetchAge) return undefined;
    let active = true;
    loadCreditAge(url, fetchAge).then(value => { if (active) setLabel(value); });
    return () => { active = false; };
  }, [url, fetchAge]);
  return label ? { ...person, ageLabel: label } : person;
}
