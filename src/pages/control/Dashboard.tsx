/** P6 (S-01 … S-08; REQ-095 … REQ-099, AC-07): the executive dashboard. Every card is worked out
 * over the records it opens and says what it counts; a figure of the period is compared with the
 * period just before it, of the same length; each row of a breakdown opens its own records. The
 * period and the test switch live in the address, so a view can be shared and Back returns. */
import { ReactNode, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  Activity,
  ArrowDownRight,
  ArrowLeft,
  ArrowLeftRight,
  ArrowUpRight,
  BadgeCheck,
  Building2,
  CalendarClock,
  CalendarDays,
  ChevronRight,
  Clock3,
  Coins,
  FileSignature,
  FileSpreadsheet,
  FileText,
  Globe2,
  Handshake,
  Info,
  LayoutDashboard,
  Minus,
  PieChart,
  PiggyBank,
  Route,
  ShoppingBag,
  Tag,
  Target,
  TrendingUp,
  TriangleAlert,
  Users,
  Wallet,
  type LucideIcon,
} from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  EXPORT_QUEUED,
  type CcArea,
  type CcMe,
  type ExportFormat,
  type KpiCard,
  type KpiColumn,
  type KpiDefinition,
  type KpiMoney,
  type KpiQuery,
  type KpiTable,
  type KpiUnit,
  type KpiValue,
} from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { cn } from "@/lib/utils";
import { day, errorText, money, plainDate, REVENUE_WORD, WORDS } from "./fileFormat";
import { State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const PAGE = 50;

/** The screens, in the server's order (kpis.SCREENS_LIST). */
const SCREEN_ICON: Record<string, LucideIcon> = {
  summary: LayoutDashboard,
  sales: TrendingUp,
  installments: CalendarClock,
  liquidity: ArrowLeftRight,
  revenue: PiggyBank,
  funnel: Route,
  geography: Globe2,
  concentration: Target,
};

/** A picture for each indicator (K-xx), so a card is found at a glance. */
const KPI_ICON: Record<string, LucideIcon> = {
  "K-01": Users,
  "K-02": BadgeCheck,
  "K-03": ShoppingBag,
  "K-04": PieChart,
  "K-05": Building2,
  "K-06": Building2,
  "K-07": FileSignature,
  "K-08": ShoppingBag,
  "K-09": Handshake,
  "K-10": Handshake,
  "K-11": Tag,
  "K-12": TrendingUp,
  "K-13": Wallet,
  "K-14": CalendarClock,
  "K-15": TriangleAlert,
  "K-16": ArrowLeftRight,
  "K-17": Clock3,
  "K-18": ArrowLeftRight,
  "K-19": PiggyBank,
  "K-20": Coins,
  "K-21": Route,
  "K-22": Globe2,
  "K-23": Globe2,
  "K-24": Coins,
  "K-25": Target,
  "K-26": Handshake,
};

const SCREENS: [string, string][] = [
  ["summary", "Executive summary"],
  ["sales", "Sales and collection"],
  ["installments", "Installments and arrears"],
  ["liquidity", "Liquidity and trading"],
  ["revenue", "Platform revenue"],
  ["funnel", "The investor's journey"],
  ["geography", "Geography"],
  ["concentration", "Concentration, referrals and settlement"],
];

/** Words for the values a breakdown groups by (the others are in WORDS / REVENUE_WORD). */
const VALUE_WORD: Record<string, string> = {
  "plan part": "Part of a plan",
  earned: "Earned",
  "given away": "Given away",
  promotion: "Promotion",
  "not late": "Not late",
  "1-30": "Late by 1 to 30 days",
  "31-60": "Late by 31 to 60 days",
  "61-90": "Late by 61 to 90 days",
  "over 90": "Late by more than 90 days",
  installments: "Installments paid",
  "liquidity request": "Liquidity request",
  "stripe deposit": "Card deposit",
  "nowpayments deposit": "Crypto deposit",
  "stripe purchase": "Card purchase",
  "nowpayments purchase": "Crypto purchase",
  funded: "Funded",
  draft: "Draft",
  under_review: "Under review",
  planned: "Planned",
  under_construction: "Under construction",
  ready: "Ready",
};

/** What "no value" means in a breakdown. */
const NONE_WORD: Record<string, string> = {
  owner: "Listed by the platform",
  broker: "Not referred by a broker",
  developer: "No developer named",
  source: "Not recorded",
};

const COUNTRY = new Set(["country", "property_country", "investor_country"]);
const NAMED = new Set(["property", "developer", "owner", "broker"]);
/** Columns whose values are codes with words. */
const CODED = new Set(["kind", "state", "age", "method", "source", "revenue_group", "build"]);
/** Id columns: in the download, not on the screen (the name next to them opens the file). */
const ID_KINDS = new Set(["account", "property", "developer", "owner", "broker", "provider"]);
const HIDDEN = new Set(["record", "installment", "plan", "position", "request", "trade", "party"]);
/** A name column and the id column(s) that say whose file it opens. */
const NAME_ID: Record<string, string[]> = {
  name: ["account", "party"],
  title: ["property"],
  developer_name: ["developer"],
  owner_name: ["owner"],
  broker_name: ["broker"],
  provider_name: ["provider"],
  seller_name: ["seller"],
  buyer_name: ["buyer"],
};
const FILE_OF: Record<string, [string, CcArea]> = {
  account: ["investors", "parties"],
  property: ["properties", "properties"],
  developer: ["developers", "properties"],
  owner: ["owners", "properties"],
  broker: ["brokers", "parties"],
  provider: ["providers", "parties"],
};

const opens = (me: CcMe, area: CcArea) => (me.areas[area]?.access ?? "none") !== "none";

function codeWord(v: string): string {
  return REVENUE_WORD[v] ?? VALUE_WORD[v] ?? WORDS[v] ?? v;
}

function known(v: string): boolean {
  return v in REVENUE_WORD || v in VALUE_WORD || v in WORDS;
}

/** A breakdown value in words, and whether it is a name (left untranslated). */
function valueText(dim: string, value: string | null, label: string | null): [string, boolean] {
  if (value === null) return [NONE_WORD[dim] ?? "Not given", false];
  if (COUNTRY.has(dim)) return [countryName(value), true];
  if (NAMED.has(dim)) return [label || value, true];
  if (dim === "month") return [value, true];
  return [codeWord(value), !known(value)];
}

const num = (v: number | string) =>
  typeof v === "number"
    ? v.toLocaleString()
    : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function Amount({ v, unit }: { v: KpiValue; unit: KpiUnit }) {
  if (unit === "money") {
    const list = (v as KpiMoney | null) ?? [];
    if (list.length === 0) return <span dir="ltr">0</span>;
    return (
      <>
        {list.map((m) => (
          <span key={m.currency} dir="ltr" className={list.length > 1 ? "block" : undefined}>
            {money(m.value, m.currency)}
          </span>
        ))}
      </>
    );
  }
  if (v === null || v === undefined) return <span>—</span>;
  if (unit === "hours")
    return (
      <>
        <span dir="ltr">{num(v as string)}</span> <span>hours</span>
      </>
    );
  return <span dir="ltr">{num(v as number | string)}</span>;
}

const signed = (n: number, text: string) => (n > 0 ? `+${text}` : text);

/** The figure of the period before, and the difference. */
function Change({ c, before }: { c: KpiCard; before: string | null }) {
  if (!c.flow) return <p className="text-xs text-muted-foreground">As it stands now: no comparison.</p>;
  const ch = c.change;
  let diff = null;
  if (Array.isArray(ch) && ch.length > 0) {
    diff = ch.map((x) => (
      <Delta key={x.currency} n={Number(x.value)}>
        {signed(Number(x.value), money(x.value, x.currency))}
        {x.pct !== null && ` (${signed(Number(x.pct), `${num(x.pct)}%`)})`}
      </Delta>
    ));
  } else if (ch && !Array.isArray(ch)) {
    const n = Number(ch.value);
    diff = (
      <Delta n={n}>
        {signed(n, num(ch.value))}
        {ch.pct !== null && ` (${signed(Number(ch.pct), `${num(ch.pct)}%`)})`}
      </Delta>
    );
  }
  return (
    <div className="text-xs text-muted-foreground space-y-1.5">
      {diff && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="sr-only">Change:</span> {diff}
        </div>
      )}
      <div>
        <span>The period before:</span>{" "}
        {before ? (
          <Link to={before} className="hover:underline">
            <Amount v={c.previous} unit={c.unit} />
          </Link>
        ) : (
          <Amount v={c.previous} unit={c.unit} />
        )}
      </div>
    </div>
  );
}

