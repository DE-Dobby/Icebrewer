// The Tidy columns step. Its rows and new columns are n.build, which the model
// writes into the job.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { t } from "../../core/i18n";
import { editorRead } from "../../core/server";
import { edit, on, redraw, state, stepId } from "../../core/store";
import { stepInfo, stepParent } from "../../core/steps";
import { nameMap } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { StepButton, StepFailure, StepNote } from "../../ui/StepParts";
import { Effect } from "./Effect";
import { NewColumns, type Col, type ColumnsView, type FormActions, type FormState } from "./Form";
import { changed, decimal, decimalOk, formProblem, formResult, names, tidyBlankForm, tidyFormSQL, tidyParse, tidySame, typed } from "./logic";
import { build, effectKey, effects, keep } from "./state";
import { Table, type TableActions, type TableView } from "./Table";
import { usePreview } from "./usePreview";
import { ParentStep } from "../../ui/ParentStep";

// What is searched for in each step's columns stays until the page is left.
const searches = new Map<number, string>();

/** The columns whose name, incoming or new, does not hold what is searched for. */
function hiddenBy(made: ReturnType<typeof build>, columns: Col[], query: string) {
  const all = [...columns.map((c) => c.name), ...made.edits.map((e) => e.from)];
  const wanted = query.toLowerCase();
  return new Set(wanted ? all.filter((from) => !(from + "\n" + (made.edits.find((e) => e.from === from)?.name ?? from)).toLowerCase().includes(wanted)) : []);
}

// The open column list of a new column, with what was searched for in it, stays
// through a change of tab or step.
let shown: { step: number; open: { id: string; search: string } | null } = { step: 0, open: null };

