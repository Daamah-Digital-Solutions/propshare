/** S-45 (P5-3): statistics by category (REQ-014 … REQ-017, REQ-020, REQ-024). Every category
 * the platform records, counted; each count opens the very records it counts, and each record
 * opens its file. The filters live in the address, so a count can be shared and Back returns. */
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ccApi,
  type CcArea,
  type CcMe,
  type StatCategory,
  type StatGroup,
  type StatQuery,
  type StatRow,
} from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { day, KYC_LABEL, word } from "./fileFormat";
import { Figure, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const PAGE = 100;

const GROUPS: [string, string][] = [
  ["Properties", "Properties"],
  ["Parties", "Parties"],
  ["Investments", "Investments and holdings"],
  ["Markets", "Markets"],
  ["Finance", "Finance"],
  ["After-sales", "After-sales"],
  ["Service", "Service"],
];

/** The categories' names, as the server gives them. */
const TITLE: Record<string, string> = {
  properties: "Properties",
  investors: "Investors",
  developers: "Developers",
  owners: "Property owners",
  brokers: "Brokers",
  providers: "Liquidity providers",
  holdings: "Holdings (units held)",
  investments: "Purchases",
  plans: "Installment plans",
  offers: "Secondary market offers",
  trades: "Secondary market trades",
  liquidity: "Liquidity requests",
  wallets: "Wallets",
  payments: "Payments",
  withdrawals: "Withdrawals",
  certificates: "Certificates",
  requests: "Support requests",
};

/** What each category counts, in words (the server's, kept here so the page is translated). */
const WORDS: Record<string, string> = {
  properties:
    "Every listing: the platform's own in any state, an owner's once approved and not declined. The period is when the listing was created.",
  investors:
    "Open accounts with the investor role, staff accounts left out (K-01), by identity check. The period is when they signed up.",
  developers: "Every saved developer. The period is when it was saved.",
  owners: "Everyone with the owner role or a listing they created. The period is when they signed up.",
  brokers:
    "Everyone with the broker role, a broker code, a referral, a lead or a commission (the brokers list). The period is when they signed up.",
  providers: "Everyone with the liquidity provider role or a position. The period is when they signed up.",
  holdings:
    "Each person's units of each property held today (more than zero), however they came to them. Not dated.",
  investments: "Every purchase from a listing, in every state. Installment plans are counted on their own.",
  plans: "Every installment plan, in every state. The period is when it was made.",
  offers: "Every offer put on the secondary market, in every state.",
  trades: "Every trade. The country is the buyer's; the parties are buyers and sellers, each once.",
  liquidity: "Every exit request to the liquidity providers; an open one past its time is expired.",
  wallets: "Every wallet: with money held for a withdrawal, with a balance, or empty.",
  payments: "Every payment made by card, bank transfer or crypto, in every state.",
  withdrawals: "Every withdrawal asked for, in every state.",
  certificates: "Every certificate issued: valid, superseded or revoked. The period is when it was issued.",
  requests:
    "Every support request. The parties are the members who asked (a request sent without an account has none).",
};

const ACTIVE: Record<string, string> = {
  developers: "A listing of theirs sold units in the period (a purchase or a plan started).",
  owners: "A listing of theirs sold units in the period.",
  brokers: "A referral or a commission in the period.",
  providers: "Took a position in the period.",
};

const STATE: Record<string, string> = {
  draft: "Draft",
  under_review: "Under review",
  active: "Active",
  funded: "Funded",
  closed: "Closed",
  pending: "Pending",
  submitted: "Submitted",
  verified: "Verified",
  rejected: "Rejected",
  none: "Not started",
  confirmed: "Confirmed",
  completed: "Completed",
  cancelled: "Cancelled",
  expired: "Expired",
  pending_payment: "Awaiting payment",
  defaulted: "Defaulted",
  sold: "Sold",
  open: "Open",
  filled: "Filled",
  held: "Money held for a withdrawal",
  with_balance: "With a balance",
  empty: "Empty",
  requires_action: "Needs action",
  succeeded: "Succeeded",
  failed: "Failed",
  pending_review: "Awaiting review",
  approved: "Approved",
  processing: "Processing",
  returned: "Returned",
  valid: "Valid",
  superseded: "Superseded",
  revoked: "Revoked",
  in_progress: "In progress",
  waiting_user: "Waiting for the member",
  resolved: "Resolved",
};

const BY: [keyof typeof BY_LABEL, string][] = [
  ["state", "By state"],
  ["country", "By country"],
  ["month", "By month"],
];
const BY_LABEL = { state: "State", country: "Country", month: "Month" };

/** Where a record's file is, and the part of the Control Center that opens it. */
const FILE: Record<string, [string, CcArea]> = {
  property: ["properties", "properties"],
  investor: ["investors", "parties"],
  developer: ["developers", "properties"],
  owner: ["owners", "properties"],
  broker: ["brokers", "parties"],
  provider: ["providers", "parties"],
  trade: ["secondary/trades", "after_sales"],
};

const opens = (me: CcMe, area: CcArea) => (me.areas[area]?.access ?? "none") !== "none";

function valueText(by: "state" | "country" | "month", v: string | null, key = ""): string {
  if (v === null) return "Not given";
  // the identity check in the Investors screen's words
  if (by === "state" && key === "investors") return KYC_LABEL[v] ?? word(v);
  if (by === "state") return STATE[v] ?? word(v);
  if (by === "country") return countryName(v);
  return v;
}

/** The period and the test switch, read from (and written to) the address. */
type SetFilters = (p: Record<string, string | null>) => void;

function useFilters(): [StatQuery, SetFilters, URLSearchParams] {
  const [sp, setSp] = useSearchParams();
  const f: StatQuery = {
    start: sp.get("start") ?? undefined,
    end: sp.get("end") ?? undefined,
    includeTest: sp.get("test") === "1",
  };
  const set = (p: Record<string, string | null>) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(p)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setSp(next, { replace: false });
  };
  return [f, set, sp];
}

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

