/** A duration in the panel's one shape: "12m" under an hour, "2h 5m" above.
 *  `Age` draws it for a stored timestamp, `secondsLabel` for a beat age. */
export function durationLabel(minutes: number): string {
  return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

/** A beat age in whole seconds under a minute, `durationLabel` above it.
 *  `/api/health` publishes the age as a float, and the daemon beats every ten
 *  seconds, so a minutes-only reading would say "0m" for every healthy beat. */
export function secondsLabel(seconds: number): string {
  const whole = Math.max(0, Math.round(seconds))
  return whole < 60 ? `${whole}s` : durationLabel(Math.floor(whole / 60))
}
