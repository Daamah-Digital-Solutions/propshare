import { FormEvent, ReactNode, useEffect, useState } from "react";
import {
  Link,
  NavLink,
  Route,
  Routes,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, LockKeyhole, Search, ShieldAlert } from "lucide-react";
import { BrandMark } from "@/components/layout/BrandMark";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { ccApi, type CcMe } from "@/lib/controlApi";
import {
  chooseLanguage,
  currentLanguage,
  LANGUAGES,
  type Language,
} from "@/lib/i18n/language";
import AuditLog from "./AuditLog";
import Reports from "./Reports";
import { StatsCategory, StatsOverview } from "./Stats";
import ControlHome from "./ControlHome";
import InvestorFile from "./InvestorFile";
import Investors from "./Investors";
import { BrokerFile, BrokerList } from "./Brokers";
import AfterSales from "./AfterSales";
import Certificates from "./Certificates";
import { Exceptions, Requests, TicketFile } from "./SupportDesk";
import Payments from "./Payments";
import { BankAccounts, WithdrawalFile, WithdrawalsDesk } from "./BankDesk";
import Money from "./Money";
import Builder from "./Builder";
import Dictionary from "./Dictionary";
import History from "./History";
import Quality from "./Quality";
import Archive from "./Archive";
import { Dashboard, KpiRecordsPage } from "./Dashboard";
import Downloads from "./Downloads";
import FundingPack from "./FundingPack";
import Schedules from "./Schedules";
import Reconciliation, { MoneyDifferences } from "./Reconciliation";
import Verification from "./Verification";
import { WalletList, WalletStatement } from "./Wallets";
import {
  LiquidityMarket,
  ProviderFile,
  ProviderList,
  RequestFile,
  SecondaryMarket,
  TradeFile,
} from "./Markets";
import {
  DeveloperFile,
  DeveloperList,
  OwnerFile,
  OwnerList,
  SubmissionFile,
  SubmissionList,
} from "./Listers";
import { ProjectFile, ProjectList } from "./Projects";
import Properties from "./Properties";
import PropertyFile from "./PropertyFile";
import SearchResults from "./SearchResults";
import StaffRoles from "./StaffRoles";
import { CC_GROUPS, CC_PAGES } from "./pages";
import { AssetFilePage, AssetsPage } from "./records/Assets";
import { ExpenseFilePage, ExpensesPage } from "./records/Expenses";
import { FeeFilePage, FeesPage, ProviderFilePage } from "./records/Fees";
import { RecordsSetupPage, ResultPage } from "./records/Result";
import { RightFilePage, RightsPage } from "./records/Rights";
import "./cc.css";

function Blocked({
  title,
  body,
  action,
}: {
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="min-h-screen flex items-center justify-center bg-background p-4">
      <Card className="max-w-md w-full">
        <CardContent className="p-6 space-y-4 text-center">
          <ShieldAlert
            className="h-10 w-10 mx-auto text-muted-foreground"
            aria-hidden="true"
          />
          <h1 className="text-xl font-semibold">{title}</h1>
          <p className="text-sm text-muted-foreground">{body}</p>
          <div className="flex flex-wrap justify-center gap-2">
            {action}
            <Button asChild variant="outline">
              <Link to="/">Back to the site</Link>
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function SearchBox() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const fromUrl = params.get("q") ?? "";
  const [q, setQ] = useState(fromUrl);
  // back / forward or leaving the results: the box shows what the address says
  const [shown, setShown] = useState(fromUrl);
  if (shown !== fromUrl) {
    setShown(fromUrl);
    setQ(fromUrl);
  }
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const text = q.trim();
    if (text.length >= 2)
      navigate(`/control-center/search?q=${encodeURIComponent(text)}`);
  };
  return (
    <form role="search" onSubmit={submit} className="flex-1 max-w-md">
      <div className="relative">
        <Search
          className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground"
          aria-hidden="true"
        />
        <Input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Search the Control Center"
          placeholder="Name, email, WD-, TR-, certificate, ticket…"
          className="h-10 ps-9 rounded-full bg-card border-border/70 shadow-sm"
        />
      </div>
    </form>
  );
}

const downloadsAnything = (me: CcMe) =>
  Object.values(me.areas).some((a) => a?.export === true);

