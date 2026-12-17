/** S-50 (P5-6): the data and indicator dictionary. Every indicator, every report field, every
 * statistics category and the terms they are read with: what each means, how it is worked out,
 * what it is read from and who answers for it. Built by the server from the same registries
 * the screens use. An indicator that is not available says so: it is never shown as 0. */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ccApi, type CcArea, type CcMe, type DictionaryPage } from "@/lib/controlApi";
import { currentLanguage } from "@/lib/i18n/language";
import { translate } from "@/lib/i18n/languageLayer";
import { CC_PAGES } from "./pages";
import { State } from "./fileParts";
import { FORMAT, TITLE } from "./reportWords";
import { PageHero } from "./PageHero";

type Tab = "kpis" | "reports" | "categories" | "terms";
const TABS: Record<Tab, string> = {
  kpis: "Indicators",
  reports: "Reports and their fields",
  categories: "Statistics by category",
  terms: "Terms",
};

const cell = "px-3 py-2 align-top text-start";
const code = "font-mono text-xs";

function Owners({ page, areas }: { page: DictionaryPage; areas: CcArea[] }) {
  const ar = currentLanguage() === "ar";
  const seen = new Set<string>();
  const roles = areas
    .flatMap((a) => page.owners[a] ?? [])
    .filter((r) => (seen.has(r.key) ? false : (seen.add(r.key), true)));
  return (
    <ul className="space-y-0.5">
      {roles.map((r) => (
        <li key={r.key}>{ar && r.name_ar ? r.name_ar : r.name}</li>
      ))}
    </ul>
  );
}

function Sources({ list }: { list: string[] }) {
  return (
    <ul className="space-y-0.5" dir="ltr" translate="no">
      {list.map((s) => (
        <li key={s} className={code}>
          {s}
        </li>
      ))}
    </ul>
  );
}

function NotAvailable({ why }: { why: string | null }) {
  return (
    <div className="space-y-1">
      <span className="inline-block rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">
        Not available
      </span>
      {why && <div className="text-xs text-muted-foreground">{why}</div>}
    </div>
  );
}

/** Found in the English text or in the words the page shows in the chosen language. */
const has = (q: string, ...words: (string | null | undefined)[]) =>
  !q ||
  words.some((w) => {
    if (!w) return false;
    return w.toLowerCase().includes(q) || (translate(w) ?? "").toLowerCase().includes(q);
  });

/** Whether this person's role opens a Control Center page (the menu's own rule). */
function opens(me: CcMe | undefined, path: string, area?: CcArea): boolean {
  const page = CC_PAGES.find((p) => p.path === path.split("/")[0]);
  if (!me || !page) return false;
  const viewing = (a: CcArea) => (me.areas[a]?.access ?? "none") !== "none";
  const areas = page.area === null ? [] : Array.isArray(page.area) ? page.area : [page.area];
  return (areas.length === 0 || areas.some(viewing)) && (!area || viewing(area));
}

