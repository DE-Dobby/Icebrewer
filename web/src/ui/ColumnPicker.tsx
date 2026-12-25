import { useState } from "react";
import { t } from "../core/i18n";
import type { Column } from "../core/steps";
import { composing, typeName } from "../core/values";

type Props = {
  columns: Column[] | null; value: string; open: boolean; search: string; label: string; id: string;
  problem: boolean; cond?: number;
  /** More data- attributes of the button. */
  mark?: Record<string, string | number>;
  onOpen: (show: boolean) => void; onSearch: (text: string) => void; onPick: (column: Column) => void;
  /** No columns and no read on its way: asks for them again. */
  unread?: () => void;
};

export function ColumnButton({ columns, value, open, label, id, problem, cond, mark, onOpen }: Props) {
  const found = columns?.find((c) => c.name === value);
  return (
    <button
      type="button"
      className="sfCombo"
      data-f={id}
      data-cond={cond}
      {...mark}
      aria-invalid={problem || undefined}
      aria-haspopup="listbox"
      aria-expanded={open}
      aria-label={label + " " + (value || "")}
      title={value || ""}
      onClick={() => onOpen(!open)}
    >
      <span>
        {value || <span className="mu">{t("fieldChooseColumn")}</span>}
        {found && (
          <>
            {" "}
            <small>{found.typeName ?? typeName(found.type)}</small>
          </>
        )}
      </span>
      <span className="mu">▾</span>
    </button>
  );
}

export function ColumnList({ columns, value, search, id, onOpen, onSearch, onPick, unread }: Props) {
  const [query, setQuery] = useState(search);
  const shown = columns?.filter((c) => c.name.toLowerCase().includes(query.toLowerCase()));
  const keys = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (composing(e.nativeEvent)) return;
    const pop = e.currentTarget, input = pop.querySelector("input")!;
    const options = [...pop.querySelectorAll<HTMLButtonElement>(".sfList button")];
    const at = options.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onOpen(false);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = at + (e.key === "ArrowDown" ? 1 : -1);
      (next < 0 ? input : options[Math.min(next, options.length - 1)])?.focus();
    } else if (e.key === "Enter" && e.target === input) {
      e.preventDefault();
      options[0]?.click();
    }
  };
  return (
    <div className="sfPop" onKeyDown={keys}>
      <input
        type="search"
        aria-label={t("fieldFindColumn")}
        placeholder={t("fieldFindColumn")}
        defaultValue={search}
        data-f={id + ":search"}
        onInput={(e) => {
          e.stopPropagation();
          onSearch(e.currentTarget.value);
          setQuery(e.currentTarget.value);
        }}
      />
      <div className="sfList" role="listbox">
        {/* Typing may start before the columns arrive. */}
        {!shown && unread ? (
          <>
            <p className="sfNote">{t("fieldColumnsUnknown")}</p>
            <button
              type="button"
              className="bt"
              data-f={id + ":load"}
              onClick={(e) => {
                // The button goes away: the list stays in the hands of the keyboard.
                e.currentTarget.closest(".sfPop")!.querySelector("input")!.focus();
                unread();
              }}
            >
              {t("fieldLoadColumns")}
            </button>
          </>
        ) : !shown ? (
          <p className="sfNote">{t("fieldReading")}</p>
        ) : !shown.length ? (
          <p className="sfNote">{t("fieldNoMatch")}</p>
        ) : (
          shown.map((c) => (
            <button
              key={c.name}
              type="button"
              className="sfOption"
              role="option"
              aria-selected={c.name === value}
              title={c.name}
              data-name={c.name}
              onClick={() => onPick(c)}
            >
              <span>{c.name}</span>
              <span className="sfExample">{c.example ?? ""}</span>
              <small>{c.typeName ?? typeName(c.type)}</small>
            </button>
          ))
        )}
      </div>
    </div>
  );
}