export function Tidy({ step, n }: PanelProps) {
  const box = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  const [search, setSearch] = useState(() => searches.get(stepId(n)) || "");
  const wait = useRef(300);
  const id = stepId(n);
  const [open, show] = useState(() => (shown.step === id ? shown.open : null));
  const setOpen = (next: { id: string; search: string } | null) => {
    shown = { step: id, open: next };
    show(next);
  };
  const parent = stepParent(step);
  const info = parent ? stepInfo(step) : null;
  const columns = (info?.columns || null) as Col[] | null;
  const made = build(n), form = made.form;
  // Which rows the search hides. Decided on a search or a click, not while a name is typed.
  const [hidden, setHidden] = useState(() => hiddenBy(made, columns || [], search));
  const known = new Set((columns || []).map((c) => c.name));
  // Settings for columns that are not there any more stay on screen.
  const rows = [...(columns || []), ...made.edits.filter((e) => !known.has(e.from)).map((e) => ({ name: e.from, gone: !!columns }))];
  const failure = parent ? effects.get(effectKey(step)) : undefined;
  const preview = usePreview(step, n, columns || []);

  const focus = (name: string) => box.current?.querySelector<HTMLElement>(`[data-f="${CSS.escape(name)}"]`)?.focus({ preventScroll: true });
  const hide = (query: string) => setHidden(hiddenBy(build(state.N[step]), columns || [], query));
  // Columns which arrive under a kept search are searched too.
  const listed = JSON.stringify(columns?.map((c) => c.name));
  useLayoutEffect(() => {
    hide(search);
  }, [listed]);
  // And the names which Undo or Redo puts back, which no box of the list typed.
  const again = useRef(() => {});
  // Undo may have taken this very step away, before the panel is closed.
  again.current = () => state.N[step] && hide(search);
  useEffect(() => on("undone", () => again.current()), []);
  // A click that changes the step.
  const change = (mutate: () => void, name?: string) => {
    flushSync(() => {
      edit(mutate);
      hide(search);
    });
    if (name) focus(name);
  };
  const row = (from: string) => {
    const now = keep(n);
    let found = now.edits.find((e) => e.from === from);
    if (!found) now.edits.push((found = { from, name: from, type: "" }));
    return found;
  };
  // Forget a row that differs in nothing.
  const trim = (from: string) => {
    const now = keep(n);
    now.edits = now.edits.filter((e) => e.from !== from || e.listed || changed(e));
  };
  const forget = (from: string, focused: string) =>
    change(() => {
      const now = keep(n);
      now.edits = now.edits.filter((e) => e.from !== from);
    }, focused);
  const onRow = (from: string, kind: string, mutate: () => void) => {
    wait.current = 600;
    edit(() => {
      mutate();
      trim(from);
    }, `${id}:${kind}:${from}`);
  };

  const tableActions: TableActions = {
    keep: (from, on) => {
      if (on || !columns || known.has(from)) return onRow(from, "keep", () => void (row(from).drop = !on));
      // A column which is not there any more has nothing to leave out: its
      // settings go, and the focus goes to the row beside it.
      const seen = rows.filter((r) => !hidden.has(r.name));
      const at = seen.findIndex((r) => r.name === from), beside = seen[at + 1] ?? seen[at - 1];
      forget(from, beside ? "keep:" + beside.name : "new");
    },
    name: (from, name) => onRow(from, "name", () => void (row(from).name = name)),
    type: (from, type) => onRow(from, "type", () => void (row(from).type = type === "decimal" ? "decimal(18,2)" : type)),
    size: (from, index, text) => {
      wait.current = 600;
      edit(() => {
        const entry = row(from), value = decimal(entry.type)!;
        value[index] = typed(text);
        entry.type = `decimal(${value[0]},${value[1]})`;
      }, `${id}:size${index}:${from}`);
    },
    back: (from) => forget(from, "name:" + from),
    search: (text, list) => {
      // What follows the list stays where it is while searching.
      list.style.height = text ? list.style.height || list.offsetHeight + "px" : "";
      setSearch(text);
      searches.set(id, text);
      hide(text);
    },
    widen: () => {
      flushSync(() => setWide(true));
      focus(rows.length > 10 ? "search" : "name:" + rows[0].name);
    },
    // The list goes back to the panel with what was changed in it.
    closed: () => {
      flushSync(() => setWide(false));
      focus("wide");
    },
  };

  const closeForm = (name: string) => {
    setOpen(null);
    change(() => void delete keep(n).form, name);
  };
  const backTo = (f: FormState) => (f.at === null ? "new" : "edit:" + f.at);
  // The written SQL of an added column as a form, when a form says exactly the same.
  const readForm = (sql: string, known: Col[], show: (next: object | null) => void) => {
    const found = tidyParse(sql, known);
    if (!found?.condition) return show(found);
    const types = nameMap(known.map((c) => [c.name, c.type]));
    editorRead("conditions", { sql: found.condition, types })
      .then((data) => {
        if (!data.rows) return show(null);
        const read = data.rows.rows.map((r: Record<string, string>) => ({ ...r, type: types[r.col], a: r.a ?? "", b: r.b ?? "" }));
        const next = { ...tidyBlankForm("case"), match: data.rows.match, rows: read, then: found.then, else: found.else };
        const written = tidyFormSQL(next, known, false) as { sql?: string };
        show(written.sql && tidySame(sql, written.sql) ? next : null);
      })
      .catch(() => show(null));
  };
  const openForm = (index: number) => {
    const column = made.add[index];
    const kept = { at: index, name: column.name, type: column.type || "", opened: column.sql };
    const written = { ...tidyBlankForm("sql"), sql: column.sql };
    const show = (next: object) => {
      setOpen(null);
      change(() => void (keep(state.N[step]).form = { ...next, ...kept } as FormState), "form:name");
    };
    // Without the columns no form can be told: the text, until they are known.
    if (!columns) return show({ ...written, early: true });
    readForm(column.sql, columns, (next) => {
      const now = state.N[step];
      if (now && build(now).add[index]?.sql === column.sql && !build(now).form) show(next || written);
    });
  };
  // The columns arrived after a column was opened.
  useLayoutEffect(() => {
    if (!columns) return;
    const early = build(n).form;
    if (!early?.early) return;
    // Who is in the box of the text has begun to edit it.
    if (document.activeElement?.getAttribute("data-f") === "form:sql") return void delete early.early;
    readForm(early.opened!, columns, (next) => {
      const now = state.N[step], form = now && build(now).form;
      if (!form?.early) return;
      delete form.early;
      if (!next || document.activeElement?.getAttribute("data-f") === "form:sql") return;
      // As it was opened, not a change of the user's: nothing to undo.
      keep(now).form = { ...next, at: form.at, name: form.name, type: form.type, opened: form.opened } as FormState;
      redraw();
    });
  }, [!!columns]);

  const formActions: FormActions = {
    type: (mutate) =>
      edit(() => {
        delete keep(n).form!.early;
        mutate(keep(n).form!);
      }, `${id}:form`),
    choose: (mutate, name) => {
      setOpen(null);
      change(() => {
        delete keep(n).form!.early;
        mutate(keep(n).form!);
      }, name);
    },
    open: (next, name) => {
      flushSync(() => setOpen(next));
      focus(name);
    },
    search: (text) => {
      if (open) open.search = text;
    },
    apply: () => {
      const f = form!, result = formResult(f, columns || []) as { sql?: string };
      const column = { name: f.name.trim(), sql: result.sql!, type: f.type };
      const index = f.at ?? made.add.length;
      setOpen(null);
      change(() => {
        const now = keep(n);
        now.add[index] = column;
        delete now.form;
      }, "edit:" + index);
    },
    cancel: () => closeForm(backTo(form!)),
    escape: () => {
      if (!open) return closeForm(backTo(form!));
      const name = open.id;
      flushSync(() => setOpen(null));
      focus(name);
    },
    edit: openForm,
    remove: (index) =>
      change(() => {
        const now = keep(n);
        now.add.splice(index, 1);
        if (now.form && now.form.at! > index) now.form.at!--;
      }, "new"),
    add: () => {
      setOpen(null);
      change(() => void (keep(n).form = tidyBlankForm() as FormState), "form:name");
    },
  };

  const table: TableView = {
    rows,
    edits: made.edits,
    columns,
    used: names(made, columns),
    failure: failure?.error ? failure : null,
    search: rows.length > 10 ? search : "",
    hidden,
    wide: wide && rows.length > 0,
  };
  const view: ColumnsView = {
    step,
    added: made.add,
    form,
    columns,
    open,
    canApply: !!form && !formProblem(made, columns || []) && !!(formResult(form, columns || []) as { sql?: string }).sql && !(form.type.startsWith("decimal") && !decimalOk(form.type)),
    preview,
    hasInput: !!parent,
  };
  return (
    <>
      <div className="fs"><ParentStep step={step} needed={1} /></div>
      <div id="tidy" className="sf" ref={box}>
        {!parent && <StepNote>{t("tidyNoInput")}</StepNote>}
        {info?.error && <StepFailure step={step} message={info.error} />}
        {info && !columns && (info.loading || !info.unknown ? (
          <StepNote>{t("fieldReading")}</StepNote>
        ) : (
          <>
            <StepNote>{t("tidyColumnsUnknown")}</StepNote>
            <StepButton
              className="bt"
              id="load"
              onClick={() => {
                stepInfo(step, 0, true);
                redraw();
              }}
            >
              {t("tidyLoadColumns")}
            </StepButton>
          </>
        ))}
        {rows.length > 0 && <Table view={table} actions={tableActions} />}
        <NewColumns view={view} actions={formActions} />
      </div>
      <Effect step={step} n={n} wait={wait} />
      <KnownLists step={step} />
    </>
  );
}
