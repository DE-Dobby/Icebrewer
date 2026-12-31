import { lang, t } from "../../core/i18n";
import { num } from "../../core/values";
import { asWritten, crumbs, fileKind, fileSize, shownEntries, type Entry } from "./logic";

export type Listing = {
  folder: string; home: string; project: string; entries: Entry[]; total: number; truncated?: boolean;
  problem?: string; patterns: { type: string; count: number; value: string }[]; complete?: boolean; query?: string; error?: string;
};
/** `needle` is what the list shows: the filter as it was when the list was last drawn. */
export type View = { data?: Listing; filter: string; needle: string; failed: string; folderOnly: boolean };
export type Actions = {
  open: (folder: string) => void;
  home: () => void;
  project: () => void;
  parent: () => void;
  close: () => void;
  pick: (value: string) => void;
  filter: (text: string) => void;
};

// Static markup only, drawn like the step card icons.
const icons = {
  folder: "M1.5 3.5h4.5l1.5 2h7v8h-13z",
  file: "M4 1.5h5L13 5.5v9H4z M9 1.5v4h4",
  parent: "M8 13.5v-10 M4 7l4-4 4 4",
};
const Icon = ({ kind }: { kind: keyof typeof icons }) => (
  <svg className="chooserIcon" viewBox="0 0 16 16" aria-hidden="true">
    <path d={icons[kind]} />
  </svg>
);

const columns = [["", "c-icon"], ["browseName", "c-name"], ["browseKind", "c-kind"], ["browseSize", "c-size"], ["browseModified", "c-time"], ["", "c-go"]];

export function Chooser({ view, actions }: { view: View; actions: Actions }) {
  const { data, folderOnly } = view;
  const entries = data ? shownEntries(data.entries, !!data.complete, view.needle) : [];
  const nothing = !data ? "" : data.problem
    ? t(data.problem === "denied" ? "browseDenied" : "browseMissing")
    : entries.length ? "" : t(view.needle ? "browseNoMatch" : "browseEmpty");
  const note = view.failed || nothing || (data?.truncated ? t("browseMore", { shown: num(entries.length), total: num(data.total) }) : "");
  return (
    <>
      <div className="chooserHead">
        <div className="chooserRow">
          <h2 id="chooserTitle">{t("browseTitle")}</h2>
          <button type="button" className="bt" id="chooserHome" onClick={actions.home}>{t("browseHome")}</button>
          <button type="button" className="bt" id="chooserProject" onClick={actions.project}>{t("browseProject")}</button>
          <button type="button" className="bt" id="chooserClose" onClick={actions.close}>{t("close")}</button>
        </div>
        <nav id="chooserCrumbs" aria-label={t("browseCurrent")}>
          {data && crumbs(data.folder).map((c) => (
            <button key={c.folder} type="button" data-folder={c.folder} aria-current={c.current ? "location" : undefined} onClick={() => actions.open(c.folder)}>
              {c.text}
            </button>
          ))}
        </nav>
        {/* The folders are those of the computer which runs Icebrewer, not of the browser. */}
        <p id="chooserWhere">{t("browseWhere")} <code>docker run -v /data:/data …</code></p>
        <input
          type="search"
          id="chooserFilter"
          placeholder={t("browseFilter")}
          aria-label={t("browseFilter")}
          autoComplete="off"
          value={view.filter}
          onInput={(e) => actions.filter(e.currentTarget.value)}
          onChange={() => {}}
        />
      </div>
      <div id="chooserList">{data && <List data={data} entries={entries} nothing={nothing} folderOnly={folderOnly} actions={actions} />}</div>
      {/* An empty list shows its reason in place. The status line repeats it unseen. */}
      <p id="chooserNote" role="status" className={!view.failed && nothing ? "spoken" : undefined}>{note}</p>
      <div id="chooserFoot">
        <div id="chooserPatterns">
          {data && folderOnly && (
            <button type="button" className="bt p" id="chooserFolder" onClick={() => actions.pick(asWritten(data.folder, data.project))}>
              {t("dsThisFolder")}
            </button>
          )}
          {data && !folderOnly && data.patterns.map((pattern) => (
            <button key={pattern.type} type="button" className="bt" data-pattern={pattern.type} onClick={() => actions.pick(pattern.value)}>
              {t("browseAll", { type: pattern.type, count: num(pattern.count) })}
            </button>
          ))}
        </div>
      </div>
    </>
  );
}

function List(props: { data: Listing; entries: Entry[]; nothing: string; folderOnly: boolean; actions: Actions }) {
  const { data, entries, nothing, folderOnly, actions } = props;
  const up = data.folder !== "/" && (
    <button key="up" type="button" className="chooserParent" data-kind="parent" title={t("browseParent")} aria-label={t("browseParent")} onClick={actions.parent}>
      <Icon kind="parent" />
      <span className="c-name">{t("browseParent")}</span>
    </button>
  );
  if (nothing)
    return (
      <>
        {up}
        <p className="chooserEmpty">{nothing}</p>
      </>
    );
  const when = new Intl.DateTimeFormat(lang(), { dateStyle: "medium", timeStyle: "short" });
  const kinds = { csv: t("formatCsv"), parquet: t("formatParquet"), text: t("browseText") };
  // Folders come first. Mark where the files begin.
  const files = entries.findIndex((e) => !e.dir);
  const rows = entries.map((entry) => {
    const kind = entry.dir ? "folder" : "file";
    const bad = !(folderOnly && !entry.dir) && entry.value === undefined;
    const usable = !(folderOnly && !entry.dir) && !bad;
    const label = usable ? t(entry.dir ? "browseOpen" : "browseChoose", { name: entry.name }) : undefined;
    return (
      <button
        key={entry.name}
        type="button"
        className="chooserItem"
        data-kind={kind}
        disabled={!usable}
        title={bad ? t("browseBadName") : label}
        aria-label={label}
        onClick={() => (entry.dir ? actions.open(entry.value!) : actions.pick(entry.value!))}
      >
        <Icon kind={kind} />
        <span className="c-name">{entry.name}</span>
        <span className="c-kind">{entry.dir ? t("browseFolder") : fileKind(entry.name, kinds)}</span>
        <span className="c-size">{entry.dir ? "—" : fileSize(entry.size, lang())}</span>
        <span className="c-time">{when.format(entry.modified * 1000)}</span>
        <span className="c-go" aria-hidden="true">{entry.dir ? "›" : ""}</span>
      </button>
    );
  });
  if (files > 0) rows.splice(files, 0, <hr key="" className="chooserDivider" />);
  return (
    <>
      <div className="chooserColumns">
        {columns.map(([key, column]) => (
          <span key={column} className={column}>
            {key === "browseName" ? t("browseName") : key === "browseKind" ? t("browseKind") : key === "browseSize" ? t("browseSize") : key === "browseModified" ? t("browseModified") : ""}
          </span>
        ))}
      </div>
      {up}
      {rows}
    </>
  );
}