/** A change, as a pill: up, down or level. The colour stays neutral: up is not always good. */
function Delta({ n, children }: { n: number; children: ReactNode }) {
  const Icon = n > 0 ? ArrowUpRight : n < 0 ? ArrowDownRight : Minus;
  return (
    <span
      dir="ltr"
      className="cc-figure inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 font-medium text-foreground/80"
    >
      <Icon className="h-3.5 w-3.5" aria-hidden="true" />
      {children}
    </span>
  );
}

function Definition({ words, d }: { words: string; d: KpiDefinition | null }) {
  return (
    <div className="rounded-md bg-muted/60 p-2 text-xs space-y-1">
      <p>{words}</p>
      {d && (
        <>
          <p>
            <span className="font-medium">Indicator:</span> <span>{d.label}</span>
          </p>
          <p>
            <span className="font-medium">How it is worked out:</span> <span>{d.calculation}</span>
          </p>
          <p>
            <span className="font-medium">Read from:</span>{" "}
            <bdi translate="no" dir="ltr">
              {d.sources.join(", ")}
            </bdi>
          </p>
        </>
      )}
    </div>
  );
}

/** The filters kept from one page to the next, and more. */
function keep(sp: URLSearchParams, more: Record<string, string> = {}): string {
  const q = new URLSearchParams();
  for (const k of ["start", "end", "test"]) {
    const v = sp.get(k);
    if (v) q.set(k, v);
  }
  for (const [k, v] of Object.entries(more)) q.set(k, v);
  const t = q.toString();
  return t ? `?${t}` : "";
}

