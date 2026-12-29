// One stroke family for every icon: 24px grid, 1.7 stroke, round joins.
const P: Record<string, string> = {
  chat: "M4 5h16v11H9l-5 4z",
  dashboard: "M4 20V11m6 9V5m6 15v-7m4 7H3",
  sessions: "M3 12h6m6 0h6M9 9v6h6V9z",
  workflows: "M5 4h6v6H5zM13 14h6v6h-6zM8 10v4a2 2 0 0 0 2 2h3",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1m-8.6 8.6-2.1 2.1",
  admin: "M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6zM9 12l2 2 4-4",
  chevron: "M9 6l6 6-6 6",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  warn: "M12 4l9 16H3zM12 10v4m0 3v.01",
  check: "M5 12.5l4.5 4.5L19 7",
  arrow: "M5 12h14m-5-5 5 5-5 5",
  stop: "M7 7h10v10H7z",
  send: "M5 12h14m-6-6 6 6-6 6",
  console: "M4 6l5 6-5 6m7 0h9",
  copy: "M8 8h11v11H8zM5 16V5h11",
  plus: "M12 5v14M5 12h14",
  globe: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c2.5 2.6 3.7 5.6 3.7 9s-1.2 6.4-3.7 9c-2.5-2.6-3.7-5.6-3.7-9S9.5 5.6 12 3z",
  signout: "M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10",
  menu: "M4 7h16M4 12h16M4 17h16",
  trash: "M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13M10 11v6m4-6v6",
  clip: "M20 11.5l-7.8 7.8a5 5 0 0 1-7.1-7.1l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.4 8.4a1.7 1.7 0 0 1-2.4-2.4l7.7-7.7",
  file: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6m-6 4h6",
  x: "M6 6l12 12M18 6 6 18",
  auto: "M13 3 5 13h6l-1 8 8-10h-6z",
  eye: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  ticket: "M4 6h16v4a2 2 0 0 0 0 4v4H4v-4a2 2 0 0 0 0-4zM10 6v12",
  print: "M7 9V3h10v6M7 17H4V9h16v8h-3M7 14h10v7H7z",
  compact: "M4 8h16M4 16h16M12 3v3m0 0-2-2m2 2 2-2M12 21v-3m0 0-2 2m2-2 2 2",
  update: "M12 4v11m0 0-4-4m4 4 4-4M5 20h14",
  server: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01",
};

export default function Icon({ name, size = 16, className }: { name: keyof typeof P | string; size?: number; className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor"
      strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={P[name] || ""} />
    </svg>
  );
}

/** Tether's mark: one conductor line through a terminal block. */
export function Mark({ size = 22 }: { size?: number }) {
  return (
    <svg className="mark" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true">
      <path d="M12 1.5v21" stroke="#e6edf1" strokeWidth="2" strokeLinecap="round" />
      <rect x="6" y="8" width="12" height="8" rx="1.5" fill="#0a0d10" stroke="#4fb8a0" strokeWidth="2" />
      <circle cx="12" cy="12" r="1.6" fill="#4fb8a0" />
    </svg>
  );
}
