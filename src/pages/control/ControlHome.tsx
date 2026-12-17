import { Link } from "react-router-dom";
import {
  BadgeCheck,
  Building2,
  ChevronRight,
  ClipboardList,
  CreditCard,
  Download,
  Gauge,
  History,
  Library,
  LifeBuoy,
  ShieldCheck,
  Users,
  type LucideIcon,
} from "lucide-react";
import { ACCESS_LABEL, CC_AREAS, type CcMe } from "@/lib/controlApi";
import { cn } from "@/lib/utils";

const KINDS: { key: string; label: string }[] = [
  { key: "personal", label: "Personal details" },
  { key: "bank", label: "Bank details" },
  { key: "documents", label: "Identity documents" },
];

/** Each area's picture and the page it opens on. */
const AREA: Record<string, { icon: LucideIcon; path: string }> = {
  overview: { icon: Gauge, path: "dashboard" },
  reports: { icon: Library, path: "reports" },
  parties: { icon: Users, path: "investors" },
  properties: { icon: Building2, path: "properties" },
  finance: { icon: CreditCard, path: "payments" },
  after_sales: { icon: ClipboardList, path: "after-sales" },
  compliance: { icon: BadgeCheck, path: "verification" },
  support: { icon: LifeBuoy, path: "requests" },
  audit: { icon: History, path: "audit" },
  staff: { icon: ShieldCheck, path: "staff" },
};

/** What the signed-in person may see and do, area by area, as the server reports it. */
export default function ControlHome({ me }: { me: CcMe }) {
  const masked = KINDS.filter((k) => !me.sees.includes(k.key));
  return (
    <div className="space-y-6">
      <section className="cc-hero relative overflow-hidden rounded-3xl px-6 py-8 text-white md:px-9 md:py-10">
        <div
          className="pointer-events-none absolute -top-28 -end-20 h-80 w-80 rounded-full bg-white/10 blur-2xl"
          aria-hidden="true"
        />
        <div className="relative space-y-4">
          <h1 className="text-white">Control Center</h1>
          <div className="flex flex-wrap items-center gap-2 text-sm text-white/80">
            Your roles:{" "}
            {me.roles.map((r) => (
              <span key={r.key} className="cc-chip font-semibold">
                {r.name}
              </span>
            ))}
          </div>
        </div>
      </section>

      <section className="space-y-3">
        <h2 className="text-base font-semibold">What your roles open</h2>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {CC_AREAS.map((a) => {
            const right = me.areas[a.key];
            const open = (right?.access ?? "none") !== "none";
            const look = AREA[a.key];
            // the reports pages open only to a role that downloads from some area (as the menu)
            const reachable =
              open &&
              (a.key !== "reports" || Object.values(me.areas).some((x) => x?.export === true));
            const Icon = look?.icon ?? Gauge;
            const body = (
              <>
                <div className="flex items-start justify-between gap-3">
                  <span
                    className={cn(
                      "grid h-11 w-11 shrink-0 place-items-center rounded-xl ring-1",
                      open
                        ? "bg-primary/10 text-primary ring-primary/15"
                        : "bg-muted text-muted-foreground ring-border",
                    )}
                    aria-hidden="true"
                  >
                    <Icon className="h-5 w-5" />
                  </span>
                  <span
                    className={cn(
                      "rounded-full px-2.5 py-1 text-xs font-semibold",
                      open ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                    )}
                  >
                    {ACCESS_LABEL[right?.access ?? "none"]}
                  </span>
                </div>
                <div className="space-y-1">
                  <div className="font-semibold">{a.label}</div>
                  <div className="text-xs leading-5 text-muted-foreground">{a.covers}</div>
                </div>
                <div className="mt-auto flex items-center justify-between border-t border-border/70 pt-3 text-xs">
                  <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Download</span>
                    <span className="font-semibold text-foreground">{right?.export ? "Yes" : "No"}</span>
                  </span>
                  {reachable && look && (
                    <ChevronRight className="h-4 w-4 text-primary rtl:rotate-180" aria-hidden="true" />
                  )}
                </div>
              </>
            );
            return reachable && look ? (
              <Link
                key={a.key}
                to={`/control-center/${look.path}`}
                className="cc-card flex flex-col gap-4 p-5"
                data-area={a.key}
              >
                {body}
              </Link>
            ) : (
              <div
                key={a.key}
                className="cc-card flex flex-col gap-4 p-5"
                data-area={a.key}
              >
                {body}
              </div>
            );
          })}
        </div>
      </section>

      <section className="cc-card space-y-3 p-5">
        <h2 className="text-base font-semibold">Shown partly hidden for you</h2>
        <div className="text-sm">
          {masked.length ? (
            <ul className="flex flex-wrap gap-2">
              {masked.map((k) => (
                <li
                  key={k.key}
                  className="rounded-full bg-amber-500/10 px-3 py-1 text-xs font-medium text-amber-700 ring-1 ring-amber-500/20"
                >
                  {k.label}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">Nothing: your roles see every kind of data in full.</p>
          )}
        </div>
      </section>
    </div>
  );
}