type SetFilters = (p: Record<string, string | null>) => void;

function useFilters(): [KpiQuery, SetFilters, URLSearchParams] {
  const [sp, setSp] = useSearchParams();
  const f: KpiQuery = {
    start: sp.get("start") ?? undefined,
    end: sp.get("end") ?? undefined,
    includeTest: sp.get("test") === "1",
  };
  const set: SetFilters = (p) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(p)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setSp(next);
  };
  return [f, set, sp];
}

const iso = (d: Date) => d.toISOString().slice(0, 10);

/** Ready periods, in UTC (the server's days). */
function presets(now = new Date()): [string, string | null, string | null][] {
  const y = now.getUTCFullYear();
  const m = now.getUTCMonth();
  const today = iso(now);
  return [
    ["Last 30 days", null, null],
    ["This month", iso(new Date(Date.UTC(y, m, 1))), today],
    ["Last month", iso(new Date(Date.UTC(y, m - 1, 1))), iso(new Date(Date.UTC(y, m, 0)))],
    ["This year", iso(new Date(Date.UTC(y, 0, 1))), today],
  ];
}

function Filters({
  f,
  set,
  shown,
}: {
  f: KpiQuery;
  set: SetFilters;
  shown?: { start: string; end: string };
}) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="text-sm space-y-1">
        <span className="block text-muted-foreground">From</span>
        <Input
          type="date"
          className="w-44 rounded-xl"
          value={f.start ?? shown?.start ?? ""}
          onChange={(e) => set({ start: e.target.value || null, offset: null })}
        />
      </label>
      <label className="text-sm space-y-1">
        <span className="block text-muted-foreground">To</span>
        <Input
          type="date"
          className="w-44 rounded-xl"
          value={f.end ?? shown?.end ?? ""}
          onChange={(e) => set({ end: e.target.value || null, offset: null })}
        />
      </label>
      <div className="inline-flex flex-wrap gap-1 rounded-xl bg-muted p-1">
        {presets().map(([label, start, end]) => {
          const on = (f.start ?? null) === start && (f.end ?? null) === end;
          return (
            <Button
              key={label}
              type="button"
              size="sm"
              variant="ghost"
              aria-pressed={on}
              className={cn(
                "h-8 rounded-lg px-3",
                on
                  ? "bg-card font-semibold text-foreground shadow-sm hover:bg-card"
                  : "text-muted-foreground hover:bg-card/60 hover:text-foreground",
              )}
              onClick={() => set({ start, end, offset: null })}
            >
              {label}
            </Button>
          );
        })}
      </div>
      <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-border px-3 py-2 text-sm text-muted-foreground hover:bg-muted/60">
        <input
          className="h-4 w-4 accent-[hsl(var(--primary))]"
          type="checkbox"
          checked={f.includeTest === true}
          onChange={(e) => set({ test: e.target.checked ? "1" : null, offset: null })}
        />
        Show test data
      </label>
    </div>
  );
}

