// What the jobs page does after a press which it need not be ready for at its
// start. It is part of jobs-more, which keeps the page small (more.ts); what it
// changes of the page it is handed.
import type { ExampleReply, SuggestReply } from "../api/types.ts";
import { lang, t } from "../core/i18n.ts";
import { rdPrevious, rdRuleOf } from "../core/runDate.ts";
import { rdAsk } from "../ui/RunDateDialog.tsx";
import type { Model } from "./model.ts";
import type { Hands } from "./state.ts";

const later = () => new Promise(next => setTimeout(next, 1500));

/** Run every registered job, parents first, as the command "run --all" does. */
export async function runAll({ store, project, asking, schedule, fail }: Hands, cut?: string) {
  try {
    const run_id = cut
      ? (await asking<{ night: unknown; error?: string }>("resume_all", { run_id: cut })) && cut
      : (await asking<{ run_id: string; error?: string }>("run_all"))?.run_id;
    store.set({ nightGoing: !!run_id });
    schedule(0);
    while (run_id) {
      await later();
      const found = await project<{ night: { running: boolean } | null; refused?: Record<string, string>; error?: string }>("night", { run_id });
      if (found.refused) {
        const said = Object.entries(found.refused).map(([job, why]) => job + " · " + why);
        if (said.length) fail(said.join("\n"));
      }
      if (!found.night?.running && (found.night || found.refused)) break;
    }
  } catch (e) {
    fail((e as Error).message);
  }
}

/** Go on with the failed run of the job which holds others back. */
export async function resume({ project, asking, schedule, refuse, fail }: Hands, m: Model) {
  const body = { job: m.id, run_id: m.last!.run_id };
  try {
    type Reply = { going: boolean; refused?: Record<string, string>; error?: string };
    let found = await asking<Reply>("resume_run", body);
    schedule(0);
    while (found?.going) {
      await later();
      found = await project<Reply>("history_run", body);
    }
    for (const why of Object.values(found?.refused ?? {})) refuse(m, why);
  } catch (e) {
    fail((e as Error).message);
  }
}

type DateRule = NonNullable<NonNullable<Model["job"]>["run_date"]>;

/** Which day a job with a run date is to run. */
export function askDate(m: Model, rule: DateRule, date?: string | null) {
  const choice = m.kind === "file" ? { filename: m.file } : m.id;
  return rdAsk({
    choice,
    title: t("rdRunTitle", { job: m.name }),
    job: m.file || rule.file,
    rule: rdRuleOf(rule),
    modes: rule.modes,
    date: date ?? undefined,
    lookup: day => rdPrevious(choice, day),
  });
}

export async function makeExample({ project }: Hands) {
  const made = await project<ExampleReply>("example", { lang: lang() });
  location.href = "/?file=" + encodeURIComponent(made.file);
}

let suggestion: Promise<SuggestReply> | null = null;

export async function suggest({ store, project, id }: Hands, typed: string) {
  const name = typed.trim();
  store.set({ openable: false, filename: "" });
  suggestion = null;
  if (!name) return;
  const pending = (suggestion = project<SuggestReply>("suggest", { name }));
  try {
    const { filename } = await pending;
    if (pending !== suggestion || !id<HTMLInputElement>("jobName").value.trim()) return;
    store.set({ filename, openable: true });
  } catch (e) {
    if (pending === suggestion) store.set({ filename: (e as Error).message });
  }
}

/** Enter in the name waits for the server's file name, then opens it. */
export function openWhenSuggested({ store, id }: Hands) {
  const pending = suggestion;
  pending?.then(
    () => {
      if (suggestion === pending && store.get().createOpen && store.get().openable)
        id<HTMLFormElement>("create").requestSubmit();
    },
    () => {},
  );
}
