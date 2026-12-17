/** S-48 (P5-5): scheduled reports. A saved template of the report builder runs daily, weekly or
 * monthly over the period that has just ended; each recipient gets a file of their own, under
 * their own rights, and is told in the platform and by email (a link, never the data). */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  ccApi,
  type ExportFormat,
  type ReportScheduleRow,
  type ScheduleFrequency,
  type ScheduleInput,
} from "@/lib/controlApi";
import { errorText, plainDate } from "./fileFormat";
import { State } from "./fileParts";
import { FORMAT, TITLE } from "./reportWords";
import { PageHero } from "./PageHero";

const FREQUENCY: Record<ScheduleFrequency, string> = {
  daily: "Every day",
  weekly: "Every week",
  monthly: "Every month",
};
const COVERS: Record<ScheduleFrequency, string> = {
  daily: "The day before",
  weekly: "The week before (Monday to Sunday)",
  monthly: "The month before",
};
const WEEKDAY: string[] = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
];

const when = (iso: string | null) =>
  iso
    ? plainDate(
        new Date(iso).toLocaleString(undefined, {
          dateStyle: "medium",
          timeStyle: "short",
        }),
      )
    : "—";

const hourText = (h: number) => `${String(h).padStart(2, "0")}:00 UTC`;

const EMPTY: ScheduleInput = {
  template_id: "",
  frequency: "monthly",
  hour: 6,
  weekday: null,
  month_day: 1,
  file_format: "xlsx",
  recipients: [],
  active: true,
};

function toInput(s: ReportScheduleRow): ScheduleInput {
  return {
    template_id: s.template.id,
    frequency: s.frequency,
    hour: s.hour,
    weekday: s.weekday,
    month_day: s.month_day,
    file_format: s.file_format,
    recipients: s.recipients,
    active: s.active,
  };
}

function Day({ s }: { s: ReportScheduleRow }) {
  if (s.frequency === "weekly" && s.weekday !== null)
    return <span>{WEEKDAY[s.weekday]}</span>;
  if (s.frequency === "monthly")
    return (
      <span>
        <span>Day of the month</span> <span dir="ltr">{s.month_day}</span>
      </span>
    );
  return null;
}