function CardView({
  c,
  sp,
  screen,
  base,
  previous,
}: {
  c: KpiCard;
  sp: URLSearchParams;
  screen: string;
  /** the period before, as the server worked it out */
  previous?: { start: string; end: string };
  /** the first step of the investor's journey: each later step is a share of it */
  base?: number;
}) {
  const [open, setOpen] = useState(false);
  const to = `/control-center/kpis/${c.key}${keep(sp, { from: screen })}`;
  const before = previous
    ? `/control-center/kpis/${c.key}${keep(sp, {
        from: screen,
        ...previous,
        // the period being looked at, for the way back
        back_start: sp.get("start") ?? "",
        back_end: sp.get("end") ?? "",
        prev: "1",
      })}`
    : null;
  const Icon = KPI_ICON[c.kpi] ?? Activity;
  const share =
    base !== undefined && typeof c.value === "number" && base > 0
      ? ((100 * c.value) / base).toFixed(1)
      : null;
  return (
    <div className="cc-card group flex flex-col gap-4 p-5" data-kpi={c.key}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <span
            className={cn(
              "grid h-10 w-10 shrink-0 place-items-center rounded-xl ring-1",
              c.unit === "money"
                ? "bg-amber-500/10 text-amber-600 ring-amber-500/20"
                : "bg-primary/10 text-primary ring-primary/15",
            )}
            aria-hidden="true"
          >
            <Icon className="h-5 w-5" />
          </span>
          <div className="min-w-0">
            <div className="text-sm font-semibold leading-5 text-foreground/85">{c.label}</div>
            <span
              className="mt-0.5 inline-block text-[11px] font-medium text-muted-foreground"
              dir="ltr"
              translate="no"
            >
              {c.kpi}
            </span>
          </div>
        </div>
        <button
          type="button"
          className="rounded-md p-1 text-muted-foreground/60 transition-colors hover:bg-muted hover:text-foreground"
          aria-label="What this counts"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <Info className="h-4 w-4" />
        </button>
      </div>
      <Link
        to={to}
        className="cc-figure block text-[2rem] leading-10 font-bold tracking-tight text-foreground hover:text-primary transition-colors"
      >
        <Amount v={c.value} unit={c.unit} />
      </Link>
      {share !== null && (
        <p className="text-xs text-muted-foreground">
          <span>Of those who signed up:</span> <span dir="ltr">{share}%</span>
        </p>
      )}
      <Change c={c} before={before} />
      {open && <Definition words={c.words} d={c.definition} />}
      <div className="mt-auto border-t border-border/70 pt-3">
        <Link
          to={to}
          className="inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline"
        >
          Show the records
          <ChevronRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
        </Link>
      </div>
    </div>
  );
}

/** A breakdown by month as columns; a column opens that month's records. */
function MonthChart({
  t,
  rows,
  open,
}: {
  t: KpiTable;
  rows: KpiTable["rows"];
  open: (r: KpiTable["rows"][number]) => void;
}) {
  const data = rows.map((r) => ({ month: r.value as string, figure: Number(r.figure), row: r }));
  const short = (n: number) =>
    Math.abs(n) >= 1e6
      ? `${(n / 1e6).toLocaleString(undefined, { maximumFractionDigits: 1 })}M`
      : Math.abs(n) >= 1e3
        ? `${(n / 1e3).toLocaleString(undefined, { maximumFractionDigits: 1 })}K`
        : n.toLocaleString();
  return (
    <div className="h-56" dir="ltr" aria-hidden="true">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: 4 }}>
          <CartesianGrid vertical={false} stroke="hsl(var(--border))" strokeDasharray="3 4" />
          <XAxis
            dataKey="month"
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
            interval="preserveStartEnd"
            minTickGap={12}
          />
          <YAxis
            width={44}
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
            tickFormatter={short}
          />
          <Tooltip
            cursor={{ fill: "hsl(var(--muted))", radius: 6 }}
            content={({ active, payload }) => {
              const p = active && payload?.[0]?.payload;
              if (!p) return null;
              return (
                <div className="rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-md">
                  <div className="font-medium text-muted-foreground">{p.month}</div>
                  <div className="cc-figure mt-0.5 text-sm font-semibold text-foreground">
                    {rowFigure(t, p.row.figure, p.row.currency)}
                  </div>
                </div>
              );
            }}
          />
          <Bar
            dataKey="figure"
            fill="hsl(var(--primary))"
            radius={[4, 4, 0, 0]}
            maxBarSize={28}
            className="cursor-pointer"
            onClick={(x: { row?: KpiTable["rows"][number] }) => x.row && open(x.row)}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function rowFigure(t: KpiTable, figure: number | string | null, currency: string | null) {
  if (figure === null) return "—";
  if (t.unit === "money") return money(String(figure), currency ?? "");
  return num(figure);
}