function Filters({ f, set }: { f: StatQuery; set: SetFilters }) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="text-sm space-y-1">
        <span className="block text-muted-foreground">From</span>
        <Input
          type="date"
          className="w-44"
          value={f.start ?? ""}
          onChange={(e) => set({ start: e.target.value || null, offset: null })}
        />
      </label>
      <label className="text-sm space-y-1">
        <span className="block text-muted-foreground">To</span>
        <Input
          type="date"
          className="w-44"
          value={f.end ?? ""}
          onChange={(e) => set({ end: e.target.value || null, offset: null })}
        />
      </label>
      <label className="flex items-center gap-2 text-sm pb-2">
        <input
          type="checkbox"
          checked={f.includeTest === true}
          onChange={(e) => set({ test: e.target.checked ? "1" : null, offset: null })}
        />
        Show test data
      </label>
      {(f.start || f.end) && (
        <Button variant="ghost" size="sm" onClick={() => set({ start: null, end: null, offset: null })}>
          All time
        </Button>
      )}
    </div>
  );
}

function Num({ n }: { n: number }) {
  return <span dir="ltr">{n.toLocaleString()}</span>;
}

function Card({ c, sp, period }: { c: StatCategory; sp: URLSearchParams; period: boolean }) {
  return (
    <div className="rounded-lg border p-4 space-y-2">
      <div className="flex items-baseline justify-between gap-2">
        <Link to={`/control-center/stats/${c.key}${keep(sp)}`} className="font-medium hover:underline">
          {TITLE[c.key] ?? c.title}
        </Link>
        <Link to={`/control-center/stats/${c.key}${keep(sp)}`} className="text-2xl font-semibold hover:underline">
          <Num n={c.total} />
        </Link>
      </div>
      {c.parties !== null && (
        <p className="text-sm text-muted-foreground">
          <span>Different people:</span> <Num n={c.parties} />
        </p>
      )}
      {c.active_words && (
        <p className="text-sm text-muted-foreground">
          <span>Active in the period:</span>{" "}
          {period && c.active !== null ? <Num n={c.active} /> : <span>Choose a period to see it.</span>}
        </p>
      )}
      {period && !c.dated && <p className="text-xs text-muted-foreground">Not dated: the period does not apply.</p>}
    </div>
  );
}

