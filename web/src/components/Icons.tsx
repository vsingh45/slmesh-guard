/** Small line icons, drawn here so the dashboard needs no icon library. Decorative only. */
const PATHS = {
  home: "M3 11l9-8 9 8M5 10v10h14V10",
  chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  trace: "M6 3v12M18 9v12M6 15a3 3 0 100 6 3 3 0 000-6zM18 3a3 3 0 100 6 3 3 0 000-6zM6 9c0 4 12 2 12 6",
  check: "M9 12l2 2 4-4M12 2a10 10 0 100 20 10 10 0 000-20z",
  inbox: "M3 13h5l2 3h4l2-3h5M5 5h14l2 8v6H3v-6z",
  target: "M12 2a10 10 0 100 20 10 10 0 000-20zM12 7a5 5 0 100 10 5 5 0 000-10zM12 11v2",
  chat: "M4 4h16v12H9l-5 4z",
  tag: "M3 3h8l10 10-8 8L3 11zM8 8h.01",
  rules: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  gear: "M4 7h10M18 7h2M4 17h4M12 17h8M16 4v6M10 14v6",
  team: "M9 11a4 4 0 100-8 4 4 0 000 8zM2 21c0-4 3-6 7-6s7 2 7 6M17 4a4 4 0 010 7M18 15c3 .5 4 3 4 6",
  log: "M6 3h9l4 4v14H6zM9 12h7M9 16h7",
  lock: "M6 11h12v10H6zM8 11V7a4 4 0 018 0v4",
  shield: "M12 2l8 3v6c0 5-3.5 9-8 11-4.5-2-8-6-8-11V5z",
} as const;
export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  );
}
