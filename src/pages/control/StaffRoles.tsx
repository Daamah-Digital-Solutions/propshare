import { FormEvent, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, UserPlus } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ApiError } from "@/lib/api";
import {
  ACCESS_LABEL,
  CC_AREAS,
  ccApi,
  type CcAccess,
  type CcArea,
  type CcAreaRights,
  type CcMe,
  type StaffRoleRights,
} from "@/lib/controlApi";
import { PageHero } from "./PageHero";

const KINDS: { key: string; label: string }[] = [
  { key: "personal", label: "Personal details" },
  { key: "bank", label: "Bank details" },
  { key: "documents", label: "Identity documents" },
];

const errorText = (e: unknown) =>
  e instanceof ApiError ? e.message : "That did not work. Try again.";

type Rights = StaffRoleRights["areas"];
type Limits = NonNullable<StaffRoleRights["limits"]>;
const CLOSED: CcAreaRights = { access: "none" as CcAccess, export: false };

/** One role: what it opens per area and what it sees in full; editable unless locked. */
function RoleCard({
  role,
  canAct,
}: {
  role: StaffRoleRights;
  canAct: boolean;
}) {
  const qc = useQueryClient();
  const [areas, setAreas] = useState<Rights>(role.areas);
  const [sees, setSees] = useState<string[]>(role.sees);
  const [limits, setLimits] = useState<Limits>(role.limits ?? {});
  const editable = canAct && !role.locked;
  const differs = (
    a: Rights,
    s: string[],
    from: { areas: Rights; sees: string[] },
  ) =>
    JSON.stringify(a) !== JSON.stringify(from.areas) ||
    JSON.stringify([...s].sort()) !== JSON.stringify([...from.sees].sort());
  const limitsDiffer = (l: Limits, from: Limits) =>
    CC_AREAS.some((a) => (l[a.key] ?? "") !== (from[a.key] ?? ""));
  const dirty = differs(areas, sees, role) || limitsDiffer(limits, role.limits ?? {});
  // the role as last read: when it changes (a save, or another admin), the card follows it,
  // unless there are edits here not yet saved
  const [base, setBase] = useState(role);
  if (base !== role) {
    setBase(role);
    if (!differs(areas, sees, base) && !limitsDiffer(limits, base.limits ?? {})) {
      setAreas(role.areas);
      setSees(role.sees);
      setLimits(role.limits ?? {});
    }
  }
  const save = useMutation({
    mutationFn: () => {
      const changed = Object.fromEntries(
        (Object.keys(areas) as CcArea[])
          .filter(
            (a) => JSON.stringify(areas[a]) !== JSON.stringify(role.areas[a]),
          )
          .map((a) => [a, areas[a]]),
      );
      const held = role.limits ?? {};
      const newLimits = Object.fromEntries(
        CC_AREAS.filter((a) => (limits[a.key] ?? "") !== (held[a.key] ?? "")).map((a) => [
          a.key,
          limits[a.key] ?? null,
        ]),
      );
      return ccApi.updateRole(role.key, { areas: changed, sees, limits: newLimits });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["cc", "staff"] });
      qc.invalidateQueries({ queryKey: ["cc", "me"] });
    },
  });
  const setAccess = (a: CcArea, access: CcAccess) =>
    setAreas((cur) => ({
      ...cur,
      [a]:
        access === "none"
          ? { access, export: false, approve: false, preview: false }
          : { ...(cur[a] ?? CLOSED), access },
    }));
  // an area the server did not send (an older answer) counts as closed
  const at = (a: CcArea) => areas[a] ?? CLOSED;
  const setFlag = (a: CcArea, flag: "export" | "approve" | "preview", v: boolean) =>
    setAreas((cur) => ({ ...cur, [a]: { ...(cur[a] ?? CLOSED), [flag]: v } }));

  return (
    <Card data-role={role.key}>
      <CardHeader className="pb-2">
        <CardTitle className="text-base flex flex-wrap items-center gap-2">
          {role.name}
          <Badge variant="secondary">{role.members}</Badge>
          {role.locked && (
            <Badge variant="outline" className="gap-1">
              <Lock className="h-3 w-3" aria-hidden="true" />
              Fixed
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-muted-foreground border-b">
                <th className="text-start font-medium py-2 pe-4">Section</th>
                <th className="text-start font-medium py-2 pe-4">Access</th>
                <th className="text-start font-medium py-2 pe-4">Download</th>
                <th className="text-start font-medium py-2 pe-4">Approve</th>
                <th className="text-start font-medium py-2 pe-4">Opens documents on screen</th>
                <th className="text-start font-medium py-2">Approval limit (USD)</th>
              </tr>
            </thead>
            <tbody>
              {CC_AREAS.map((a) => (
                <tr key={a.key} className="border-b last:border-0">
                  <td className="py-1.5 pe-4">{a.label}</td>
                  <td className="py-1.5 pe-4">
                    {editable ? (
                      <Select
                        value={at(a.key).access}
                        onValueChange={(v) => setAccess(a.key, v as CcAccess)}
                      >
                        <SelectTrigger
                          className="h-8 w-36"
                          aria-label={`${role.name}: ${a.label}`}
                        >
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {(Object.keys(ACCESS_LABEL) as CcAccess[])
                            // giving roles is the platform admin's alone
                            .filter((x) => !(a.key === "staff" && x === "act"))
                            .map((x) => (
                              <SelectItem key={x} value={x}>
                                {ACCESS_LABEL[x]}
                              </SelectItem>
                            ))}
                        </SelectContent>
                      </Select>
                    ) : (
                      ACCESS_LABEL[at(a.key).access]
                    )}
                  </td>
                  <td className="py-1.5 pe-4">
                    <Checkbox
                      checked={at(a.key).export}
                      disabled={!editable || at(a.key).access === "none"}
                      aria-label={`${role.name}: ${a.label}: Download`}
                      onCheckedChange={(v) => setFlag(a.key, "export", v === true)}
                    />
                  </td>
                  <td className="py-1.5 pe-4">
                    <Checkbox
                      checked={!!at(a.key).approve}
                      disabled={!editable || at(a.key).access === "none"}
                      aria-label={`${role.name}: ${a.label}: Approve`}
                      onCheckedChange={(v) => setFlag(a.key, "approve", v === true)}
                    />
                  </td>
                  <td className="py-1.5 pe-4">
                    <Checkbox
                      checked={!!at(a.key).preview}
                      disabled={!editable || at(a.key).access === "none"}
                      aria-label={`${role.name}: ${a.label}: Opens documents on screen`}
                      onCheckedChange={(v) => setFlag(a.key, "preview", v === true)}
                    />
                  </td>
                  <td className="py-1.5">
                    {at(a.key).approve ? (
                      editable ? (
                        <Input
                          className="h-8 w-28"
                          dir="ltr"
                          inputMode="decimal"
                          placeholder="No limit"
                          aria-label={`${role.name}: ${a.label}: Approval limit (USD)`}
                          value={limits[a.key] ?? ""}
                          onChange={(e) =>
                            setLimits((cur) => ({ ...cur, [a.key]: e.target.value.trim() || null }))
                          }
                        />
                      ) : (
                        <span dir="ltr">{limits[a.key] ?? "No limit"}</span>
                      )
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <span className="text-muted-foreground">Sees in full:</span>
          {KINDS.map((k) => (
            <label key={k.key} className="flex items-center gap-2">
              <Checkbox
                checked={sees.includes(k.key)}
                disabled={!editable}
                onCheckedChange={(v) =>
                  setSees((cur) =>
                    v === true
                      ? [...cur, k.key]
                      : cur.filter((x) => x !== k.key),
                  )
                }
              />
              {k.label}
            </label>
          ))}
        </div>
        {editable && (
          <div className="flex items-center gap-3">
            <Button
              size="sm"
              disabled={!dirty || save.isPending}
              onClick={() => save.mutate()}
            >
              Save changes
            </Button>
            {save.isError && (
              <span className="text-sm text-destructive">
                {errorText(save.error)}
              </span>
            )}
            {save.isSuccess && !dirty && (
              <span className="text-sm text-muted-foreground">Saved.</span>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export default function StaffRoles({ me }: { me: CcMe }) {
  const qc = useQueryClient();
  const canAct = me.areas.staff?.access === "act";
  const roles = useQuery({
    queryKey: ["cc", "staff", "roles"],
    queryFn: ccApi.staffRoles,
  });
  const members = useQuery({
    queryKey: ["cc", "staff", "members"],
    queryFn: ccApi.staffMembers,
  });
  const [email, setEmail] = useState("");
  const [roleKey, setRoleKey] = useState("");
  const [confirming, setConfirming] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["cc", "staff"] });

  const grant = useMutation({
    mutationFn: () => ccApi.grantRole(email.trim(), roleKey),
    onSuccess: () => {
      setEmail("");
      refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (grantId: string) => ccApi.revokeRole(grantId),
    onSuccess: () => {
      setConfirming(null);
      refresh();
    },
  });
  const roleName = (key: string) =>
    roles.data?.find((r) => r.key === key)?.name ?? key;
  const grantable = (roles.data ?? []).filter((r) => !r.locked);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (email.trim() && roleKey) grant.mutate();
  };

  return (
    <div className="space-y-6">
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Roles and rights</h1>
          <p className="text-sm text-muted-foreground">
            Who holds which role, and what each role opens. Every change is
            written to the audit log and applies from the person's next click.
          </p>
        </div>
      </PageHero>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">People with a role</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {canAct && (
            <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
              <div className="space-y-1">
                <Label htmlFor="grant-email">Account email</Label>
                <Input
                  id="grant-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-64"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="grant-role">Role</Label>
                <Select value={roleKey} onValueChange={setRoleKey}>
                  <SelectTrigger
                    id="grant-role"
                    className="w-56"
                    aria-label="Role"
                  >
                    <SelectValue placeholder="Choose a role" />
                  </SelectTrigger>
                  <SelectContent>
                    {grantable.map((r) => (
                      <SelectItem key={r.key} value={r.key}>
                        {r.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Button
                type="submit"
                disabled={!email.trim() || !roleKey || grant.isPending}
              >
                <UserPlus className="h-4 w-4 me-2" aria-hidden="true" />
                Give the role
              </Button>
              {grant.isError && (
                <span className="text-sm text-destructive">
                  {errorText(grant.error)}
                </span>
              )}
            </form>
          )}
          {members.error && (
            <p className="text-sm text-destructive">
              {errorText(members.error)}
            </p>
          )}
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-muted-foreground border-b">
                  <th className="text-start font-medium py-2 pe-4">Person</th>
                  <th className="text-start font-medium py-2 pe-4">Role</th>
                  <th className="text-start font-medium py-2" />
                </tr>
              </thead>
              <tbody>
                {members.data?.map((m) => (
                  <tr
                    key={m.grant_id ?? `admin-${m.user_id}`}
                    className="border-b last:border-0"
                  >
                    <td className="py-2 pe-4">
                      <span translate="no">{m.email}</span>
                      {m.name && (
                        <span className="text-muted-foreground" translate="no">
                          {" "}
                          · {m.name}
                        </span>
                      )}
                      {m.closed && (
                        <Badge variant="outline" className="ms-2">
                          Closed
                        </Badge>
                      )}
                    </td>
                    <td className="py-2 pe-4">{roleName(m.role_key)}</td>
                    <td className="py-2 text-end">
                      {m.from_admin_panel ? (
                        <span className="text-xs text-muted-foreground">
                          Given in the admin panel
                        </span>
                      ) : canAct && m.grant_id ? (
                        confirming === m.grant_id ? (
                          <span className="inline-flex gap-2">
                            <Button
                              size="sm"
                              variant="destructive"
                              disabled={revoke.isPending}
                              onClick={() =>
                                revoke.mutate(m.grant_id as string)
                              }
                            >
                              Take the role away
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => setConfirming(null)}
                            >
                              Keep it
                            </Button>
                          </span>
                        ) : (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => setConfirming(m.grant_id)}
                          >
                            Remove
                          </Button>
                        )
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {revoke.isError && (
            <p className="text-sm text-destructive">
              {errorText(revoke.error)}
            </p>
          )}
        </CardContent>
      </Card>

      {roles.error && (
        <p className="text-sm text-destructive">{errorText(roles.error)}</p>
      )}
      <div className="grid gap-4 xl:grid-cols-2">
        {roles.data?.map((r) => (
          <RoleCard key={r.key} role={r} canAct={canAct} />
        ))}
      </div>
    </div>
  );
}
