import type { ReactNode } from "react";

export const ErrorNote = ({ error }: { error: string | null }) => (error ? <p role="alert" className="notice bad">{error}</p> : null);
export const Empty = ({ children }: { children: ReactNode }) => <div className="empty">{children}</div>;

export function Bars({ rows, label }: { rows: Array<[string, number]>; label: string }) {
  const max = Math.max(1, ...rows.map(([, n]) => n));
  if (!rows.length) return <Empty>Nothing caught in this period.</Empty>;
  return (
    <ul className="bars" aria-label={label}>
      {rows.map(([name, n]) => (
        <li key={name}>
          <span>{name}</span>
          <span className="bar" aria-hidden="true"><i style={{ width: `${(n / max) * 100}%` }} /></span>
          <b>{n}</b>
        </li>
      ))}
    </ul>
  );
}
