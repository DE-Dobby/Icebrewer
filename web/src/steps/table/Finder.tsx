import { useEffect, useLayoutEffect, useReducer, useRef } from "react";
import { composing } from "../../core/values";
import { t } from "../../core/i18n";
import { useTableData } from "./data";
import type { TableHost } from "./host";
import { finderItems, partitionLabel, shownSchema, sortLabel, splitName, tbType, type Item } from "./model";

export type FinderOpen = { serial: number; key: string };
type Props = { host: TableHost; open: FinderOpen | null; lang: string };

const lastSchema = () => {
  const found = document.cookie.match(/(?:^|; )schema=([^;]*)/);
  return found ? decodeURIComponent(found[1]) : "";
};

export function Finder({ host, open, lang }: Props) {
  const { data, num } = host;
  useTableData(data);
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const dialog = useRef<HTMLDialogElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const tables = useRef<HTMLDivElement>(null);
  // One open finder, kept across redraws as the old page kept it.
  const f = useRef({ key: "", schema: "", index: -1, want: "", query: "", serial: 0, timer: 0 }).current;

  const isOpen = !!dialog.current?.open;
  const found = data.catalog.data;
  const query = f.query.trim();
  if (isOpen) f.schema = shownSchema(found, f.schema);
  const { items, more } = isOpen ? finderItems(found, f.query, f.schema) : { items: [] as Item[], more: 0 };
  if (isOpen) {
    if (f.want && items.length) {
      f.index = items.findIndex((i) => i.name === f.want);
      f.want = "";
    }
    // While the list is read again the highlight keeps its place.
    if (found && query) f.index = Math.min(Math.max(f.index, 0), items.length - 1);
    if (found && f.index >= items.length) f.index = -1;
  }
  const item: Item | undefined = items[f.index];
  const schemas = found?.schemas || [];
  const at = schemas.findIndex((s) => s.name === f.schema);

  useLayoutEffect(() => {
    if (!open) return;
    const n = host.step(open.key)!, name = n.c[0][1];
    Object.assign(f, { key: open.key, schema: splitName(name)[0] || lastSchema(), index: -1, want: name, query: "" });
    search.current!.value = "";
    dialog.current!.showModal();
    search.current!.focus();
    // Ask first, so that the last failure and its Retry are not shown while asking again.
    data.loadCatalog(true);
    redraw();
  }, [open?.serial]);
  useLayoutEffect(() => {
    if (item) document.getElementById("fdTable" + f.index)?.scrollIntoView({ block: "nearest" });
  }, [f.index, item?.name]);

  // Moving through the list must not load every table passed on the way.
  const entry = item && !item.off && !item.typed ? data.details.get(item.name) : undefined;
  useEffect(() => {
    if (!item || item.off || item.typed) return;
    const name = item.name;
    if (data.details.get(name)) return void data.loadDetail(name);
    const timer = setTimeout(() => data.loadDetail(name), 200);
    return () => clearTimeout(timer);
  }, [item?.name, item?.off, item?.typed, !entry]);

  const close = () => dialog.current!.close();
  const choose = (value: string, kind: "existing" | "new") => {
    const key = f.key, n = host.step(key);
    close();
    if (!n) return;
    host.setTable(key, value);
    n.tableKind = kind;
    n.typingTable = false;
    const schema = splitName(value)[0];
    if (schema) document.cookie = "schema=" + encodeURIComponent(schema) + "; Path=/; Max-Age=31536000; SameSite=Strict";
    host.select(key);
    host.checkRawTargets();
    // The choice is an edit: it is kept in the draft and Undo takes it back.
    host.stale();
    host.draw();
    document.querySelector<HTMLElement>(
      "#tableStep " + (kind === "new" ? (schema ? "#newName" : "#newSchema") : ":is(#changeTable,[data-c='0'])"),
    )?.focus();
  };
  const accept = () => {
    const typed = f.query.trim();
    if (item?.off) return;
    if (item) choose(item.name, item.typed && data.catalog.data && !data.catalog.data.capped ? "new" : "existing");
    else if (splitName(typed)[0] && splitName(typed)[1]) choose(typed, "existing");
  };
  const toSchema = (name: string) => {
    f.schema = name;
    f.index = -1;
    f.query = "";
    search.current!.value = "";
    redraw();
  };
  const move = (event: React.KeyboardEvent) => {
    if (composing(event.nativeEvent)) return;
    const step = ({ ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10 } as Record<string, number>)[event.key];
    const edge = event.currentTarget.id !== "fdSearch" &&
      ({ Home: 0, End: items.length - 1 } as Record<string, number>)[event.key];
    if (step !== undefined) f.index = Math.min(items.length - 1, Math.max(0, f.index < 0 && step < 0 ? 0 : f.index + step));
    else if (edge !== false && edge !== undefined) f.index = edge;
    else if (event.key === "Enter") {
      event.preventDefault();
      accept();
      return;
    } else return;
    event.preventDefault();
    redraw();
  };

  const message = data.catalog.error ? (
    <div className="fdMsg error">
      {t("tbNoCatalog") + " " + data.catalog.error + " "}
      <button className="bt" id="fdRetry" onClick={() => {
        data.forgetCatalog();
        data.loadCatalog(true);
        redraw();
        search.current!.focus();
      }}>{t("tbRetry")}</button>
      <br />
      {t("tbTypeStill")}
    </div>
  ) : !found ? <div className="fdMsg">{t("tbLoadingList")}</div>
    : !items.length ? <div className="fdMsg">{query ? t("tbNoResult") : t("tbNoTables")}</div>
    : more ? <div className="fdMsg">{t("tbMore", { count: num(more) })}</div>
    : found.capped ? <div className="fdMsg">{t("tbCapped")}</div> : null;
  const activedescendant = item ? "fdTable" + f.index : undefined;

  return (
    <dialog id="finderDlg" aria-labelledby="finderTitle" ref={dialog}>
      <div className="tsTop">
        <strong id="finderTitle">{t("tbFind")}</strong>
        <input type="search" id="fdSearch" autoComplete="off" spellCheck={false} aria-label={t("tbSearch")} placeholder={t("tbSearch")}
          aria-controls="fdTables" aria-activedescendant={activedescendant} ref={search} onKeyDown={move}
          onInput={(e) => {
            e.stopPropagation();
            f.query = e.currentTarget.value;
            f.index = 0;
            f.want = "";
            redraw();
          }} />
        <button className="bt" id="fdClose" onClick={close}>{t("close")}</button>
        <button className="bt p" id="fdSelect" disabled={!!item?.off || (!item && !splitName(query)[0])} onClick={accept}>{t("tbSelect")}</button>
      </div>
      <div className="fdCols">
        <section>
          <div className="fdHead">{t("tbCatalog")}</div>
          <div className="fdCat">
            <b id="fdCatalog">{isOpen ? found?.catalog || "…" : ""}</b>
            <small id="fdCatalogNote">{found?.catalog === "local" ? t("tbLocalCatalog") : ""}</small>
          </div>
          <div className="fdHead">{t("tbSchema")}</div>
          <div className="fdList" role="listbox" tabIndex={0} id="fdSchemas" aria-label={t("tbSchema")}
            aria-activedescendant={at >= 0 ? "fdSchema" + at : undefined}
            onClick={(event) => {
              const row = (event.target as HTMLElement).closest<HTMLElement>("[data-schema]");
              if (!row || row.getAttribute("aria-disabled")) return;
              toSchema(schemas[+row.dataset.schema!].name);
            }}
            onKeyDown={(event) => {
              if (composing(event.nativeEvent)) return;
              const open = schemas.filter((s) => s.selectable !== false);
              const now = open.findIndex((s) => s.name === f.schema);
              const next = ({ ArrowDown: now + 1, ArrowUp: now - 1, Home: 0, End: open.length - 1 } as Record<string, number>)[event.key];
              if (event.key === "Enter") {
                event.preventDefault();
                f.index = 0;
                redraw();
                tables.current!.focus();
                return;
              }
              if (next === undefined) return;
              event.preventDefault();
              if (open[next]) toSchema(open[next].name);
            }}>
            {isOpen && schemas.map((s, i) => (
              <div key={s.name} role="option" id={"fdSchema" + i} data-schema={i} aria-selected={s.name === f.schema && !query}
                aria-disabled={s.selectable === false || undefined} title={s.selectable === false ? t("tbNested") : undefined}>
                <span>{s.name}</span>
                <small>{s.tables == null ? "" : num(s.tables)}</small>
              </div>
            ))}
          </div>
          <button className="fdAdd" id="fdNewSchema" onClick={() => {
            close();
            const n = host.step(f.key);
            if (!n) return;
            n.tableKind = "new";
            n.typingTable = false;
            if (data.exists(n.c[0][1])) {
              host.setTable(f.key, "");
              host.stale();
            }
            host.draw();
            const field = document.querySelector<HTMLInputElement>("#newSchema")!;
            field.value = "";
            field.focus();
          }}>{"+ " + t("tbNewSchema")}</button>
        </section>
        <section>
          <div className="fdHead" id="fdTablesHead">
            {!isOpen ? "" : query ? t("tbResults") : f.schema ? t("tbTablesIn", { schema: f.schema }) : t("tbTables")}
          </div>
          <div id="fdMessage" role="status">{isOpen ? message : null}</div>
          <div className="fdList" role="listbox" tabIndex={0} id="fdTables" aria-labelledby="fdTablesHead"
            aria-activedescendant={activedescendant} ref={tables} onKeyDown={move}
            onClick={(event) => {
              const row = (event.target as HTMLElement).closest<HTMLElement>("[data-item]");
              if (!row) return;
              f.index = +row.dataset.item!;
              redraw();
            }}
            onDoubleClick={(event) => {
              if ((event.target as HTMLElement).closest("[data-item]")) accept();
            }}>
            {items.map((x, i) => {
              const count = data.details.get(x.name)?.data?.rows;
              return (
                <div key={x.name} role="option" id={"fdTable" + i} data-item={i} aria-selected={i === f.index}
                  aria-disabled={x.off || undefined} title={x.off ? t("tbUnusable") : undefined}>
                  <span>{x.label}</span>
                  {count != null ? <small>{t("tbRows", { count: num(count) })}</small> : null}
                </div>
              );
            })}
          </div>
          <button className="fdAdd" id="fdNewTable" hidden={isOpen && (!f.schema || !!query)} onClick={() => choose(f.schema + ".", "new")}>
            {isOpen ? "+ " + t("tbNewIn", { schema: f.schema }) : ""}
          </button>
        </section>
        <section id="fdDetail" aria-live="polite">
          {isOpen ? <Detail host={host} item={item} lang={lang} retry={() => {
            data.details.delete(item!.name);
            search.current!.focus();
            redraw();
          }} /> : null}
        </section>
      </div>
    </dialog>
  );
}