export default function Schedules() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["cc", "schedules"],
    queryFn: () => ccApi.schedules(),
  });
  const [form, setForm] = useState<ScheduleInput>(EMPTY);
  const [editing, setEditing] = useState<string | null>(null);
  const [asked, setAsked] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const templates = q.data?.templates ?? [];
  const people = q.data?.recipients ?? [];
  const chosen = templates.find((t) => t.id === form.template_id);
  const formats: ExportFormat[] = (["xlsx", "csv", "pdf"] as ExportFormat[]).filter(
    (f) => (chosen?.formats ?? ["xlsx", "csv"]).includes(f),
  );
  const set = (p: Partial<ScheduleInput>) => setForm({ ...form, ...p });
  const nameOf = (id: string) => {
    const p = people.find((x) => x.user_id === id);
    return p?.email ?? p?.name ?? id;
  };

  const save = async () => {
    setError(null);
    if (!form.template_id) {
      setError("Choose a saved template.");
      return;
    }
    if (!form.recipients.some((r) => people.some((p) => p.user_id === r))) {
      setError("Choose who receives the report.");
      return;
    }
    setBusy(true);
    try {
      const known = new Set(people.map((p) => p.user_id));
      await ccApi.saveSchedule(
        { ...form, recipients: form.recipients.filter((r) => known.has(r)) },
        editing ?? undefined,
      );
      await qc.invalidateQueries({ queryKey: ["cc", "schedules"] });
      toast.success("The schedule is saved.");
      setForm(EMPTY);
      setEditing(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const act = async (go: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setError(null);
    try {
      await go();
      await qc.invalidateQueries({ queryKey: ["cc", "schedules"] });
      toast.success(done);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Scheduled reports</h1>
        <p className="text-sm text-muted-foreground">
          A saved template of the report builder runs on a schedule, over the
          period that has just ended. Each recipient gets a file of their own,
          prepared under their own role's rights, and is told in the platform and
          by email with a link to Downloads. The email never holds the data.
        </p>
      </PageHero>
      <State q={q} empty={false} />
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {q.data && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold">My schedules</h2>
          {q.data.schedules.length === 0 ? (
            <p className="text-sm text-muted-foreground">No schedule yet.</p>
          ) : (
            <ul className="space-y-2">
              {q.data.schedules.map((s) => (
                <li key={s.id} className="space-y-1 rounded-lg border p-3 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-medium" dir="auto" translate="no">
                      {s.template.name}
                    </div>
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => {
                          setForm(toInput(s));
                          setEditing(s.id);
                        }}
                      >
                        Edit
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() =>
                          void act(
                            () => ccApi.scheduleActive(s.id, !s.active),
                            s.active ? "The schedule is paused." : "The schedule is on.",
                          )
                        }
                      >
                        {s.active ? "Pause" : "Turn on"}
                      </Button>
                      {asked === s.id ? (
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={busy}
                          onClick={() => {
                            setAsked(null);
                            if (editing === s.id) {
                              setEditing(null);
                              setForm(EMPTY);
                            }
                            void act(
                              () => ccApi.deleteSchedule(s.id),
                              "The schedule is deleted.",
                            );
                          }}
                        >
                          Delete it
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          aria-label="Delete the schedule"
                          onClick={() => setAsked(s.id)}
                        >
                          <Trash2 className="h-4 w-4" aria-hidden="true" />
                        </Button>
                      )}
                    </div>
                  </div>
                  <div className="text-muted-foreground">
                    <span>{FREQUENCY[s.frequency]}</span>
                    {" · "}
                    <Day s={s} />
                    {s.frequency !== "daily" && " · "}
                    <span dir="ltr">{hourText(s.hour)}</span>
                    {" · "}
                    <span dir="ltr">{FORMAT[s.file_format]}</span>
                    {" · "}
                    <span>Recipients</span>
                    {": "}
                    <span dir="ltr">{s.recipients.length}</span>
                    {!s.active && (
                      <>
                        {" · "}
                        <span className="text-amber-600">Paused</span>
                      </>
                    )}
                  </div>
                  <div className="text-muted-foreground">
                    <span>Next run</span>
                    {": "}
                    <span>{s.active ? when(s.next_run_at) : "—"}</span>
                    {" · "}
                    <span>Last run</span>
                    {": "}
                    <span>{when(s.last_run_at)}</span>
                    {s.last_result && (
                      <>
                        {" · "}
                        <span>Files asked for</span>
                        {": "}
                        <span dir="ltr">{s.last_result.files}</span>
                      </>
                    )}
                  </div>
                  {s.last_result?.paused && (
                    <div className="text-xs text-amber-700">{s.last_result.paused}</div>
                  )}
                  {s.last_result?.failed && (
                    <div className="text-xs text-destructive">
                      The last run could not be completed.
                    </div>
                  )}
                  {s.last_result &&
                    Object.entries(s.last_result.left_out).map(([who, why]) => (
                      <div key={who} className="text-xs text-amber-700">
                        <span>Left out</span>
                        {": "}
                        <span dir="ltr" translate="no">
                          {nameOf(who)}
                        </span>
                        {" — "}
                        <span>{why}</span>
                      </div>
                    ))}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {q.data && (
        <section className="space-y-4 rounded-lg border p-4 max-w-2xl">
          <h2 className="text-lg font-semibold">
            {editing ? "Change the schedule" : "New schedule"}
          </h2>
          {templates.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              <span>Save a template in the report builder first.</span>{" "}
              <Link className="text-primary underline" to="/control-center/builder">
                Open the report builder
              </Link>
            </p>
          ) : (
            <>
              <label className="block space-y-1 text-sm">
                <span className="block text-muted-foreground">Template</span>
                <select
                  className="w-full rounded-md border bg-background px-2 py-2 text-sm"
                  value={form.template_id}
                  onChange={(e) =>
                    set({ template_id: e.target.value, file_format: "xlsx" })
                  }
                >
                  <option value="">Choose a saved template</option>
                  {templates.map((t) => (
                    <option key={t.id} value={t.id} translate="no">
                      {t.name}
                    </option>
                  ))}
                </select>
              </label>
              {chosen && (
                <p className="text-xs text-muted-foreground">
                  <span dir="ltr">{chosen.dataset}</span>{" "}
                  <span>{TITLE[chosen.dataset] ?? chosen.dataset_title}</span>
                  {" · "}
                  <span>Each run covers</span>
                  {": "}
                  <span>{COVERS[form.frequency]}</span>
                </p>
              )}
              <div className="flex flex-wrap items-end gap-3">
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">How often</span>
                  <select
                    className="rounded-md border bg-background px-2 py-2 text-sm"
                    value={form.frequency}
                    onChange={(e) => {
                      const f = e.target.value as ScheduleFrequency;
                      set({
                        frequency: f,
                        weekday: f === "weekly" ? 0 : null,
                        month_day: f === "monthly" ? 1 : null,
                      });
                    }}
                  >
                    {(Object.keys(FREQUENCY) as ScheduleFrequency[]).map((f) => (
                      <option key={f} value={f}>
                        {FREQUENCY[f]}
                      </option>
                    ))}
                  </select>
                </label>
                {form.frequency === "weekly" && (
                  <label className="space-y-1 text-sm">
                    <span className="block text-muted-foreground">Day</span>
                    <select
                      className="rounded-md border bg-background px-2 py-2 text-sm"
                      value={form.weekday ?? 0}
                      onChange={(e) => set({ weekday: Number(e.target.value) })}
                    >
                      {WEEKDAY.map((d, i) => (
                        <option key={d} value={i}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {form.frequency === "monthly" && (
                  <label className="space-y-1 text-sm">
                    <span className="block text-muted-foreground">
                      Day of the month
                    </span>
                    <select
                      className="rounded-md border bg-background px-2 py-2 text-sm"
                      value={form.month_day ?? 1}
                      onChange={(e) => set({ month_day: Number(e.target.value) })}
                    >
                      {Array.from({ length: 28 }, (_, i) => i + 1).map((d) => (
                        <option key={d} value={d}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">Hour (UTC)</span>
                  <select
                    className="rounded-md border bg-background px-2 py-2 text-sm"
                    value={form.hour}
                    onChange={(e) => set({ hour: Number(e.target.value) })}
                  >
                    {Array.from({ length: 24 }, (_, h) => h).map((h) => (
                      <option key={h} value={h} dir="ltr">
                        {hourText(h)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">File</span>
                  <select
                    className="rounded-md border bg-background px-2 py-2 text-sm"
                    value={form.file_format}
                    onChange={(e) =>
                      set({ file_format: e.target.value as ExportFormat })
                    }
                  >
                    {formats.map((f) => (
                      <option key={f} value={f} dir="ltr">
                        {FORMAT[f]}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div>
                <p className="text-sm text-muted-foreground mb-1">
                  Recipients (each receives the report under their own role's
                  rights)
                </p>
                <div className="grid gap-1 sm:grid-cols-2">
                  {people.map((p) => (
                    <label key={p.user_id} className="flex items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        checked={form.recipients.includes(p.user_id)}
                        onChange={(e) =>
                          set({
                            recipients: e.target.checked
                              ? [...form.recipients, p.user_id]
                              : form.recipients.filter((x) => x !== p.user_id),
                          })
                        }
                      />
                      <span dir="ltr" translate="no" className="break-all">
                        {p.email ?? p.name ?? p.user_id}
                      </span>
                    </label>
                  ))}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button disabled={busy} onClick={() => void save()}>
                  {editing ? "Save changes" : "Save the schedule"}
                </Button>
                {editing && (
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => {
                      setForm(EMPTY);
                      setEditing(null);
                    }}
                  >
                    Cancel
                  </Button>
                )}
              </div>
            </>
          )}
        </section>
      )}
    </div>
  );
}
