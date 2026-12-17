/**
 * S-11 investor file, the remaining tabs (P3-3): certificates, exit requests, wallet, transfers
 * gifts and family, bank accounts and withdrawals, support, and the audit trail.
 */
import { Badge } from "@/components/ui/badge";
import type {
  FilePerson,
  InvestorAudit,
  InvestorCertificates,
  InvestorExits,
  InvestorPayouts,
  InvestorSupport,
  InvestorTransfers,
  InvestorWallet,
} from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { day, usd, useTab, word } from "./fileFormat";
import { Figure, Shown, State, Table } from "./fileParts";

/** A certificate is final once its purchase is paid in full, provisional before. */
const CERT_STATE: Record<string, string> = { final: "Final", provisional: "Provisional" };

const cell = "py-2 pe-4";
const row = "border-b last:border-0";

function Who({ p }: { p: FilePerson | null }) {
  if (!p) return <>—</>;
  return <bdi translate="no">{p.name || p.email || p.id || "—"}</bdi>;
}

export function Certificates({ id }: { id: string }) {
  const q = useTab<InvestorCertificates>(id, "certificates");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d?.certificates.length === 0} />
      {d && d.certificates.length > 0 && (
        <>
          <Figure label="Valid certificates" value={d.valid} />
          <Table head={["Number", "Property", "Units", "Share", "Value", "State", "Issued (UTC)", "Verified"]}>
            {d.certificates.map((c) => (
              <tr key={c.id} className={row}>
                <td className={cell} translate="no">
                  <bdi>{c.number}</bdi>
                </td>
                <td className={cell}>
                  <bdi>{c.property_title}</bdi>
                </td>
                <td className={cell}>{c.units}</td>
                <td className={cell} dir="ltr">
                  {c.ownership}
                </td>
                <td className={cell}>{usd(c.value)}</td>
                <td className={cell}>
                  {c.status === "valid" ? word(c.status) : <Badge variant="outline">{word(c.status)}</Badge>}
                  {c.payment_status && (
                    <>
                      <span> · </span>
                      {CERT_STATE[c.payment_status] ?? word(c.payment_status)}
                    </>
                  )}
                  {c.revocation_reason && <div className="text-xs text-muted-foreground">{c.revocation_reason}</div>}
                </td>
                <td className={`${cell} whitespace-nowrap`}>{day(c.issued_at)}</td>
                <td className={cell}>
                  {c.verifications}
                  {c.last_verified_at && (
                    <>
                      <span> · </span>
                      {day(c.last_verified_at)}
                    </>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function Exits({ id }: { id: string }) {
  const q = useTab<InvestorExits>(id, "exits");
  const d = q.data;
  const none = d !== undefined && d.listings.length === 0 && d.liquidity_requests.length === 0;
  return (
    <div className="space-y-4">
      <State q={q} empty={none} />
      {d && d.listings.length > 0 && (
        <>
          <h3 className="font-medium">Secondary market listings</h3>
          <Table head={["Listed (UTC)", "Property", "Units", "Sold", "Price per unit", "State", "Closed (UTC)"]}>
            {d.listings.map((x) => (
              <tr key={x.id} className={row}>
                <td className={`${cell} whitespace-nowrap`}>{day(x.created_at)}</td>
                <td className={cell}>
                  <bdi>{x.property_title ?? "—"}</bdi>
                  {x.plan && <span className="text-xs text-muted-foreground"> · {word("plan")}</span>}
                </td>
                <td className={cell}>{x.units}</td>
                <td className={cell}>{x.sold}</td>
                <td className={cell}>{usd(x.price_per_unit)}</td>
                <td className={cell}>{word(x.status)}</td>
                <td className={`${cell} whitespace-nowrap`}>{day(x.sold_at ?? x.cancelled_at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
      {d && d.liquidity_requests.length > 0 && (
        <>
          <h3 className="font-medium pt-2">Requests to the liquidity provider</h3>
          <Table head={["Asked (UTC)", "Property", "Units", "Filled", "Gross", "Liquidity fee", "Net for the units asked", "State"]}>
            {d.liquidity_requests.map((r) => (
              <tr key={r.id} className={row}>
                <td className={`${cell} whitespace-nowrap`}>{day(r.created_at)}</td>
                <td className={cell}>
                  <bdi>{r.property_title ?? "—"}</bdi>
                  {r.plan && <span className="text-xs text-muted-foreground"> · {word("plan")}</span>}
                </td>
                <td className={cell}>{r.units}</td>
                <td className={cell}>{r.filled}</td>
                <td className={cell}>{usd(r.gross)}</td>
                <td className={cell}>{usd(r.liquidity_fee)}</td>
                <td className={cell}>{usd(r.seller_net)}</td>
                <td className={cell}>{word(r.status)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function Wallet({ id }: { id: string }) {
  const q = useTab<InvestorWallet>(id, "wallet");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d !== undefined && !d.wallet && d.entries.length === 0} />
      {d?.wallet && (
        <div className="grid gap-3 sm:grid-cols-4">
          <Figure label="Balance" value={usd(d.wallet.balance)} />
          <Figure label="Pending" value={usd(d.wallet.pending)} />
          <Figure label="Invested from the wallet" value={usd(d.wallet.invested)} />
          <Figure label="Returns received" value={usd(d.wallet.returns)} />
        </div>
      )}
      {d && d.entries.length > 0 && (
        <>
          <Shown shown={d.entries.length} total={d.total} />
          <Table head={["Date (UTC)", "Type", "Amount", "State", "Details"]}>
            {d.entries.map((t) => (
              <tr key={t.id} className={row}>
                <td className={`${cell} whitespace-nowrap`}>{day(t.at)}</td>
                <td className={cell}>{word(t.type)}</td>
                <td className={cell} dir="ltr">
                  {usd(t.amount)}
                </td>
                <td className={cell}>{word(t.status)}</td>
                <td className={cell}>
                  <bdi translate="no">{t.description ?? "—"}</bdi>
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function Transfers({ id }: { id: string }) {
  const q = useTab<InvestorTransfers>(id, "transfers");
  const d = q.data;
  const none =
    d !== undefined &&
    d.transfers.length === 0 &&
    d.gifts.length === 0 &&
    d.family.length === 0 &&
    d.family_moves.length === 0;
  return (
    <div className="space-y-4">
      <State q={q} empty={none} />
      {d && d.transfers.length > 0 && (
        <>
          <h3 className="font-medium">Transfers</h3>
          <Table head={["Date (UTC)", "Reference", "Direction", "Other party", "What", "Amount", "Fee", "State"]}>
            {d.transfers.map((t) => (
              <tr key={t.id} className={row}>
                <td className={`${cell} whitespace-nowrap`}>{day(t.created_at)}</td>
                <td className={cell} translate="no">
                  <bdi>{t.reference}</bdi>
                </td>
                <td className={cell}>{word(t.direction)}</td>
                <td className={cell}>
                  <Who p={t.other} />
                </td>
                <td className={cell}>
                  {word(t.asset)}
                  {t.property_title && (
                    <>
                      <span> · </span>
                      <bdi>{t.property_title}</bdi>
                    </>
                  )}
                  {t.units ? <span dir="ltr"> · {t.units}</span> : null}
                </td>
                <td className={cell}>{usd(t.amount)}</td>
                <td className={cell}>{usd(t.fee)}</td>
                <td className={cell}>
                  {word(t.status)}
                  {t.closed_reason && <div className="text-xs text-muted-foreground">{t.closed_reason}</div>}
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
      {d && d.gifts.length > 0 && (
        <>
          <h3 className="font-medium pt-2">Scheduled gifts</h3>
          <Table head={["On (UTC)", "Direction", "Other party", "What", "Amount", "State"]}>
            {d.gifts.map((g) => (
              <tr key={g.id} className={row}>
                <td className={`${cell} whitespace-nowrap`}>{day(g.scheduled_for)}</td>
                <td className={cell}>{word(g.direction)}</td>
                <td className={cell}>
                  <Who p={g.other} />
                </td>
                <td className={cell}>
                  {word(g.asset)}
                  {g.property_title && (
                    <>
                      <span> · </span>
                      <bdi>{g.property_title}</bdi>
                    </>
                  )}
                  {g.units ? <span dir="ltr"> · {g.units}</span> : null}
                </td>
                <td className={cell}>{g.amount ? usd(g.amount) : "—"}</td>
                <td className={cell}>
                  {word(g.status)}
                  {g.failure_reason && <div className="text-xs text-muted-foreground">{g.failure_reason}</div>}
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
      {d && d.family.length > 0 && (
        <>
          <h3 className="font-medium pt-2">Family</h3>
          <ul className="text-sm space-y-1">
            {d.family.map((g) => (
              <li key={g.id} className="flex flex-wrap items-center gap-2">
                <bdi translate="no">{g.name}</bdi>
                <Badge variant="secondary">{g.owner ? "Owner" : "Member"}</Badge>
                <span className="text-muted-foreground">
                  <span>Members</span> <span>{g.members}</span>
                </span>
              </li>
            ))}
          </ul>
          {d.family_moves.length > 0 && (
            <Table head={["Date (UTC)", "From", "To", "Property", "Units", "Fee", "State"]}>
              {d.family_moves.map((m) => (
                <tr key={m.id} className={row}>
                  <td className={`${cell} whitespace-nowrap`}>{day(m.created_at)}</td>
                  <td className={cell}>
                    <bdi translate="no">{m.from ?? "—"}</bdi>
                  </td>
                  <td className={cell}>
                    <bdi translate="no">{m.to ?? "—"}</bdi>
                  </td>
                  <td className={cell}>
                    <bdi>{m.property_title ?? "—"}</bdi>
                  </td>
                  <td className={cell}>{m.units}</td>
                  <td className={cell}>{usd(m.fee)}</td>
                  <td className={cell}>{word(m.status)}</td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}

export function Payouts({ id, marked }: { id: string; marked?: string | null }) {
  // the server adds the marked withdrawal when it is older than the newest shown
  const q = useTab<InvestorPayouts>(id, "payouts", marked ? { withdrawal: marked } : {});
  const d = q.data;
  // the withdrawal a search opened the file at, and the account it went to
  const markedAccount = d?.withdrawals.find((w) => w.id === marked)?.account_id ?? null;
  const mark = (on: boolean) => (on ? `${row} bg-primary/10` : row);
  const none =
    d !== undefined &&
    d.bank_accounts.length === 0 &&
    d.crypto_wallets.length === 0 &&
    !d.stripe &&
    d.withdrawals.length === 0;
  return (
    <div className="space-y-4">
      <State q={q} empty={none} />
      {d && (d.bank_accounts.length > 0 || d.crypto_wallets.length > 0) && (
        <>
          <h3 className="font-medium">Saved accounts</h3>
          <Table head={["Account", "Holder", "Country", "Currency", "Added (UTC)", "Paid withdrawals", "Last used (UTC)"]}>
            {d.bank_accounts.map((b) => (
              <tr key={b.id} className={mark(b.id === markedAccount)} aria-current={b.id === markedAccount || undefined}>
                <td className={cell}>
                  <bdi translate="no">{b.label || b.bank_name}</bdi>
                  {b.default && (
                    <Badge variant="secondary" className="ms-2">
                      Default
                    </Badge>
                  )}
                  <div className="text-xs text-muted-foreground" dir="ltr" translate="no">
                    {[b.number, b.swift].filter(Boolean).join(" · ")}
                  </div>
                </td>
                <td className={cell}>
                  <bdi translate="no">{b.holder}</bdi>
                </td>
                <td className={cell}>{b.country ? (b.country.length === 2 ? countryName(b.country) : b.country) : "—"}</td>
                <td className={cell} translate="no">
                  {b.currency}
                </td>
                <td className={`${cell} whitespace-nowrap`}>{day(b.added_at)}</td>
                <td className={cell}>{b.withdrawals}</td>
                <td className={`${cell} whitespace-nowrap`}>{day(b.last_used_at)}</td>
              </tr>
            ))}
            {d.crypto_wallets.map((c) => (
              <tr key={c.id} className={mark(c.id === markedAccount)} aria-current={c.id === markedAccount || undefined}>
                <td className={cell}>
                  <bdi translate="no">{c.label || c.network}</bdi>
                  {c.default && (
                    <Badge variant="secondary" className="ms-2">
                      Default
                    </Badge>
                  )}
                  <div className="text-xs text-muted-foreground" dir="ltr" translate="no">
                    {c.network} · {c.address}
                  </div>
                </td>
                <td className={cell}>—</td>
                <td className={cell}>—</td>
                <td className={cell}>{word("crypto")}</td>
                <td className={`${cell} whitespace-nowrap`}>{day(c.added_at)}</td>
                <td className={cell}>{c.withdrawals}</td>
                <td className={`${cell} whitespace-nowrap`}>{day(c.last_used_at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
      {d?.stripe && (
        <p className="text-sm">
          <span>Bank linked through Stripe</span>
          <span> · </span>
          {word(d.stripe.status)}
          <span> · </span>
          <span>{d.stripe.payouts_enabled ? "Payouts on" : "Payouts off"}</span>
        </p>
      )}
      {d && d.withdrawals.length > 0 && (
        <>
          <h3 className="font-medium pt-2">Withdrawals</h3>
          <Shown shown={d.withdrawals.length} total={d.total} />
          <Table
            head={["Reference", "Asked (UTC)", "Amount", "Fee", "Method", "Account used", "Bank reference", "State", "Paid (UTC)"]}
          >
            {d.withdrawals.map((w) => (
              <tr key={w.id} className={mark(w.id === marked)} aria-current={w.id === marked || undefined}>
                <td className={cell} translate="no">
                  <bdi>{w.reference ?? "—"}</bdi>
                </td>
                <td className={`${cell} whitespace-nowrap`}>{day(w.created_at)}</td>
                <td className={cell}>{usd(w.amount)}</td>
                <td className={cell}>{usd(w.fee)}</td>
                <td className={cell}>
                  {word(w.method)}
                  <span> · </span>
                  {word(w.speed)}
                </td>
                <td className={cell}>
                  <bdi translate="no">{w.account ?? "—"}</bdi>
                </td>
                <td className={cell} translate="no">
                  <bdi>{w.bank_reference ?? "—"}</bdi>
                </td>
                <td className={cell}>
                  {word(w.status)}
                  {w.failure_reason && <div className="text-xs text-muted-foreground">{w.failure_reason}</div>}
                </td>
                <td className={`${cell} whitespace-nowrap`}>{day(w.completed_at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function Support({ id }: { id: string }) {
  const q = useTab<InvestorSupport>(id, "support");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d?.tickets.length === 0} />
      {d && d.tickets.length > 0 && (
        <>
          <Figure label="Open tickets" value={d.open} />
          <Shown shown={d.tickets.length} total={d.total} />
          <Table head={["Ticket", "Opened (UTC)", "Subject", "Priority", "State", "Assigned to", "Outcome"]}>
            {d.tickets.map((t) => (
              <tr key={t.id} className={row}>
                <td className={cell} translate="no">
                  <bdi>{t.ticket_no}</bdi>
                </td>
                <td className={`${cell} whitespace-nowrap`}>{day(t.created_at)}</td>
                <td className={cell}>
                  <bdi translate="no">{t.subject ?? "—"}</bdi>
                </td>
                <td className={cell}>{word(t.priority)}</td>
                <td className={cell}>{word(t.status)}</td>
                <td className={cell}>
                  <bdi translate="no">{t.assigned_to ?? "—"}</bdi>
                </td>
                <td className={cell}>{t.outcome ? word(t.outcome) : "—"}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function Audit({ id }: { id: string }) {
  const q = useTab<InvestorAudit>(id, "audit");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <>
          <Shown shown={d.rows.length} total={d.total} />
          <Table head={["When (UTC)", "Action", "On", "By"]}>
            {d.rows.map((r) => (
              <tr key={r.id} className={row}>
                <td className={`${cell} whitespace-nowrap`}>{day(r.created_at)}</td>
                <td className={cell} translate="no" dir="ltr">
                  {r.action}
                </td>
                <td className={cell} translate="no" dir="ltr">
                  {r.entity_type}
                </td>
                <td className={cell}>
                  {r.by_them ? (
                    "The investor"
                  ) : r.actor_email ? (
                    <bdi translate="no">{r.actor_email}</bdi>
                  ) : (
                    "The platform"
                  )}
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}
