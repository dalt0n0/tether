import { useEffect, useState } from "react";
import { api } from "../api";

export interface Limits { idle_minutes: number; max_hours: number; persistent: boolean }

export function useLimits() {
  const [limits, setLimits] = useState<Limits | null>(null);
  useEffect(() => { api<Limits>("/api/session-limits").then(setLimits).catch(() => {}); }, []);
  return limits;
}

export const minutes = (n: number) => (n % 60 || !n ? `${n} min` : n === 60 ? "1 hour" : `${n / 60} hours`);

/** How long a session may sit without commands. 0 means it stays open until someone ends it. */
export default function TimeoutSelect({ value, limits, onChange, label }: {
  value: number; limits: Limits; onChange: (n: number) => void; label: string;
}) {
  const longest = limits.max_hours * 60;
  const steps = [...new Set([15, 30, 60, 120, 240, 480, 1440, limits.idle_minutes, longest, value])]
    .filter((n) => n && (n <= longest || n === value)).sort((a, b) => a - b);
  return (
    <select className="timeout" aria-label={label} value={value} onChange={(e) => onChange(Number(e.target.value))}>
      {steps.map((n) => <option key={n} value={n}>Close after {minutes(n)} idle</option>)}
      {(limits.persistent || value === 0) && <option value={0}>Keep open until ended</option>}
    </select>
  );
}