export default function Dictionary() {
  const q = useQuery({ queryKey: ["cc", "dictionary"], queryFn: () => ccApi.dictionary() });
  const { data: me } = useQuery({ queryKey: ["cc", "me"], queryFn: ccApi.me, retry: false });
  const english = currentLanguage() === "en";
  const [tab, setTab] = useState<Tab>("kpis");
  const [find, setFind] = useState("");
  const needle = find.trim().toLowerCase();
  const page = q.data;

  const kpis = useMemo(
    () =>
      (page?.kpis ?? []).filter((k) =>
        has(needle, k.code, k.label, k.description, k.calculation, k.waits, ...k.sources),
      ),
    [page, needle],
  );
  const reportRows = useMemo(
    () =>
      (page?.reports ?? []).filter((r) =>
        has(
          needle,
          r.code,
          r.title,
          TITLE[r.code],
          ...r.columns.flatMap((c) => [c.name, c.meaning, c.source]),
        ),
      ),
    [page, needle],
  );
  const categories = useMemo(
    () =>
      (page?.categories ?? []).filter((c) =>
        has(needle, c.key, c.title, c.words, c.active_words, ...c.sources),
      ),
    [page, needle],
  );
  const terms = useMemo(
    () => (page?.terms ?? []).filter((t) => has(needle, t.label, t.description)),
    [page, needle],
  );
  const count: Record<Tab, number> = {
    kpis: kpis.length,
    reports: reportRows.length,
    categories: categories.length,
    terms: terms.length,
  };

  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Data and indicator dictionary</h1>
        <p className="text-sm text-muted-foreground">
          What every figure, report field and statistic in the Control Center
          means, how it is worked out, what it is read from and who answers for
          it. It is built from the same definitions the screens use. A figure
          that is not available is shown as not available, never as zero.
        </p>
      </PageHero>
      <State q={q} empty={false} />

      {page && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <div role="tablist" className="flex flex-wrap gap-1">
              {(Object.keys(TABS) as Tab[]).map((t) => (
                <button
                  key={t}
                  role="tab"
                  aria-selected={tab === t}
                  className={`rounded-md border px-3 py-1.5 text-sm ${
                    tab === t ? "bg-primary text-primary-foreground" : "bg-background"
                  }`}
                  onClick={() => setTab(t)}
                >
                  <span>{TABS[t]}</span> <span dir="ltr">({count[t]})</span>
                </button>
              ))}
            </div>
            <input
              type="search"
              className="ms-auto w-64 rounded-md border bg-background px-2 py-1.5 text-sm"
              placeholder="Search the dictionary"
              aria-label="Search the dictionary"
              value={find}
              onChange={(e) => setFind(e.target.value)}
            />
          </div>

          {tab === "kpis" && (
            <div className="overflow-x-auto rounded-lg border">
              <table className="w-full text-sm">
                <thead className="bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    <th className={cell}>Indicator</th>
                    <th className={cell}>Meaning</th>
                    <th className={cell}>How it is worked out</th>
                    <th className={cell}>Read from</th>
                    <th className={cell}>Responsible</th>
                    <th className={cell}>Shown on</th>
                  </tr>
                </thead>
                <tbody>
                  {kpis.map((k) => (
                    <tr key={k.code} className="border-t">
                      <td className={`${cell} min-w-40`}>
                        <div className={code} dir="ltr">
                          {k.code}
                        </div>
                        <div className="font-medium">{k.label}</div>
                      </td>
                      <td className={`${cell} min-w-56`}>{k.description}</td>
                      <td className={`${cell} min-w-48`}>{k.calculation}</td>
                      <td className={cell}>
                        <Sources list={k.sources} />
                      </td>
                      <td className={`${cell} min-w-36`}>
                        <Owners page={page} areas={[k.area]} />
                      </td>
                      <td className={`${cell} min-w-36`}>
                        {k.available ? (
                          opens(me, k.screen) ? (
                            <Link
                              className="text-primary underline"
                              to={`/control-center/${k.screen}`}
                            >
                              Open the screen
                            </Link>
                          ) : (
                            <span className="text-muted-foreground">
                              On a screen your role does not open
                            </span>
                          )
                        ) : (
                          <NotAvailable why={k.waits} />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === "reports" && (
            <div className="space-y-2">
              {reportRows.map((r) => (
                <details key={r.code} className="rounded-lg border" open={Boolean(needle)}>
                  <summary className="cursor-pointer px-3 py-2 text-sm">
                    <span className={code} dir="ltr">
                      {r.code}
                    </span>{" "}
                    <span className="font-medium">{TITLE[r.code] ?? r.title}</span>
                    {" · "}
                    <span dir="ltr">{r.formats.map((f) => FORMAT[f]).join(" · ")}</span>
                    {!r.available && (
                      <>
                        {" · "}
                        <span className="text-amber-700">Not available</span>
                      </>
                    )}
                  </summary>
                  <div className="space-y-3 border-t px-3 py-3 text-sm">
                    {r.waits && <p className="text-muted-foreground">{r.waits}</p>}
                    <div className="flex flex-wrap gap-6">
                      <div>
                        <div className="text-xs text-muted-foreground">Responsible</div>
                        <Owners page={page} areas={r.areas} />
                      </div>
                      {r.screen && opens(me, r.screen) && (
                        <div>
                          <div className="text-xs text-muted-foreground">Shown on</div>
                          <Link
                            className="text-primary underline"
                            to={`/control-center/${r.screen}`}
                          >
                            Open the screen
                          </Link>
                        </div>
                      )}
                      {r.personal && (
                        <div className="text-xs text-muted-foreground">
                          Names people: only for a role that sees personal data.
                        </div>
                      )}
                    </div>
                    {r.columns.length === 0 && (
                      <p className="text-muted-foreground">
                        A statement document: its fields are the ones printed on the
                        statement itself.
                      </p>
                    )}
                    {r.columns.length > 0 && (
                      <div className="overflow-x-auto">
                        <table className="w-full text-sm">
                          <thead className="text-xs text-muted-foreground">
                            <tr>
                              <th className={cell}>Field</th>
                              <th className={cell}>Meaning</th>
                              <th className={cell}>Read from</th>
                            </tr>
                          </thead>
                          <tbody>
                            {r.columns.map((c) => (
                              <tr key={c.name} className="border-t">
                                <td className={`${cell} min-w-36`}>
                                  <div className="font-medium">{c.name}</div>
                                  {!english && (
                                    <div className={code} dir="ltr" translate="no">
                                      {c.name}
                                    </div>
                                  )}
                                </td>
                                <td className={`${cell} min-w-64`}>
                                  {c.meaning ?? <NotAvailable why={null} />}
                                </td>
                                <td className={cell}>
                                  {c.source ? (
                                    <span className={code} dir="ltr" translate="no">
                                      {c.source}
                                    </span>
                                  ) : (
                                    "—"
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </details>
              ))}
            </div>
          )}

          {tab === "categories" && (
            <div className="overflow-x-auto rounded-lg border">
              <table className="w-full text-sm">
                <thead className="bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    <th className={cell}>Category</th>
                    <th className={cell}>What is counted</th>
                    <th className={cell}>Active in the period</th>
                    <th className={cell}>Read from</th>
                    <th className={cell}>Responsible</th>
                  </tr>
                </thead>
                <tbody>
                  {categories.map((c) => (
                    <tr key={c.key} className="border-t">
                      <td className={`${cell} min-w-36 font-medium`}>
                        {opens(me, "stats", c.area) ? (
                          <Link
                            className="text-primary underline"
                            to={`/control-center/stats/${c.key}`}
                          >
                            {c.title}
                          </Link>
                        ) : (
                          c.title
                        )}
                      </td>
                      <td className={`${cell} min-w-64`}>{c.words}</td>
                      <td className={`${cell} min-w-48`}>
                        {c.active_words ?? "—"}
                      </td>
                      <td className={cell}>
                        <Sources list={c.sources} />
                      </td>
                      <td className={`${cell} min-w-36`}>
                        <Owners page={page} areas={[c.area]} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === "terms" && (
            <dl className="max-w-3xl space-y-3">
              {terms.map((t) => (
                <div key={t.label} className="rounded-lg border p-3">
                  <dt className="font-medium">{t.label}</dt>
                  <dd className="text-sm text-muted-foreground">{t.description}</dd>
                </div>
              ))}
            </dl>
          )}
        </>
      )}
    </div>
  );
}
