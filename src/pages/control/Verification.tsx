/** S-13 / S-15 / S-17: the verification register (documents stay with Sumsub, Q-02). */
import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type CcMe, type VerifFilters } from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText } from "./fileFormat";
import { Person, Shown, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const ROLES = ["investor", "owner", "broker", "liquidity_provider"] as const;
const ROLE_WORD: Record<string, string> = {
  investor: "Investor",
  owner: "Property owner",
  broker: "Broker",
  liquidity_provider: "Liquidity provider",
};
const STATES = ["verified", "submitted", "pending", "rejected", "none"] as const;
const STATE_WORD: Record<string, string> = {
  verified: "Verified",
  submitted: "Opened at Sumsub, no decision yet",
  pending: "Not started at Sumsub",
  rejected: "Verification rejected",
  none: "No verification started",
};
const ATTENTION = ["none", "rejected", "manual_review", "stuck"] as const;
const ATTENTION_WORD: Record<string, string> = {
  none: "No verification started",
  rejected: "Verification rejected",
  manual_review: "Waiting for a manual review",
  stuck: "Documents sent, undecided for too long",
};

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn("rounded-md border px-3 py-1.5 text-sm hover:border-primary", on && "border-primary bg-primary/10")}
    >
      {children}
    </button>
  );
}

export default function Verification({ me }: { me: CcMe }) {
  const [f, setF] = useState<VerifFilters>({});
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["cc", "verification", f], queryFn: () => ccApi.verification(f) });
  const d = q.data;
  const all = d ? Object.values(d.counts).reduce((a, b) => a + b, 0) : 0;
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.verificationCsv(f), "verification.csv");
    } catch (e) {
      setError(errorText(e));
    }
  };
  const open = async (id: string) => {
    setError(null);
    // the tab opens on the click itself (a browser blocks one opened after a wait); it is sent
    // to the file once the opening is logged
    const tab = window.open("about:blank", "_blank");
    try {
      const { url } = await ccApi.openInSumsub(id);
      if (tab) {
        tab.opener = null;
        tab.location.href = url;
      } else {
        window.open(url, "_blank", "noopener,noreferrer");
      }
    } catch (e) {
      tab?.close();
      setError(errorText(e));
    }
  };
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Identity verification</h1>
          {me.areas.compliance?.export === true && (
            <Button size="sm" variant="outline" onClick={download}>
              <Download className="h-4 w-4 me-2" aria-hidden="true" />
              Download CSV
            </Button>
          )}
        </div>
      </PageHero>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <p className="text-xs text-muted-foreground">
        Identity documents stay with Sumsub. Every account that takes part in the platform is listed here with where its
        Sumsub file stands; developers are not accounts and have no file. Opening a file in Sumsub is recorded in the audit
        log.
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <Chip on={!f.role} onClick={() => setF({ ...f, role: undefined })}>
          All roles
        </Chip>
        {ROLES.map((r) => (
          <Chip key={r} on={f.role === r} onClick={() => setF({ ...f, role: r })}>
            {ROLE_WORD[r]}
          </Chip>
        ))}
        <label className="ms-2 flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={f.includeTest === true}
            onChange={(e) => setF({ ...f, includeTest: e.target.checked })}
          />
          Show test data
        </label>
      </div>

      <State q={q} />
      {d && (
        <>
          <div className="space-y-2">
            <h2 className="text-sm font-medium">Needs a person</h2>
            <div className="flex flex-wrap gap-2">
              <Chip on={!f.attention} onClick={() => setF({ ...f, attention: undefined })}>
                Everyone
              </Chip>
              {ATTENTION.map((a) => (
                <Chip key={a} on={f.attention === a} onClick={() => setF({ ...f, attention: a })}>
                  {ATTENTION_WORD[a]} <span className="text-muted-foreground">({d.needs_attention[a] ?? 0})</span>
                </Chip>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">
              Undecided for too long: the documents reached Sumsub more than <span dir="ltr">{d.stuck_days}</span>{" "}
              days ago and there is still no decision.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Chip on={!f.state} onClick={() => setF({ ...f, state: undefined })}>
              All <span className="text-muted-foreground">({all})</span>
            </Chip>
            {STATES.map((s) => (
              <Chip key={s} on={f.state === s} onClick={() => setF({ ...f, state: s })}>
                {STATE_WORD[s]} <span className="text-muted-foreground">({d.counts[s] ?? 0})</span>
              </Chip>
            ))}
          </div>
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing here yet.</p>
          ) : (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={[
                  "Account holder",
                  "Roles",
                  "State",
                  "Documents sent (UTC)",
                  "Verified (UTC)",
                  "Rejection reason",
                  "Needs a person",
                  "Sumsub",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={r} />
                    </td>
                    <td className={cell}>
                      {r.roles.map((x) => (
                        <div key={x}>{ROLE_WORD[x] ?? x}</div>
                      ))}
                    </td>
                    <td className={cell}>
                      {STATE_WORD[r.state] ?? r.state}
                      {r.manual_review && (
                        <div className="text-xs text-muted-foreground">Waiting for a manual review</div>
                      )}
                    </td>
                    <td className={cell}>{day(r.documents_sent_at)}</td>
                    <td className={cell}>{day(r.verified_at)}</td>
                    <td className={cell}>
                      <bdi translate="no">{r.rejection_reason ?? "—"}</bdi>
                    </td>
                    <td className={cell}>{r.why.length ? r.why.map((w) => ATTENTION_WORD[w] ?? w).join(" · ") : "—"}</td>
                    <td className={cell}>
                      {r.applicant_id ? (
                        d.opens_sumsub ? (
                          <button
                            type="button"
                            onClick={() => open(r.id)}
                            className="inline-flex items-center gap-1 text-primary hover:underline"
                          >
                            Open in Sumsub
                            <ExternalLink className="h-3 w-3" aria-hidden="true" />
                          </button>
                        ) : (
                          <span className="text-muted-foreground">File at Sumsub</span>
                        )
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </Table>
            </>
          )}
        </>
      )}
    </div>
  );
}
