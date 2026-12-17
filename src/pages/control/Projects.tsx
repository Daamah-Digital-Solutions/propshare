/** S-20: the projects, and a project's file with its listings. */
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { ccApi } from "@/lib/controlApi";
import { day, money } from "./fileFormat";
import { Field, Figure, State, Table } from "./fileParts";
import { BUILD_STATE, LISTING_STATE } from "./propertyWords";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

function Back({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
      {label}
    </Link>
  );
}

export function ProjectList() {
  const q = useQuery({ queryKey: ["cc", "projects"], queryFn: ccApi.projects });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/properties" label="Properties" />
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Projects</h1>
          <p className="text-sm text-muted-foreground">
            A developer's project and the listings that belong to it. Test listings are left out of the counts.
          </p>
        </div>
      </PageHero>
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <Table head={["Project", "Developer", "Stage", "Value", "Listings", "Published"]}>
          {d.rows.map((p) => (
            <tr key={p.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/projects/${p.id}`} className="font-medium hover:underline">
                  <bdi translate="no">{p.name}</bdi>
                </Link>
              </td>
              <td className={cell}>
                {p.developer ? (
                <Link to={`/control-center/developers/${p.developer.id}`} className="hover:underline">
                  <bdi translate="no">{p.developer.name ?? p.developer.id}</bdi>
                </Link>
              ) : (
                "—"
              )}
              </td>
              <td className={cell}>{BUILD_STATE[p.stage] ?? p.stage}</td>
              <td className={cell} dir="ltr">
                {money(p.value, p.currency)}
              </td>
              <td className={cell}>{p.listings}</td>
              <td className={cell}>{p.published}</td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}

export function ProjectFile() {
  const { projectId = "" } = useParams();
  const q = useQuery({ queryKey: ["cc", "project", projectId], queryFn: () => ccApi.project(projectId) });
  const p = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/projects" label="Projects" />
      <State q={q} />
      {p && (
        <>
          <PageHero>
            <h1 className="text-2xl font-semibold">
              <bdi translate="no">{p.name}</bdi>
            </h1>
          </PageHero>
          <dl className="grid gap-4 sm:grid-cols-4">
            <Field label="Developer">
              {p.developer ? (
                <Link to={`/control-center/developers/${p.developer.id}`} className="hover:underline">
                  <bdi translate="no">{p.developer.name ?? p.developer.id}</bdi>
                </Link>
              ) : (
                "—"
              )}
            </Field>
            <Field label="Stage">{BUILD_STATE[p.stage] ?? p.stage}</Field>
            <Field label="Value">
              <span dir="ltr">{money(p.value, p.currency)}</span>
            </Field>
            <Field label="Added (UTC)">{day(p.created_at)}</Field>
          </dl>
          <div className="grid gap-3 sm:grid-cols-3">
            <Figure label="Listings" value={p.listings_total} />
            <Figure label="Units offered" value={p.units.toLocaleString()} />
            <Figure label="Units sold" value={p.units_sold.toLocaleString()} />
          </div>
          {p.listings.length === 0 ? (
            <p className="text-sm text-muted-foreground">No listing belongs to this project yet.</p>
          ) : (
            <Table head={["Property", "Listing state", "Construction state", "Total value", "Units sold", "Investors"]}>
              {p.listings.map((r) => (
                <tr key={r.id} className={row}>
                  <td className={cell}>
                    <Link to={`/control-center/properties/${r.id}`} className="font-medium hover:underline">
                      <bdi translate="no">{r.title}</bdi>
                    </Link>
                    {r.test && (
                      <Badge variant="outline" className="ms-2">
                        Test data
                      </Badge>
                    )}
                  </td>
                  <td className={cell}>{LISTING_STATE[r.status] ?? r.status}</td>
                  <td className={cell}>{BUILD_STATE[r.construction] ?? r.construction}</td>
                  <td className={cell} dir="ltr">
                    {money(r.total_value, r.currency)}
                  </td>
                  <td className={cell}>
                    <span dir="ltr">
                      {r.sold_units} / {r.total_units}
                    </span>
                  </td>
                  <td className={cell}>{r.investors}</td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}
