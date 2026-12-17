/** The pieces the Control Center's lists and files share (S-10, S-11, S-18, S-19). */
import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { CcMe } from "@/lib/controlApi";
import { errorText } from "./fileFormat";

const ALL = "all";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function Figure({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="rounded-lg border p-4">
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className="cc-figure text-2xl font-bold tracking-tight mt-1.5">{value}</div>
    </div>
  );
}

export function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-muted-foreground border-b">
            {head.map((h) => (
              <th key={h} className="text-start font-medium py-2 pe-4 whitespace-nowrap">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}


export function State({ q, empty }: { q: { isLoading: boolean; error: unknown }; empty?: boolean }) {
  if (q.isLoading) return <p className="text-sm text-muted-foreground py-4">Loading…</p>;
  if (q.error) return <p className="text-sm text-destructive py-4">{errorText(q.error)}</p>;
  if (empty) return <p className="text-sm text-muted-foreground py-4">Nothing here yet.</p>;
  return null;
}

/** "n shown of total": the server sends only the newest rows of a long list. */
export function Shown({ shown, total }: { shown: number; total: number }) {
  if (total <= shown) return null;
  return (
    <p className="text-xs text-muted-foreground">
      <span>The newest shown</span> <span dir="ltr">({shown.toLocaleString()} / {total.toLocaleString()})</span>
    </p>
  );
}

/** A filter dropdown; "all" stands for no filter. */
export function Pick({
  id,
  label,
  value,
  onChange,
  options,
}: {
  id: string;
  label: string;
  value: string | undefined;
  onChange: (v: string | undefined) => void;
  options: { value: string; label: string }[];
}) {
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value ?? ALL} onValueChange={(v) => onChange(v === ALL ? undefined : v)}>
        <SelectTrigger id={id} className="w-44 h-9">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All</SelectItem>
          {options.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/** A person named in a file: a link to their investor file when the role opens it. */
export function Person({
  me,
  who,
}: {
  me: CcMe;
  who: { id: string | null; name: string | null; email: string | null } | null;
}) {
  if (!who) return <span>—</span>;
  const text = who.name || who.email || who.id || "—";
  const opens = (me.areas.parties?.access ?? "none") !== "none";
  return who.id && opens ? (
    <Link to={`/control-center/investors/${who.id}`} className="hover:underline">
      <bdi translate="no">{text}</bdi>
    </Link>
  ) : (
    <bdi translate="no">{text}</bdi>
  );
}