export function StatsOverview() {
  const [f, set, sp] = useFilters();
  const q = useQuery({ queryKey: ["cc", "stats", f], queryFn: () => ccApi.stats(f) });
  const period = Boolean(f.start && f.end);
  const cats = q.data?.categories ?? [];
  return (
    <div className="space-y-6">
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Statistics by category</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Every category the platform records, counted. Click a count to see the records it counts; each record opens
            its file. People are counted once in each count.
          </p>
        </div>
      </PageHero>
      <Filters f={f} set={set} />
      <State q={q} empty={q.data !== undefined && cats.length === 0} />
      {GROUPS.map(([g, label]) => {
        const mine = cats.filter((c) => c.group === g);
        if (mine.length === 0) return null;
        return (
          <section key={g} className="space-y-3">
            <h2 className="text-lg font-semibold">{label}</h2>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {mine.map((c) => (
                <Card key={c.key} c={c} sp={sp} period={period} />
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

function Breakdown({
  by,
  groups,
  chosen,
  pick,
  cut,
  catKey,
}: {
  by: "state" | "country" | "month";
  groups: StatGroup[];
  chosen: string | null;
  pick: (v: string | null) => void;
  cut: boolean;
  catKey: string;
}) {
  return (
    <div className="rounded-lg border p-3 space-y-2">
      <h3 className="font-medium">{BY.find(([b]) => b === by)?.[1]}</h3>
      {groups.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing here yet.</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {groups.map((g) => {
            const v = g.value ?? "-";
            const on = chosen === v;
            return (
              <li key={v}>
                <button
                  type="button"
                  onClick={() => pick(on ? null : v)}
                  className={`flex w-full justify-between gap-3 rounded px-2 py-1 text-start hover:bg-muted ${on ? "bg-muted font-medium" : ""}`}
                  aria-pressed={on}
                >
                  <span translate={by !== "state" && g.value !== null ? "no" : undefined}>
                    {valueText(by, g.value, catKey)}
                  </span>
                  <Num n={g.count} />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {cut && <p className="text-xs text-muted-foreground">Only the largest 200 are shown.</p>}
    </div>
  );
}

/** A member or a listing: a link to their file when the role opens it, else the name. */
function FileLink({ to, text, open }: { to: string | null; text: string | null; open: boolean }) {
  if (!to || !text) return <span>—</span>;
  const name = <bdi translate="no">{text}</bdi>;
  if (!open) return name;
  return (
    <Link to={`/control-center/${to}`} className="hover:underline">
      {name}
    </Link>
  );
}

function RecordLink({ r, me }: { r: StatRow; me: CcMe }) {
  const text = r.label || r.id;
  const file = r.record_kind ? FILE[r.record_kind] : undefined;
  if (file && opens(me, file[1])) {
    return (
      <Link to={`/control-center/${file[0]}/${r.id}`} className="font-medium hover:underline">
        <bdi translate="no">{text}</bdi>
      </Link>
    );
  }
  return <bdi translate="no">{text}</bdi>;
}

export function StatsCategory({ me }: { me: CcMe }) {
  const { key = "" } = useParams();
  const [f, set, sp] = useFilters();
  const chosen = {
    state: sp.get("state"),
    country: sp.get("country"),
    month: sp.get("month"),
  };
  const offset = Math.max(0, Number(sp.get("offset") ?? 0) || 0);
  const narrowed: StatQuery = {
    ...f,
    state: chosen.state ?? undefined,
    country: chosen.country ?? undefined,
    month: chosen.month ?? undefined,
  };
  // each breakdown counts the records with the values chosen in the others
  const q = useQuery({
    queryKey: ["cc", "stats", key, narrowed],
    queryFn: () => ccApi.statsCategory(key, narrowed),
  });
  const rq: StatQuery = { ...narrowed, offset };
  const rows = useQuery({ queryKey: ["cc", "stats", key, "rows", rq], queryFn: () => ccApi.statsRows(key, rq) });
  const d = q.data;
  const r = rows.data;
  const period = Boolean(f.start && f.end);
  const picked = (Object.entries(chosen) as ["state" | "country" | "month", string | null][]).filter(
    ([, v]) => v !== null,
  );
  return (
    <div className="space-y-6">
      <Link
        to={`/control-center/stats${keep(sp)}`}
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
      >
        <ArrowLeft className="h-4 w-4 rtl:rotate-180" />
        <span>Statistics by category</span>
      </Link>
      <State q={q} />
      {d && (
        <>
          <PageHero>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h1 className="text-2xl font-semibold">{TITLE[d.key] ?? d.title}</h1>
                <p className="text-sm text-muted-foreground mt-1 max-w-3xl">{WORDS[d.key] ?? d.words}</p>
              </div>
              {d.screen && (
                <Button asChild variant="outline" size="sm">
                  <Link to={`/control-center/${d.screen}`}>Open its own list</Link>
                </Button>
              )}
            </div>
          </PageHero>
          <Filters f={f} set={set} />
          <div className="grid gap-3 sm:grid-cols-3">
            <Figure label="Records" value={<Num n={d.total} />} />
            {d.parties !== null && <Figure label="Different people" value={<Num n={d.parties} />} />}
            {d.active_words && (
              <Figure
                label="Active in the period"
                value={period && d.active !== null ? <Num n={d.active} /> : "—"}
              />
            )}
          </div>
          {d.active_words && (
            <p className="text-xs text-muted-foreground">
              <span>Active means:</span> <span>{ACTIVE[d.key] ?? d.active_words}</span>
              {!period && <span> Choose a period to see it.</span>}
            </p>
          )}
          <div className="grid gap-3 md:grid-cols-3">
            {BY.filter(([by]) => d.breakdown[by] !== undefined).map(([by]) => (
              <Breakdown
                key={by}
                by={by}
                groups={d.breakdown[by] ?? []}
                chosen={chosen[by]}
                pick={(v) => set({ [by]: v, offset: null })}
                cut={d.cut.includes(by)}
                catKey={d.key}
              />
            ))}
          </div>
          <section className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold">Records</h2>
              {picked.map(([by, v]) => (
                <Button key={by} variant="secondary" size="sm" onClick={() => set({ [by]: null, offset: null })}>
                  <span>{BY_LABEL[by]}:</span>{" "}
                  <span translate={by === "state" || v === "-" ? undefined : "no"}>
                    {valueText(by, v === "-" ? null : v, d.key)}
                  </span>
                  <span aria-hidden> ×</span>
                </Button>
              ))}
            </div>
            <State q={rows} empty={r !== undefined && r.rows.length === 0} />
            {r && r.rows.length > 0 && (
              <>
                <p className="text-sm text-muted-foreground">
                  <span>Records shown:</span>{" "}
                  <span dir="ltr">
                    {(offset + 1).toLocaleString()}–{(offset + r.rows.length).toLocaleString()} /{" "}
                    {r.total.toLocaleString()}
                  </span>
                </p>
                <Table head={["Record", "Member", "Property", "State", "Country", "Date (UTC)"]}>
                  {r.rows.map((x) => (
                    <tr key={x.id} className="border-b last:border-0">
                      <td className="py-2 pe-3">
                        <RecordLink r={x} me={me} />
                      </td>
                      <td className="py-2 pe-3">
                        <FileLink
                          to={x.party && `investors/${x.party.id}`}
                          text={x.party && (x.party.name || x.party.email || x.party.id)}
                          open={opens(me, "parties")}
                        />
                      </td>
                      <td className="py-2 pe-3">
                        <FileLink
                          to={x.property && `properties/${x.property.id}`}
                          text={x.property && (x.property.title || x.property.id)}
                          open={opens(me, "properties")}
                        />
                      </td>
                      <td className="py-2 pe-3">{x.state === null ? "—" : valueText("state", x.state, d.key)}</td>
                      <td className="py-2 pe-3" translate="no">
                        {x.country ? countryName(x.country) : "—"}
                      </td>
                      <td className="py-2 pe-3">{day(x.at)}</td>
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
          </section>
        </>
      )}
    </div>
  );
}
