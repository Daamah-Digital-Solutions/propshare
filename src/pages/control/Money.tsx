/** S-38: client money, the parties' dues and the platform's revenue, each on its own. */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Input } from "@/components/ui/input";
import { ccApi, type MoneyFilters, type RevenueLine } from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { REVENUE_WORD, usd } from "./fileFormat";
import { Figure, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

function Lines({
  title,
  lines,
  total,
}: {
  title: string;
  lines: RevenueLine[];
  total?: string;
}) {
  if (lines.length === 0 && total === undefined) return null;
  return (
    <div className="space-y-1">
      <h3 className="text-sm font-medium">{title}</h3>
      {lines.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing in this period.</p>
      ) : (
        <Table head={["Kind", "Lines", "Amount"]}>
          {lines.map((l) => (
            <tr key={l.kind} className={row}>
              <td className={cell}>{REVENUE_WORD[l.kind] ?? l.kind}</td>
              <td className={cell} dir="ltr">
                {l.count}
              </td>
              <td className={cell} dir="ltr">
                {usd(l.amount)}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {total !== undefined && (
        <p className="text-sm">
          <span>Total:</span> <span dir="ltr">{usd(total)}</span>
        </p>
      )}
    </div>
  );
}

export default function Money() {
  const [f, setF] = useState<MoneyFilters>({});
  const q = useQuery({
    queryKey: ["cc", "money", f],
    queryFn: () => ccApi.money(f),
  });
  const d = q.data;
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Client money and revenue</h1>
        <p className="text-xs text-muted-foreground">
          Three amounts kept apart, never added together: the members' money held
          on the platform, what is owed to parties and is in no wallet yet, and
          the platform's own revenue. Amounts are in USD.
        </p>
      </PageHero>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={f.includeTest === true}
          onChange={(e) => setF({ ...f, includeTest: e.target.checked })}
        />
        Show test data
      </label>
      <State q={q} />
      {d && (
        <>
          <section className="space-y-2">
            <h2 className="text-lg font-medium">Client money (now)</h2>
            <div className="grid gap-3 sm:grid-cols-3">
              <Figure
                label="Available in wallets"
                value={<span dir="ltr">{usd(d.client_money.available)}</span>}
              />
              <Figure
                label="Held for withdrawals not finished"
                value={<span dir="ltr">{usd(d.client_money.held)}</span>}
              />
              <Figure
                label="Total"
                value={<span dir="ltr">{usd(d.client_money.total)}</span>}
              />
            </div>
          </section>

          <section className="space-y-2">
            <h2 className="text-lg font-medium">
              Owed to parties, in no wallet yet (now)
            </h2>
            <Table head={["Owed for", "How many", "Amount"]}>
              {(
                [
                  ["transfers", "Amounts sent by transfer, not delivered yet"],
                  ["gifts", "Cash gifts held until they are given"],
                ] as const
              ).map(([k, label]) => (
                <tr key={k} className={row}>
                  <td className={cell}>{label}</td>
                  <td className={cell} dir="ltr">
                    {d.dues[k].count}
                  </td>
                  <td className={cell} dir="ltr">
                    {usd(d.dues[k].amount)}
                  </td>
                </tr>
              ))}
            </Table>
            <p className="text-sm">
              <span>Total:</span> <span dir="ltr">{usd(d.dues.total)}</span>
            </p>
            <p className="text-sm">
              <span>Family members' returns kept until they verify:</span>{" "}
              <span dir="ltr">
                {usd(d.promised_from_wallets.family_returns.amount)} (
                {d.promised_from_wallets.family_returns.count})
              </span>
            </p>
            <p className="text-xs text-muted-foreground">
              This money is still in the family owner's wallet, so it is part of
              client money and not added to the total above.
            </p>
            <p className="text-xs text-muted-foreground">
              Broker commissions are paid to the wallet at once and owners are
              not settled through the platform: neither has amounts owed here.
            </p>
          </section>

          <section className="space-y-4">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <h2 className="text-lg font-medium">The platform's revenue</h2>
              <div className="flex flex-wrap items-end gap-3">
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">From</span>
                  <Input
                    type="date"
                    value={f.start ?? ""}
                    onChange={(e) =>
                      setF({ ...f, start: e.target.value || undefined })
                    }
                  />
                </label>
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">To</span>
                  <Input
                    type="date"
                    value={f.end ?? ""}
                    onChange={(e) =>
                      setF({ ...f, end: e.target.value || undefined })
                    }
                  />
                </label>
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-4">
              <Figure
                label="Fees earned"
                value={<span dir="ltr">{usd(d.revenue.earned_total)}</span>}
              />
              <Figure
                label="Given away"
                value={<span dir="ltr">{usd(d.revenue.given_away_total)}</span>}
              />
              <Figure
                label="Net revenue"
                value={<span dir="ltr">{usd(d.revenue.net)}</span>}
              />
              <Figure
                label="Net after promotions"
                value={
                  <span dir="ltr">{usd(d.revenue.net_after_promotions)}</span>
                }
              />
            </div>
            <div
              className={cn(
                "rounded-md border p-3 text-sm",
                d.revenue.checks.ok
                  ? "border-emerald-300"
                  : "border-destructive text-destructive",
              )}
            >
              {d.revenue.checks.ok ? (
                <span>No revenue line is counted twice.</span>
              ) : (
                <div className="space-y-1">
                  {d.revenue.checks.lines_twice > 0 && (
                    <p>
                      <span>Revenue lines that appear twice:</span>{" "}
                      <span dir="ltr">{d.revenue.checks.lines_twice}</span>
                    </p>
                  )}
                  {d.revenue.checks.counted_twice > 0 && (
                    <p>
                      <span>
                        Fees counted both from the wallet and from the purchase
                        or down payment:
                      </span>{" "}
                      <span dir="ltr">
                        {d.revenue.checks.counted_twice} (
                        {usd(d.revenue.checks.counted_twice_amount)})
                      </span>
                    </p>
                  )}
                </div>
              )}
            </div>
            <Lines title="Fees earned" lines={d.revenue.earned} />
            <Lines title="Given away" lines={d.revenue.given_away} />
            <Lines
              title="Promotions the platform bore"
              lines={d.revenue.promotions}
              total={d.revenue.promotions_total}
            />
            {d.revenue.other.length > 0 && (
              <Lines title="Other kinds" lines={d.revenue.other} />
            )}
          </section>
        </>
      )}
    </div>
  );
}
