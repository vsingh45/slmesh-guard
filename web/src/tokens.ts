/** Colour tokens, mirrored in styles.css. Kept in TS so a test can check every text pair for 4.5:1 contrast. */
export const colors = {
  accent: "#3730A3", bg: "#F8F9FC", surface: "#FFFFFF", text: "#111827", muted: "#4B5563", onAccent: "#FFFFFF",
  chip: {
    block: { fg: "#9A3412", bg: "#FFEDD5" },
    redact: { fg: "#3730A3", bg: "#E0E7FF" },
    hold: { fg: "#92400E", bg: "#FEF3C7" },
    allow: { fg: "#475569", bg: "#F1F5F9" },
    log: { fg: "#475569", bg: "#FFFFFF" },
  },
  ok: { fg: "#166534", bg: "#DCFCE7" }, bad: { fg: "#991B1B", bg: "#FEE2E2" },
} as const;

function lum(hex: string): number {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
export function contrast(a: string, b: string): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
