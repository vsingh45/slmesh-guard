import { colors, contrast } from "../tokens";

describe("colour contrast (WCAG AA, 4.5:1 for text)", () => {
  const pairs: Array<[string, string, string]> = [
    ["body text on page", colors.text, colors.bg], ["body text on card", colors.text, colors.surface],
    ["muted text on card", colors.muted, colors.surface], ["muted text on page", colors.muted, colors.bg],
    ["link and accent on card", colors.accent, colors.surface], ["button text on accent", colors.onAccent, colors.accent],
    ...Object.entries(colors.chip).map(([k, v]) => [`${k} chip`, v.fg, v.bg] as [string, string, string]),
    ["ok", colors.ok.fg, colors.ok.bg], ["bad", colors.bad.fg, colors.bad.bg],
  ];
  it.each(pairs)("%s", (_n, fg, bg) => { expect(contrast(fg, bg)).toBeGreaterThanOrEqual(4.5); });
  it("uses the brand accent", () => { expect(colors.accent).toBe("#3730A3"); });
  it("styles.css uses the same chip colours as the tokens", async () => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const fs: any = await import("node:fs" as string);
    const cwd: string = (globalThis as unknown as { process: { cwd(): string } }).process.cwd();
    const lower = (fs.readFileSync(`${cwd}/src/styles.css`, "utf8") as string).toLowerCase();
    for (const v of Object.values(colors.chip)) { for (const c of [v.fg, v.bg]) expect([c.toLowerCase(), c.toLowerCase() === "#ffffff" ? "#fff" : ""].some((x) => x && lower.includes(x))).toBe(true); }
  });
});