function Detail({ host, item, lang, retry }: { host: TableHost; item: Item | undefined; lang: string; retry: () => void }) {
  if (!item) return <div className="fdMsg">{t("tbPickOne")}</div>;
  const head = <div className="fdHead">{item.name}</div>;
  if (item.off) return <>{head}<div className="fdMsg">{t("tbUnusable")}</div></>;
  if (item.typed) return <>{head}<div className="fdMsg">{t("tbNewNote")}</div></>;
  const entry = host.data.details.get(item.name);
  if (entry?.data) {
    const d = entry.data;
    const kv = (a: string, b: string) => <div className="fdKv"><span>{a}</span><span>{b}</span></div>;
    return (
      <>
        {head}
        {d.columns.map((c) => (
          <div className="fdKv" key={c.name}>
            <b>{c.name}</b>
            <span>{host.typeName(tbType(c.type)) + (c.required ? " · " + t("tbRequired") : "")}</span>
          </div>
        ))}
        <div style={{ marginTop: "8px" }} />
        {d.partition.length ? kv(t("tbPartition"), d.partition.map(partitionLabel).join(", ")) : null}
        {d.sort.length ? kv(t("tbSort"), d.sort.map(sortLabel).join(", ")) : null}
        {d.rows != null ? kv(t("rowCount"), host.num(d.rows)) : null}
        {d.updated ? kv(t("tbUpdated"), new Date(d.updated).toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" })) : null}
        {d.format ? kv(t("tbFormat"), String(d.format)) : null}
      </>
    );
  }
  if (entry?.error)
    return (
      <>
        {head}
        <div className="fdMsg error">
          {entry.error + " "}
          <button className="bt" id="fdDetailRetry" onClick={retry}>{t("tbRetry")}</button>
        </div>
      </>
    );
  return <>{head}<div className="fdMsg">{t("tbLoading")}</div></>;
}
