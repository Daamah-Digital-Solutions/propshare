import { useQuery } from "@tanstack/react-query";
import { useSearchParams, Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ApiError } from "@/lib/api";
import { ccApi, type SearchItem } from "@/lib/controlApi";
import { PageHero } from "./PageHero";

/** S-09: what the box in the header found, grouped by type. Only the areas the person's role
 * opens are searched, and personal data comes back hidden where the role does not see it. */
/** Where a hit opens: an account its investor file; a withdrawal the file's bank tab with
 * that withdrawal and the account it went to marked (the WD- trace); a property its file;
 * anything else that names
 * an account, the file. */
/** The records sections' pages, by the type a search group carries. */
const RECORD_PAGE: Record<string, string> = {
  expense: "expenses",
  fee: "fees",
  provider: "providers",
  asset: "assets",
  right: "rights",
};

function fileLink(type: string, it: SearchItem): string | null {
  if (type === "account") return `/control-center/investors/${it.id}`;
  if (type === "property") return `/control-center/properties/${it.id}`;
  if (RECORD_PAGE[type]) return `/control-center/records/${RECORD_PAGE[type]}/${it.id}`;
  if (type === "document") {
    const page = RECORD_PAGE[it.section ?? ""];
    return page && it.record_id ? `/control-center/records/${page}/${it.record_id}` : null;
  }
  if (!it.account_id) return null;
  if (type === "withdrawal") return `/control-center/investors/${it.account_id}?tab=payouts&withdrawal=${it.id}`;
  return `/control-center/investors/${it.account_id}`;
}

export default function SearchResults() {
  const [params] = useSearchParams();
  const q = (params.get("q") ?? "").trim();
  const { data, error, isLoading } = useQuery({
    queryKey: ["cc", "search", q],
    queryFn: () => ccApi.search(q),
    enabled: q.length >= 2,
  });

  if (q.length < 2) {
    return <p className="text-muted-foreground">Type at least 2 characters in the search box.</p>;
  }
  return (
    <div className="space-y-4">
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Search</h1>
          <p className="text-sm text-muted-foreground">
            Results for <span translate="no">“{q}”</span>
          </p>
        </div>
      </PageHero>
      {isLoading && <p className="text-sm text-muted-foreground">Searching…</p>}
      {error && (
        <p className="text-sm text-destructive">
          {error instanceof ApiError ? error.message : "The search did not run. Try again."}
        </p>
      )}
      {data && data.groups.length === 0 && (
        <p className="text-muted-foreground">Nothing found in the parts of the Control Center your roles open.</p>
      )}
      {data?.groups.map((g) => (
        <Card key={g.type} data-group={g.type}>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">{g.label}</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="divide-y divide-border">
              {g.items.map((it) => (
                <li key={it.id} className="py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    {fileLink(g.type, it) ? (
                      <Link to={fileLink(g.type, it) as string} className="text-sm font-medium hover:underline">
                        <bdi translate="no">{it.title}</bdi>
                      </Link>
                    ) : (
                      <bdi className="text-sm font-medium" translate="no">
                        {it.title}
                      </bdi>
                    )}
                    {it.test && <Badge variant="outline">Test data</Badge>}
                  </div>
                  {it.detail && (
                    <div className="text-xs text-muted-foreground" translate="no" dir="auto">
                      {it.detail}
                    </div>
                  )}
                </li>
              ))}
            </ul>
            {g.more && (
              <p className="text-xs text-muted-foreground pt-2">
                More match. Make the search more precise to see them.
              </p>
            )}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
