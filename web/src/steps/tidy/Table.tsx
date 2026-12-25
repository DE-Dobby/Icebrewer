// The incoming columns: keep, rename, convert.
import { useLayoutEffect, useRef } from "react";
import { t } from "../../core/i18n";
import { cellText, composing, num, typeName } from "../../core/values";
import { changed, decimal, rowProblem, tidyIceberg, tidyTypes } from "./logic";

export type Edit = { from: string; name: string; type: string; drop?: boolean; listed?: { from?: boolean } };
export type Failure = { error: string; column?: string; bad?: number };
export type Column = { name: string; type?: string; example?: unknown; gone?: boolean };
export type TableView = {
  rows: Column[];
  edits: Edit[];
  columns: { name: string }[] | null;
  used: Map<string, number>;
  failure: Failure | null;
  search: string;
  hidden: Set<string>;
  wide: boolean;
};
export type TableActions = {
  keep: (from: string, on: boolean) => void;
  name: (from: string, name: string) => void;
  type: (from: string, type: string) => void;
  size: (from: string, index: number, text: string) => void;
  back: (from: string) => void;
  search: (text: string, list: HTMLElement) => void;
  widen: () => void;
  closed: () => void;
};

/** The engine's words, with how many values are affected when it counts them. */
export function failureText(data: Failure) {
  const named = !data.column || data.error.includes(data.column);
  const count = data.bad ? " · " + t(data.bad === 1 ? "tidyBadOne" : "tidyBad", { n: num(data.bad) }) : "";
  return (named ? "" : data.column + ": ") + data.error + count;
}

const message = (code: string, column: string) =>
  code === "gone" ? t("tidyGone", { column })
  : code === "name" ? t("tidyNeedName")
  : code === "duplicate" ? t("tidyDuplicate")
  : t("tidyBadDecimal");

const typeText = (type: string) => typeName(type) + " · " + type;

export function Table({ view, actions }: { view: TableView; actions: TableActions }) {
  const list = useRef<HTMLDivElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const box = dialog.current;
    if (!box) return;
    if (!box.open) box.showModal();
    // A failed read removes rows, and the focused one may be among them.
    else if (document.activeElement === document.body) box.querySelector<HTMLElement>('[data-f="wide:close"]')!.focus();
  });
  const inner = (
    <>
      {view.rows.length > 10 && (
        <input
          type="search"
          data-f="search"
          placeholder={t("tidySearch", { n: num(view.rows.length) })}
          aria-label={t("fieldFindColumn")}
          value={view.search}
          onInput={(e) => {
            e.stopPropagation();
            actions.search(e.currentTarget.value, list.current!);
          }}
          onChange={() => {}}
          onKeyDown={(e) => {
            if ((e.key !== "Enter" && e.key !== "ArrowDown") || composing(e.nativeEvent)) return;
            e.preventDefault();
            list.current!.querySelector<HTMLElement>(".tidyRow:not([hidden]) .tidyName")?.focus();
          }}
        />
      )}
      <div className="tidyHead">
        <span />
        <span>{t("tidyNameHead")}</span>
        <span>{t("tidyTypeHead")}</span>
        <span />
      </div>
      <div className="tidyList" ref={list}>
        {view.rows.map((column) => (
          <Row key={column.name} column={column} view={view} actions={actions} />
        ))}
        <p className="sfNote tidyNone" hidden={view.rows.some((r) => !view.hidden.has(r.name))}>
          {t("fieldNoMatch")}
        </p>
      </div>
    </>
  );
  return (
    <>
      <button type="button" className="sfLink" data-f="wide" onClick={actions.widen}>
        {t("tidyWide")}
      </button>
      {!view.wide ? (
        inner
      ) : (
        <dialog id="tidyDlg" aria-labelledby="tidyDlgTitle" ref={dialog} onClose={actions.closed}>
          <div className="tidyTop">
            <strong id="tidyDlgTitle">{t("tidyColumnsTitle")}</strong>
            <button type="button" className="bt p" data-f="wide:close" onClick={() => dialog.current!.close()}>
              {t("tidyWideOk")}
            </button>
          </div>
          <div className="tidyBody sf">{inner}</div>
        </dialog>
      )}
    </>
  );
}