function TableView({ t, sp, screen }: { t: KpiTable; sp: URLSearchParams; screen: string }) {
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  // a table of the top five shows them (per currency); the others when asked for
  const top = t.top ?? 0;
  const seen: Record<string, number> = {};
  const rows =
    top && !all
      ? t.rows.filter((r) => {
          // the group with no value (the platform's own listings among owners) is not one
          if (r.value === null) return false;
          const c = r.currency ?? "";
          seen[c] = (seen[c] ?? 0) + 1;
          return seen[c] <= top;
        })
      : t.rows;
  const cut = t.rows.length > rows.length;
  const navigate = useNavigate();
  const [list, setList] = useState(false);
  const rowLink = (r: (typeof rows)[number]) =>
    `/control-center/kpis/${t.figure}${keep(sp, { from: screen, dim: t.dim, value: r.value ?? "-" })}`;
  // months read best as columns: one currency, at least two months, every figure a number
  const chart =
    t.dim === "month" &&
    rows.length > 1 &&
    new Set(rows.map((r) => r.currency ?? "")).size === 1 &&
    rows.every((r) => r.value !== null && Number.isFinite(Number(r.figure)));
  const openMonth = (r: (typeof rows)[number]) => navigate(rowLink(r));
  // each bar against the largest figure of its own currency; no bar for a row with no figure
  const size = (r: (typeof rows)[number]) => {
    const n = r.figure === null ? NaN : Math.abs(Number(r.figure));
    return Number.isFinite(n) ? n : null;
  };
  const widest: Record<string, number> = {};
  for (const r of rows) {
    const n = size(r);
    const c = r.currency ?? "";
    if (n !== null) widest[c] = Math.max(widest[c] ?? 0, n);
  }
  const bar = (r: (typeof rows)[number]) => {
    const n = size(r);
    const top = widest[r.currency ?? ""] ?? 0;
    return n === null || top <= 0 ? null : Math.max(2, (100 * n) / top);
  };
  return (
    <div className="cc-card space-y-4 p-5" data-table={t.key}>
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-semibold">{t.title}</h3>
        <button
          type="button"
          className="text-muted-foreground hover:text-foreground"
          aria-label="What this counts"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <Info className="h-4 w-4" />
        </button>
      </div>
      {open && t.definition && (
        <Definition words={t.definition.description} d={t.definition} />
      )}
      {t.top_share && t.top_share.length > 0 && (
        <p className="text-sm">
          <span className="text-muted-foreground">Share of the top five:</span>{" "}
          {t.top_share.map((s, i) => (
            <span key={s.currency ?? i} dir="ltr" className="font-medium me-2">
              {s.pct === null ? "—" : `${num(s.pct)}%`}
              {s.currency ? ` (${s.currency})` : ""}
            </span>
          ))}
        </p>
      )}
      {chart && <MonthChart t={t} rows={rows} open={openMonth} />}
      {chart && (
        <button
          type="button"
          className="text-xs font-medium text-primary hover:underline"
          aria-expanded={list}
          aria-controls={`figures-${t.key}`}
          onClick={() => setList(!list)}
        >
          {list ? "Hide the figures" : "Show the figures"}
        </button>
      )}
      {t.rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing here in the period.</p>
      ) : chart && !list ? null : (
        <ul className="space-y-1 text-sm" id={`figures-${t.key}`}>
          {rows.map((r, i) => {
            const [text, name] = valueText(t.dim, r.value, r.label);
            const to = `/control-center/kpis/${t.figure}${keep(sp, {
              from: screen,
              dim: t.dim,
              value: r.value ?? "-",
            })}`;
            return (
              <li key={`${r.value}-${r.currency}-${i}`}>
                <Link to={to} className="block rounded-md px-2 py-1.5 hover:bg-muted">
                  <span className="flex justify-between gap-3">
                    <bdi translate={name ? "no" : undefined}>{text}</bdi>
                    <span dir="ltr" className="cc-figure whitespace-nowrap font-medium">
                      {rowFigure(t, r.figure, r.currency)}
                    </span>
                  </span>
                  {bar(r) !== null && (
                    <span className="mt-1 block h-1.5 rounded-full bg-primary/10" aria-hidden="true">
                      <span
                        className={cn(
                          "block h-full rounded-full",
                          Number(r.figure) < 0 ? "bg-muted-foreground/50" : "bg-primary/70",
                        )}
                        style={{ width: `${bar(r)}%` }}
                      />
                    </span>
                  )}
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      {top > 0 && (cut || all) && (
        <button
          type="button"
          className="text-xs text-primary hover:underline"
          onClick={() => setAll(!all)}
        >
          {all ? "Show the top five only" : "Show all"}
        </button>
      )}
      {t.more && <p className="text-xs text-muted-foreground">Only the largest 200 are shown.</p>}
    </div>
  );
}

export function Dashboard({ me }: { me?: CcMe }) {
  const { screen = "summary" } = useParams();
  const [f, set, sp] = useFilters();
  // R-27: every figure of the period in one file, prepared in the background (Downloads)
  const summary = async (format: ExportFormat) => {
    try {
      await ccApi.summaryFile(f, format);
      toast.success("The report is being prepared.", {
        description: "You will find the file under Downloads.",
        action: {
          label: "Open Downloads",
          onClick: () => window.location.assign("/control-center/downloads"),
        },
      });
    } catch (e) {
      toast.error(errorText(e));
    }
  };
  const q = useQuery({
    queryKey: ["cc", "dashboard", screen, f],
    queryFn: () => ccApi.dashboard(screen, f),
  });
  const d = q.data;
  const base =
    screen === "funnel" && d && typeof d.cards[0]?.value === "number"
      ? (d.cards[0].value as number)
      : undefined;
  return (
    <div className="space-y-6">
      <section className="cc-hero relative overflow-hidden rounded-3xl px-6 py-7 text-white md:px-9 md:py-9">
        <div
          className="pointer-events-none absolute -top-28 -end-20 h-80 w-80 rounded-full bg-white/10 blur-2xl"
          aria-hidden="true"
        />
        <div
          className="pointer-events-none absolute -bottom-40 start-1/4 h-80 w-80 rounded-full bg-emerald-300/20 blur-3xl"
          aria-hidden="true"
        />
        <div className="relative flex flex-wrap items-end justify-between gap-6">
          <div className="max-w-2xl space-y-3">
            <h1 className="text-white">Executive dashboard</h1>
            <p className="text-sm leading-6 text-white/80">
              Every number opens the records it is made of. A figure of the period is compared with the
              period just before it, of the same length; a figure of what stands now has no comparison.
              Test data is left out unless you ask for it.
            </p>
          </div>
          {me?.areas.overview?.export && (
            <div className="space-y-2.5" data-summary>
              <p className="max-w-xs text-xs leading-5 text-white">
                The executive summary: every figure of the period beside the period before.
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  className="bg-white text-primary shadow-sm hover:bg-white/90"
                  onClick={() => summary("xlsx")}
                >
                  <FileSpreadsheet className="me-1.5 h-4 w-4" aria-hidden="true" />
                  Prepare as Excel
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="border-white/40 bg-white/10 text-white hover:bg-white/20 hover:text-white"
                  onClick={() => summary("pdf")}
                >
                  <FileText className="me-1.5 h-4 w-4" aria-hidden="true" />
                  Prepare as PDF
                </Button>
              </div>
            </div>
          )}
        </div>
        {d && (
          <div className="relative mt-7 flex flex-wrap gap-2 text-xs">
            <span className="cc-chip">
              <CalendarDays className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Period:</span>{" "}
              <bdi className="font-semibold">
                {day(d.start)} – {day(d.end)}
              </bdi>
            </span>
            <span className="cc-chip">
              <span>Compared with:</span>{" "}
              <bdi>
                {day(d.previous_start)} – {day(d.previous_end)}
              </bdi>
            </span>
            <span className="cc-chip">
              <span>Days in UTC.</span>
            </span>
            <span className="cc-chip">
              <Clock3 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Worked out at:</span> <bdi>{when(d.at)}</bdi>
            </span>
          </div>
        )}
      </section>
      <div className="cc-card p-2">
        <nav className="grid grid-cols-2 gap-1 sm:grid-cols-4" aria-label="Dashboard screens">
          {SCREENS.map(([key, label]) => {
            const ScreenIcon = SCREEN_ICON[key] ?? LayoutDashboard;
            const on = key === screen;
            return (
              <Link
                key={key}
                to={`/control-center/dashboard/${key}${keep(sp)}`}
                aria-current={on ? "page" : undefined}
                className={cn(
                  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-xl px-3 py-2.5 text-sm transition-colors",
                  on
                    ? "bg-primary font-semibold text-primary-foreground shadow-sm"
                    : "text-foreground/70 hover:bg-muted hover:text-foreground",
                )}
              >
                <ScreenIcon className="h-4 w-4" aria-hidden="true" />
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-2 border-t border-border/70 px-3 pb-2 pt-4">
          <Filters f={f} set={set} shown={d} />
        </div>
      </div>
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {d.cards.map((c, i) => (
              <CardView
                key={c.key}
                c={c}
                sp={sp}
                screen={screen}
                base={base !== undefined && i > 0 ? base : undefined}
                previous={
                  d.previous_start && d.previous_end
                    ? { start: d.previous_start, end: d.previous_end }
                    : undefined
                }
              />
            ))}
          </div>
          {d.tables.length > 0 && (
            <div className="grid gap-4 md:grid-cols-2">
              {d.tables.map((t) => (
                <TableView key={t.key} t={t} sp={sp} screen={screen} />
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

const WHEN: Intl.DateTimeFormatOptions = {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
};
function when(v: string) {
  return plainDate(new Date(v).toLocaleString(undefined, WHEN));
}

function Cell({
  me,
  col,
  row,
  cols,
}: {
  me: CcMe;
  col: KpiColumn;
  row: (string | number | null)[];
  cols: KpiColumn[];
}) {
  const v = row[cols.indexOf(col)];
  if (v === null || v === "") return <span>—</span>;
  const at = (key: string) => {
    const i = cols.findIndex((c) => c.key === key);
    return i < 0 ? null : row[i];
  };
  switch (col.kind) {
    case "when":
      return <bdi>{when(String(v))}</bdi>;
    case "date":
      return <span>{day(String(v))}</span>;
    case "country":
      return <span translate="no">{countryName(String(v))}</span>;
    case "money": {
      const cur = at("currency");
      return <span dir="ltr">{cur ? money(String(v), String(cur)) : num(String(v))}</span>;
    }
    case "int":
    case "hours":
      return <span dir="ltr">{num(v)}</span>;
  }
  if (CODED.has(col.key)) {
    const text = codeWord(String(v));
    return <bdi translate={known(String(v)) ? undefined : "no"}>{text}</bdi>;
  }
  // a name opens its file when the role opens that part of the Control Center
  for (const idKey of NAME_ID[col.key] ?? []) {
    const id = at(idKey);
    const idCol = cols.find((c) => c.key === idKey);
    const file = idCol ? FILE_OF[idCol.kind] : undefined;
    if (id && file && opens(me, file[1])) {
      return (
        <Link to={`/control-center/${file[0]}/${id}`} className="hover:underline">
          <bdi translate="no">{String(v)}</bdi>
        </Link>
      );
    }
  }
  return <bdi translate="no">{String(v)}</bdi>;
}

export function KpiRecordsPage({ me }: { me: CcMe }) {
  const { key = "" } = useParams();
  const [f, set, sp] = useFilters();
  const offset = Math.max(0, Number(sp.get("offset") ?? 0) || 0);
  const dim = sp.get("dim") ?? undefined;
  const value = sp.get("value") ?? undefined;
  const from = sp.get("from") ?? "summary";
  const query: KpiQuery = { ...f, dim, value, offset, limit: PAGE };
  const q = useQuery({
    queryKey: ["cc", "kpi", key, query],
    queryFn: () => ccApi.kpiRecords(key, query),
  });
  const r = q.data;
  const exports = me.areas.overview?.export === true;
  const download = async () => {
    try {
      saveBlob(await ccApi.kpiCsv(key, query), `kpi-${key}.csv`);
    } catch (e) {
      if (!(e instanceof ApiError && e.code === EXPORT_QUEUED)) toast.error(errorText(e));
    }
  };
  const excel = async () => {
    try {
      await ccApi.kpiExcel(key, query);
      toast.success("The report is being prepared.", {
        description: "You will find the file under Downloads.",
        action: {
          label: "Open Downloads",
          onClick: () => window.location.assign("/control-center/downloads"),
        },
      });
    } catch (e) {
      toast.error(errorText(e));
    }
  };
  const shownCols = (r?.columns ?? []).filter(
    (c) => !ID_KINDS.has(c.kind) && !HIDDEN.has(c.key) && c.key !== "currency",
  );
  // opened as the period before: back to the period that was being looked at
  const backTo = `/control-center/dashboard/${from}${keep(
    sp.get("prev")
      ? new URLSearchParams({
          start: sp.get("back_start") ?? "",
          end: sp.get("back_end") ?? "",
          test: sp.get("test") ?? "",
        })
      : sp,
  )}`;
  return (
    <div className="space-y-6">
      <Link
        to={backTo}
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
      >
        <ArrowLeft className="h-4 w-4 rtl:rotate-180" />
        <span>Executive dashboard</span>
      </Link>
      <State q={q} />
      {r && (
        <>
          <PageHero>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h1 className="text-2xl font-semibold">
                  <span>{r.label}</span>{" "}
                  <span className="text-base text-muted-foreground" dir="ltr" translate="no">
                    ({r.kpi})
                  </span>
                </h1>
                <p className="text-sm text-muted-foreground mt-1 max-w-3xl">{r.words}</p>
              </div>
              {exports && (
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" onClick={download}>
                    Download the records
                  </Button>
                  <Button variant="outline" size="sm" onClick={excel}>
                    Prepare as Excel
                  </Button>
                </div>
              )}
            </div>
          </PageHero>
          {r.flow && <Filters f={f} set={set} shown={r} />}
          {r.flow ? (
            <p className="text-xs text-muted-foreground">
              <span>Period:</span>{" "}
              <bdi>
                {day(r.start)} – {day(r.end)}
              </bdi>
              {" · "}
              <span>Days in UTC.</span>
              {" · "}
              <span>Worked out at:</span> <bdi>{when(r.at)}</bdi>
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">
              <span>As it stands now: the period does not apply.</span>
              {" · "}
              <span>Worked out at:</span> <bdi>{when(r.at)}</bdi>
            </p>
          )}
          {r.definition && <Definition words={r.definition.description} d={r.definition} />}
          <div className="flex flex-wrap items-end gap-6">
            <div>
              <div className="text-xs text-muted-foreground">The figure</div>
              <div className="text-2xl font-semibold">
                <Amount v={r.value} unit={r.unit} />
              </div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">Records</div>
              <div className="text-2xl font-semibold" dir="ltr">
                {r.total.toLocaleString()}
              </div>
            </div>
          </div>
          {r.dim && (
            <Button variant="secondary" size="sm" onClick={() => set({ dim: null, value: null, offset: null })}>
              <span>Only:</span>{" "}
              {(() => {
                const v = r.dim_value === "-" ? null : r.dim_value;
                const [text, name] = valueText(r.dim, v, null);
                return <bdi translate={name ? "no" : undefined}>{text}</bdi>;
              })()}
              <span aria-hidden> ×</span>
            </Button>
          )}
          <State q={q} empty={r.rows.length === 0} />
          {r.rows.length > 0 && (
            <>
              <p className="text-sm text-muted-foreground">
                <span>Records shown:</span>{" "}
                <span dir="ltr">
                  {(offset + 1).toLocaleString()}–{(offset + r.rows.length).toLocaleString()} /{" "}
                  {r.total.toLocaleString()}
                </span>
              </p>
              <Table head={shownCols.map((c) => c.label)}>
                {r.rows.map((row, i) => (
                  <tr key={i} className="border-b last:border-0">
                    {shownCols.map((c) => (
                      <td key={c.key} className="py-2 pe-3 whitespace-nowrap">
                        <Cell me={me} col={c} row={row} cols={r.columns} />
                      </td>
                    ))}
                  </tr>
                ))}
              </Table>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => set({ offset: offset - PAGE > 0 ? String(offset - PAGE) : null })}
                >
                  Previous
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset + r.rows.length >= r.total}
                  onClick={() => set({ offset: String(offset + PAGE) })}
                >
                  Next
                </Button>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
