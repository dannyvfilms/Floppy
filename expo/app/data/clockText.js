/** Seconds as clock text, "4:05" or "1:02:03", matching `seconds_to_clock` on the server. */
export function clockText(totalSeconds) {
  const total = Math.trunc(Number(totalSeconds));
  if (!Number.isFinite(total)) return String(totalSeconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = String(total % 60).padStart(2, '0');
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${seconds}` : `${minutes}:${seconds}`;
}