function Row({ column, view, actions }: { column: Column; view: TableView; actions: TableActions }) {
  const from = column.name;
  const edit = view.edits.find((e) => e.from === from);
  const isChanged = changed(edit), left = !!edit?.drop;
  const name = edit ? edit.name : from;
  const incoming = column.type ? tidyIceberg(column.type) : "";
  const chosen = edit?.type || "";
  const isDecimal = chosen.startsWith("decimal");
  const other = chosen && !isDecimal && !tidyTypes.includes(chosen);
  const selected = isDecimal ? "decimal" : (tidyTypes.includes(chosen) && chosen !== incoming) || other ? chosen : "";
  const problem = rowProblem(edit, view.used, view.columns);
  const failed = view.failure;
  const wrong = problem
    ? message(problem.code, from)
    : failed && !left && failed.column === name ? failureText(failed) : "";
  const sizes = !left && decimal(edit?.type);
  const text = (value: string, className?: string) => (
    <span key={className ?? value} title={value} className={className}>
      {value}
    </span>
  );
  const example = cellText(column.example ?? "");
  return (
    <div
      className={"tidyRow" + (isChanged ? " changed" : "") + (left ? " left" : "")}
      data-from={from}
      data-example={example}
      data-gone={column.gone ? "1" : ""}
      hidden={view.hidden.has(from)}
    >
      <input
        type="checkbox"
        data-f={"keep:" + from}
        aria-label={t("tidyKeep", { column: from })}
        title={t("tidyKeep", { column: from })}
        checked={!left}
        onChange={(e) => actions.keep(from, e.currentTarget.checked)}
      />
      <input
        className="tidyName"
        data-f={"name:" + from}
        spellCheck={false}
        title={name}
        aria-label={t("tidyRenameOf", { column: from })}
        disabled={left}
        value={name}
        onInput={(e) => actions.name(from, e.currentTarget.value)}
        onChange={() => {}}
        onKeyDown={(e) => {
          const step = ({ ArrowDown: 1, Enter: 1, ArrowUp: -1 } as Record<string, number>)[e.key];
          if (!step || composing(e.nativeEvent)) return;
          e.preventDefault();
          const all = [...e.currentTarget.closest(".tidyList")!.querySelectorAll<HTMLElement>(".tidyRow:not([hidden]) .tidyName")];
          all[all.indexOf(e.currentTarget) + step]?.focus();
        }}
      />
      <select
        className="tidyType"
        data-f={"type:" + from}
        aria-label={t("tidyTypeOf", { column: from })}
        disabled={left}
        value={selected}
        onInput={(e) => actions.type(from, e.currentTarget.value)}
        onChange={() => {}}
      >
        <option value="">{incoming ? typeText(incoming) : t("tidyKeepType")}</option>
        {tidyTypes
          .filter((type) => type !== incoming || type === "decimal")
          .map((type) => (
            <option key={type} value={type}>
              {typeText(type)}
            </option>
          ))}
        {other && <option value={chosen}>{chosen}</option>}
      </select>
      <button
        type="button"
        className=""
        data-f={"back:" + from}
        aria-label={t("tidyPutBack", { column: from })}
        title={t("tidyPutBack", { column: from })}
        disabled={!isChanged}
        onClick={() => actions.back(from)}
      >
        ↺
      </button>
      <div className="tidySub">
        {isChanged && text(edit!.drop ? t("tidyLeftOut") : t("tidyIsChanged"), "flag")}
        {sizes &&
          ["precision", "scale"].map((part, index) => (
            <label key={part} data-part={part}>
              {index ? t("tidyScale") : t("tidyPrecision")}
              <input
                inputMode="numeric"
                data-f={part + ":" + from}
                value={sizes[index]}
                onInput={(e) => actions.size(from, index, e.currentTarget.value)}
                onChange={() => {}}
              />
            </label>
          ))}
        {wrong ? (
          text(wrong, "wrong")
        ) : (
          <>
            {isChanged && !left && name !== from && text(t("tidyWas", { column: from }))}
            {example && text(t("tidyExample", { value: example }))}
          </>
        )}
      </div>
    </div>
  );
}