function Shell({ me, children }: { me: CcMe; children: ReactNode }) {
  // menus, dialogs and toasts open at the end of the page, outside .cc: they get its font too
  useEffect(() => {
    document.body.classList.add("cc-font");
    return () => document.body.classList.remove("cc-font");
  }, []);
  const pages = CC_PAGES.filter(
    (p) =>
      (p.downloads !== true || downloadsAnything(me)) &&
      (p.area === null ||
        (Array.isArray(p.area) ? p.area : [p.area]).some(
          (a) => (me.areas[a]?.access ?? "none") !== "none",
        )),
  );
  // the menu in its groups; a page in no group goes under the last one
  const placed = new Set(CC_GROUPS.flatMap((g) => g.paths));
  const groups = CC_GROUPS.map((g, i) => ({
    label: g.label,
    pages: [
      ...g.paths.flatMap((path) => pages.filter((p) => p.path === path)),
      ...(i === CC_GROUPS.length - 1
        ? pages.filter((p) => !placed.has(p.path))
        : []),
    ],
  })).filter((g) => g.pages.length > 0);
  return (
    <div className="cc min-h-screen flex flex-col md:flex-row bg-[hsl(var(--cc-page))]">
      <aside className="cc-side md:w-64 md:shrink-0">
        <div className="md:sticky md:top-0 md:h-screen flex flex-col">
          <div className="px-5 pt-6 pb-5 md:border-b border-white/10">
            <BrandMark tone="light" />
            <div className="mt-4 inline-flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-1 text-xs font-semibold text-emerald-200 ring-1 ring-white/10">
              <span
                className="h-1.5 w-1.5 rounded-full bg-emerald-400 shadow-[0_0_8px_2px_rgb(52_211_153/0.6)]"
                aria-hidden="true"
              />
              Control Center
            </div>
          </div>
          <nav
            aria-label="Control Center"
            className="flex md:flex-col gap-1 md:gap-0 px-3 pb-3 md:py-4 overflow-x-auto md:overflow-y-auto md:flex-1"
          >
            {groups.map((g) => (
              <div
                key={g.label}
                className="flex md:block gap-1 md:mb-5 last:mb-0"
              >
                <div className="cc-eyebrow hidden md:block px-3 pb-2 text-[11px] font-semibold text-white/40">
                  {g.label}
                </div>
                {g.pages.map((p) => (
                  <NavLink
                    key={p.path}
                    to={
                      p.path ? `/control-center/${p.path}` : "/control-center"
                    }
                    end={p.path === ""}
                    className={({ isActive }) =>
                      cn(
                        "group relative flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm whitespace-nowrap transition-colors",
                        isActive
                          ? "bg-white/[0.12] text-white font-semibold shadow-[inset_0_1px_0_rgb(255_255_255/0.06)]"
                          : "text-white/65 hover:bg-white/[0.06] hover:text-white",
                      )
                    }
                  >
                    {({ isActive }) => (
                      <>
                        {isActive && (
                          <span
                            className="absolute inset-y-1.5 start-0 w-[3px] rounded-full bg-emerald-400"
                            aria-hidden="true"
                          />
                        )}
                        <p.icon
                          className={cn(
                            "h-4 w-4 shrink-0",
                            isActive
                              ? "text-emerald-300"
                              : "text-white/45 group-hover:text-white/80",
                          )}
                          aria-hidden="true"
                        />
                        {p.label}
                      </>
                    )}
                  </NavLink>
                ))}
              </div>
            ))}
          </nav>
        </div>
      </aside>
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="sticky top-0 z-30 h-16 border-b border-border/70 bg-[hsl(var(--cc-page)/0.85)] backdrop-blur flex items-center justify-between gap-3 px-4 md:px-8">
          <SearchBox />
          <div className="flex items-center gap-2 min-w-0">
            <div className="hidden lg:flex items-center gap-2 rounded-full border border-border bg-card py-1 ps-1 pe-3 min-w-0">
              <span
                className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-primary text-xs font-bold uppercase text-primary-foreground"
                aria-hidden="true"
              >
                {me.email.slice(0, 1)}
              </span>
              <span
                className="text-sm text-muted-foreground truncate"
                translate="no"
              >
                {me.email}
              </span>
            </div>
            <Select
              value={currentLanguage()}
              onValueChange={(v) => chooseLanguage(v as Language)}
            >
              <SelectTrigger
                className="h-9 w-24 rounded-full"
                aria-label="Language"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {LANGUAGES.map((l) => (
                  <SelectItem key={l.code} value={l.code}>
                    {l.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button asChild variant="ghost" size="sm" className="rounded-full">
              <Link to="/">
                <ArrowLeft
                  className="h-4 w-4 me-1 rtl:rotate-180"
                  aria-hidden="true"
                />
                Site
              </Link>
            </Button>
          </div>
        </header>
        <main className="flex-1 p-4 md:p-8">
          <div className="mx-auto w-full max-w-[1400px]">
            {me.two_factor === false && (
              <p
                className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm text-muted-foreground"
                data-testid="cc-two-factor-tip"
              >
                <LockKeyhole className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>For extra protection, turn on two-factor sign-in for your account.</span>
                <Link to="/settings" className="font-medium text-primary underline-offset-4 hover:underline">
                  Account settings
                </Link>
              </p>
            )}
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}

function SignInAgain() {
  const { signOut } = useAuth();
  const navigate = useNavigate();
  return (
    <Button
      onClick={async () => {
        await signOut();
        navigate("/auth", { state: { from: "/control-center" } });
      }}
    >
      Sign in again
    </Button>
  );
}

export default function ControlCenter() {
  const {
    data: me,
    error,
    isLoading,
  } = useQuery({
    queryKey: ["cc", "me"],
    queryFn: ccApi.me,
    retry: false,
  });

  if (isLoading) {
    return (
      <div className="flex items-center justify-center min-h-screen">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
      </div>
    );
  }
  if (error || !me) {
    const code = error instanceof ApiError ? error.code : "";
    if (code === "CC_MFA_REQUIRED") {
      return (
        <Blocked
          title="Turn on two-factor sign-in"
          body="The Control Center shows personal and bank data, so it opens only with two-factor sign-in on. Turn it on in your account settings, then come back."
          action={
            <Button asChild>
              <Link to="/settings">
                <LockKeyhole className="h-4 w-4 me-1" aria-hidden="true" />
                Account settings
              </Link>
            </Button>
          }
        />
      );
    }
    if (code === "CC_MFA_SESSION") {
      return (
        <Blocked
          title="Sign in again with your code"
          body="This session was opened without your two-factor code. Sign out and sign in again, entering the code from your authenticator app."
          action={<SignInAgain />}
        />
      );
    }
    if (code === "CC_FORBIDDEN") {
      return (
        <Blocked
          title="For platform staff only"
          body="Your account has no staff role. A platform admin gives staff their roles."
        />
      );
    }
    return (
      <Blocked
        title="The Control Center could not open"
        body="Something went wrong while checking your access. Try again in a moment."
      />
    );
  }

  // the executive dashboard and the records its numbers open (P6)
  const overview = (page: ReactNode) =>
    (me.areas.overview?.access ?? "none") !== "none" ? (
      page
    ) : (
      <p className="text-muted-foreground">
        Your role does not open this part of the Control Center.
      </p>
    );

  return (
    <Shell me={me}>
      <Routes>
        <Route index element={<ControlHome me={me} />} />
        <Route path="search" element={<SearchResults />} />
        <Route path="dashboard" element={overview(<Dashboard me={me} />)} />
        <Route
          path="dashboard/:screen"
          element={overview(<Dashboard me={me} />)}
        />
        <Route
          path="kpis/:key"
          element={overview(<KpiRecordsPage me={me} />)}
        />
        <Route
          path="investors"
          element={
            (me.areas.parties?.access ?? "none") !== "none" ? (
              <Investors me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        {(
          [
            ["brokers", <BrokerList me={me} />],
            ["brokers/:brokerId", <BrokerFile me={me} />],
            ["providers", <ProviderList />],
            ["providers/:providerId", <ProviderFile me={me} />],
          ] as const
        ).map(([path, page]) => (
          <Route
            key={path}
            path={path}
            element={
              (me.areas.parties?.access ?? "none") !== "none" ? (
                page
              ) : (
                <p className="text-muted-foreground">
                  Your role does not open this part of the Control Center.
                </p>
              )
            }
          />
        ))}
        {(
          [
            ["secondary", <SecondaryMarket me={me} />],
            ["secondary/trades/:tradeId", <TradeFile me={me} />],
            ["liquidity", <LiquidityMarket me={me} />],
            ["liquidity/requests/:requestId", <RequestFile me={me} />],
            ["certificates", <Certificates me={me} />],
            ["after-sales", <AfterSales me={me} />],
          ] as const
        ).map(([path, page]) => (
          <Route
            key={path}
            path={path}
            element={
              (me.areas.after_sales?.access ?? "none") !== "none" ? (
                page
              ) : (
                <p className="text-muted-foreground">
                  Your role does not open this part of the Control Center.
                </p>
              )
            }
          />
        ))}
        <Route
          path="payments"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <Payments me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route path="stats" element={<StatsOverview />} />
        <Route path="stats/:key" element={<StatsCategory me={me} />} />
        <Route
          path="reports"
          element={
            downloadsAnything(me) ? (
              <Reports />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="builder"
          element={
            downloadsAnything(me) ? (
              <Builder />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route path="dictionary" element={<Dictionary />} />
        <Route path="history" element={<History />} />
        <Route path="quality" element={<Quality />} />
        <Route
          path="schedules"
          element={
            downloadsAnything(me) ? (
              <Schedules />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route path="funding-pack" element={<FundingPack me={me} />} />
        <Route
          path="downloads"
          element={
            downloadsAnything(me) ? (
              <Downloads />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="archive"
          element={
            downloadsAnything(me) ? (
              <Archive />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="money"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <Money />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="reconciliation"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <Reconciliation me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="differences"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <MoneyDifferences me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="bank-accounts"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <BankAccounts me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="withdrawals"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <WithdrawalsDesk me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="withdrawals/:withdrawalId"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <WithdrawalFile me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="wallets"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <WalletList me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="wallets/:id"
          element={
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <WalletStatement me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="verification"
          element={
            (me.areas.compliance?.access ?? "none") !== "none" ? (
              <Verification me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="requests"
          element={
            (me.areas.support?.access ?? "none") !== "none" ? (
              <Requests me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="support/tickets/:ticketId"
          element={
            (me.areas.support?.access ?? "none") !== "none" ||
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <TicketFile me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="exceptions"
          element={
            (me.areas.support?.access ?? "none") !== "none" ||
            (me.areas.finance?.access ?? "none") !== "none" ? (
              <Exceptions me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="investors/:investorId"
          element={
            (me.areas.parties?.access ?? "none") !== "none" ? (
              <InvestorFile me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        {(
          [
            ["properties", <Properties me={me} />],
            ["properties/:propertyId", <PropertyFile me={me} />],
            ["projects", <ProjectList />],
            ["projects/:projectId", <ProjectFile />],
            ["developers", <DeveloperList />],
            ["developers/:developerId", <DeveloperFile />],
            ["owners", <OwnerList />],
            ["owners/:ownerId", <OwnerFile />],
            ["owner-submissions", <SubmissionList />],
            ["owner-submissions/:submissionId", <SubmissionFile />],
          ] as const
        ).map(([path, page]) => (
          <Route
            key={path}
            path={path}
            element={
              (me.areas.properties?.access ?? "none") !== "none" ? (
                page
              ) : (
                <p className="text-muted-foreground">
                  Your role does not open this part of the Control Center.
                </p>
              )
            }
          />
        ))}
        <Route
          path="staff"
          element={
            (me.areas.staff?.access ?? "none") !== "none" ? (
              <StaffRoles me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        <Route
          path="audit"
          element={
            (me.areas.audit?.access ?? "none") !== "none" ? (
              <AuditLog me={me} />
            ) : (
              <p className="text-muted-foreground">
                Your role does not open this part of the Control Center.
              </p>
            )
          }
        />
        {/* the records sections (client letter 2026-12-15) */}
        {(
          [
            ["records/expenses", ["costs"], <ExpensesPage key="e" me={me} />],
            ["records/expenses/:expenseId", ["costs"], <ExpenseFilePage key="ef" me={me} />],
            ["records/fees", ["costs"], <FeesPage key="f" me={me} />],
            ["records/fees/:feeId", ["costs"], <FeeFilePage key="ff" me={me} />],
            ["records/providers/:providerId", ["costs"], <ProviderFilePage key="pf" me={me} />],
            ["records/result", ["costs"], <ResultPage key="r" me={me} />],
            ["records/assets", ["tech"], <AssetsPage key="a" me={me} />],
            ["records/assets/:assetId", ["tech"], <AssetFilePage key="af" me={me} />],
            ["records/rights", ["rights"], <RightsPage key="g" me={me} />],
            ["records/rights/:rightId", ["rights"], <RightFilePage key="gf" me={me} />],
            ["records/setup", ["costs", "tech", "rights"], <RecordsSetupPage key="s" me={me} />],
          ] as const
        ).map(([path, areas, page]) => (
          <Route
            key={path}
            path={path}
            element={
              areas.some((a) => (me.areas[a]?.access ?? "none") !== "none") ? (
                page
              ) : (
                <p className="text-muted-foreground">
                  Your role does not open this part of the Control Center.
                </p>
              )
            }
          />
        ))}
        <Route
          path="*"
          element={
            <p className="text-muted-foreground">
              This page does not exist in the Control Center.
            </p>
          }
        />
      </Routes>
    </Shell>
  );
}
