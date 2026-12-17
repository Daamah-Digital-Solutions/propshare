import type { ReactNode } from "react";
import { useInRouterContext, useLocation } from "react-router-dom";
import { CC_PAGES } from "./pages";

/** Pages with no menu entry of their own, shown under the entry they belong to. */
const UNDER: Record<string, string> = {
  liquidity: "secondary",
  providers: "secondary",
  projects: "properties",
  developers: "properties",
  owners: "properties",
  "owner-submissions": "properties",
  kpis: "dashboard",
};

/** The page's menu entry: the longest menu path the address starts with. */
const pageOf = (pathname: string) => {
  let rest = pathname.replace(/^\/control-center\/?/, "");
  const first = rest.split("/")[0];
  if (UNDER[first]) rest = UNDER[first];
  if (rest.startsWith("records/providers")) rest = "records/fees";
  return CC_PAGES.filter((p) => p.path && (rest === p.path || rest.startsWith(`${p.path}/`))).sort(
    (a, b) => b.path.length - a.path.length,
  )[0];
};

/**
 * The green banner at the top of a Control Center page, with the page's menu icon.
 * It holds the page's own heading block (title, description, actions) unchanged;
 * cc.css turns its text and buttons light.
 */
export function PageHero({ children }: { children: ReactNode }) {
  // a page shown outside a router (some tests) has no menu entry to take the icon from
  return useInRouterContext() ? <Routed>{children}</Routed> : <Banner>{children}</Banner>;
}

function Routed({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  return <Banner icon={pageOf(pathname)?.icon}>{children}</Banner>;
}

function Banner({ children, icon: Icon }: { children: ReactNode; icon?: (typeof CC_PAGES)[number]["icon"] }) {
  return (
    <section
      className="cc-hero cc-hero-page relative overflow-hidden rounded-3xl px-5 py-6 text-white md:px-8 md:py-7"
      data-page-hero
    >
      <div
        className="pointer-events-none absolute -top-28 -end-20 h-72 w-72 rounded-full bg-white/10 blur-2xl"
        aria-hidden="true"
      />
      <div className="relative flex items-start gap-4">
        {Icon && (
          <span className="hidden h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-white/12 ring-1 ring-white/20 sm:flex">
            <Icon className="h-6 w-6 text-emerald-200" aria-hidden="true" />
          </span>
        )}
        <div className="min-w-0 flex-1 space-y-2">{children}</div>
      </div>
    </section>
  );
}
