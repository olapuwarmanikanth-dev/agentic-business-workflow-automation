/** Display helpers shared by the pages. */

export function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "—";
}

export function ms(value: number | null): string {
  if (value === null) return "—";
  return value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`;
}
