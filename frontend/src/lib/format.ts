export function money(value: string | number, currency = "GBP", digits = 2): string {
  const n = typeof value === "string" ? Number(value) : value;
  return new Intl.NumberFormat("en-GB", {
    style: "currency",
    currency,
    minimumFractionDigits: digits,
    maximumFractionDigits: Math.max(digits, n > 0 && n < 0.01 ? 4 : digits),
  }).format(n);
}

export function compact(n: number): string {
  return new Intl.NumberFormat("en-GB", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 45) return "just now";
  const units: [number, string][] = [
    [60, "minute"],
    [3600, "hour"],
    [86400, "day"],
  ];
  for (let i = units.length - 1; i >= 0; i--) {
    const [size, unit] = units[i];
    if (seconds >= size) {
      const n = Math.floor(seconds / size);
      return `${n} ${unit}${n === 1 ? "" : "s"} ago`;
    }
  }
  return "just now";
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

export function humanize(key: string): string {
  return key.replace(/[._]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export const SIM_PREFIX = "[Simulated] ";
export function isSimulated(text: string | undefined | null): boolean {
  return !!text && text.includes("[Simulated]");
}
export function stripSim(text: string | undefined | null): string {
  return (text ?? "").replaceAll(SIM_PREFIX, "");
}

export function plural(n: number, word: string, many = word + "s"): string {
  return `${n} ${n === 1 ? word : many}`;
}
