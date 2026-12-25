// Key and group columns are chosen from a list, never typed. A name the list
// does not have, from an older job, stays on its chip and is marked.
import { useLayoutEffect, useRef, useState } from "react";
import { t } from "../../core/i18n";
import { typeName } from "../../core/values";
import { ColumnButton, ColumnList } from "../../ui/ColumnPicker";
import type { Column } from "../../core/steps";

type Props = {
  field: 2 | 3; label: string; chosen: string[]; offered: { name: string; type?: string; example?: string }[];
  reading: boolean; free?: boolean; single?: boolean; open: boolean; setOpen: (open: boolean) => void; kept: { search: string };
  mark: (value: string) => string | false | 0 | undefined; save: (list: string[]) => void;
};

export function Keys({ field, label, chosen, offered, reading, free, single, open, setOpen, kept, mark, save }: Props) {
  const id = "pick" + field;
  const box = useRef<HTMLDivElement>(null);
  const [search, setTyped] = useState(open ? kept.search : "");
  const setSearch = (text: string) => setTyped((kept.search = text));
  const focus = useRef<(() => void) | null>(null);
  const to = (name: string) => box.current!.closest("#tableStep")!.querySelector<HTMLElement>(`[data-f="${CSS.escape(name)}"]`);
  useLayoutEffect(() => {
    const button = box.current!.querySelector<HTMLElement>("button.sfCombo");
    if (button) button.dataset.pick = String(field);
    focus.current?.();
    focus.current = null;
  });
  // With no columns to list, the name searched for can still be used.
  const listed: Column[] = free && !reading
    ? search.trim() ? [{ name: search.trim(), type: "", typeName: "" }] : []
    : offered.map((c) => ({ name: c.name, type: c.type || "", typeName: c.type ? typeName(c.type) : "", example: c.example }));
  const show = (next: boolean) => {
    setSearch("");
    setOpen(next);
    focus.current = () => to(next ? id + ":search" : id)?.focus({ preventScroll: true });
  };
  const change = (list: string[]) => {
    setOpen(false);
    save(list);
  };
  const problems = [...new Set(chosen.map(mark).filter(Boolean))];
  const picker = {
    columns: reading ? null : listed, value: "", search, label, id, open, problem: false,
    cond: undefined as unknown as number, onOpen: show, onSearch: setSearch,
    onPick: (column: Column) => {
      change(single ? [column.name] : [...chosen, column.name]);
      setSearch("");
      focus.current = () => (to(id) ?? to(`${id}:remove:${column.name}`))?.focus({ preventScroll: true });
    },
  };
  return (
    <div className="sf" data-columns={field} ref={box}>
      <div className="tsField">{label}</div>
      <div className="tsCols">
        {chosen.map((value, i) => {
          const problem = mark(value);
          return (
            <span key={value} className={problem ? "tsCol bad" : "tsCol"} data-chip={value}>
              <span>{(problem ? "⚠ " : "") + value}</span>
              <button type="button" className="" data-f={`${id}:remove:${value}`} aria-label={t("tbRemoveColumn", { column: value })}
                onClick={() => {
                  const next = chosen[i + 1] ?? chosen[i - 1];
                  change(chosen.filter((_, at) => at !== i));
                  focus.current = () => to(next === undefined ? id : `${id}:remove:${next}`)?.focus({ preventScroll: true });
                }}>✕</button>
            </span>
          );
        })}
      </div>
      {offered.length || free || reading || open ? <ColumnButton {...picker} /> : null}
      {open ? <ColumnList {...picker} /> : null}
      {problems.map((problem) => (
        <p className="sfNote bad" key={String(problem)}>
          {"⚠ " + chosen.filter((v) => mark(v) === problem).join(", ") + " · " + problem}
        </p>
      ))}
    </div>
  );
}
