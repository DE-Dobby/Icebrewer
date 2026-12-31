// What a collect step is given and gives: its connections and its tables.
import { useEffect, useState } from "react";
import { has } from "../../core/can";
import { station } from "../../canvas/cards";
import { edge } from "../../core/graph";
import { Station } from "../../canvas/Station";
import { t } from "../../core/i18n";
import { readData, request } from "../../core/server";
import { edit, state } from "../../core/store";
import { tableName, type Example } from "./logic";

/** A new connection, added where it is needed: nothing of the job is left. */
function NewConnection({ added, cancel }: { added: (name: string) => void; cancel: () => void }) {
  const [name, setName] = useState("");
  const [secret, setSecret] = useState("");
  const [failed, setFailed] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const call = async (body: Record<string, unknown>) => {
        const answer = await readData<{ error?: string; revision?: string }>(await request("connections", body));
        if (answer.error) throw Error(answer.error);
        return answer;
      };
      const { revision } = await call({ action: "list" });
      await call({ action: "add", kind: "api", name: name.trim(), secret, revision });
      added(name.trim().toLowerCase());
    } catch (e) {
      setFailed((e as Error).message);
      setBusy(false);
    }
  };
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); void save(); }
    else if (e.key === "Escape") { e.stopPropagation(); cancel(); }
  };
  // The panel takes what is typed in it as a change of the step: these are not.
  return (
    <div className="colAdd" onInput={(e) => e.stopPropagation()} onKeyDown={keys}>
      <label>{t("connNameLabel")}<input autoFocus data-f="colStep:newName" value={name} autoComplete="off" spellCheck={false} autoCapitalize="off" placeholder="bitcoin_node" onChange={(e) => setName(e.target.value)} /></label>
      <label>{t("connApiSecret")}<input type="password" data-f="colStep:newSecret" value={secret} autoComplete="new-password" onChange={(e) => setSecret(e.target.value)} /></label>
      <p className="mu colNote">{t("colConnHint")}</p>
      {failed && <p className="sqlFail" role="alert">{failed}</p>}
      <span>
        <button type="button" className="bt" data-f="colStep:newSave" disabled={busy || !name.trim() || !secret} onClick={() => void save()}>{t("save")}</button>
        <button type="button" className="tx" data-f="colStep:newCancel" onClick={cancel}>{t("connCancel")}</button>
      </span>
    </div>
  );
}

export function Connections({ step, example }: {
  step: string;
  /** Where the code is still as it started: the examples of requests to choose from. */
  example?: { chosen: Example | null; pick: (next: Example | null) => void };
}) {
  const n = state.N[step], chosen = n.conns ?? [];
  const [listed, setListed] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  useEffect(() => {
    let gone = false;
    request("connections", { action: "list" })
      .then((r) => readData<{ items?: { name: string; kind: string }[] }>(r))
      .then((d) => { if (!gone) setListed((d.items ?? []).filter((x) => x.kind === "api").map((x) => x.name)); })
      .catch(() => {});
    return () => { gone = true; };
  }, [step]);
  const known = listed.filter((name) => !chosen.includes(name));
  const set = (conns: string[]) => edit(() => void (n.conns = conns));
  return (
    <div className="colPart">
      <p className="colHead"><b>{t("connection")}</b></p>
      {chosen.map((name) => (
        <span key={name} className="colChip">
          <b>{name}</b> <span className="mu">{t("colAddress")}</span>
          <button type="button" className="tx" data-f={"colStep:dropConn:" + name} aria-label={t("colDrop", { name })} onClick={() => set(chosen.filter((x) => x !== name))}>×</button>
        </span>
      ))}
      {known.length > 0 ? (
        <select data-f="colStep:conn" aria-label={t("chooseConnection")} value="" onChange={(e) => e.currentTarget.value && set([...chosen, e.currentTarget.value])}>
          <option value="">{t("colPick")}</option>
          {known.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
      ) : !chosen.length && !adding && <p className="mu colNote">{t("colNoConn")}</p>}
      {adding
        ? <NewConnection cancel={() => setAdding(false)} added={(name) => { setAdding(false); setListed((old) => [...old, name]); set([...chosen, name]); }} />
        : has("connections.manage") && <button type="button" className="tx" data-f="colStep:newConn" onClick={() => setAdding(true)}>{t("colNewConn")}</button>}
      {example && (
        <label className="colExample">{t("colExample")}
          <select data-f="colStep:example" value={example.chosen ?? ""} onInput={(e) => e.stopPropagation()}
            onChange={(e) => example.pick((e.currentTarget.value || null) as Example | null)}>
            <option value="">{t("colExampleNone")}</option>
            <option value="get">{t("colExampleGet")}</option>
            <option value="pages">{t("colExamplePages")}</option>
            <option value="post">{t("colExamplePost")}</option>
          </select>
        </label>
      )}
    </div>
  );
}

export function Outputs({ step }: { step: string }) {
  const n = state.N[step], tables = n.tables ?? [];
  const [text, setText] = useState<string | null>(null);
  const [wrong, setWrong] = useState(false);
  const add = () => {
    const name = tableName(text ?? "", tables);
    if (!name) return setWrong(!!text?.trim());
    edit(() => {
      // Lines which read the only table go on reading it.
      if (tables.length === 1) state.E = state.E.map((e) => (e[0] === step ? edge(step, e[1], e[2] ?? tables[0]) : e));
      n.tables = [...tables, name];
    });
    setText("");
    setWrong(false);
  };
  const drop = (name: string) => {
    // A step which read this table loses that line; the others keep theirs.
    edit(() => {
      state.E = state.E.filter((e) => e[0] !== step || e[2] !== name);
      n.tables = tables.filter((x) => x !== name);
    });
  };
  return (
    <div className="colPart">
      <p className="colHead">
        <b>{t("colTables")}</b>
        <button type="button" className="tx" data-f="colStep:addTable" onClick={() => setText("")}>{t("colAdd")}</button>
      </p>
      {tables.length > 0 && (
        <ul className="colTables">
          {tables.map((name) => (
            <li key={name}>
              <span className="colName"><Station {...station("sv", "load", "new")} /><b>{name}</b></span>
              <button type="button" className="tx" data-f={"colStep:dropTable:" + name} aria-label={t("colDrop", { name })} onClick={() => drop(name)}>×</button>
            </li>
          ))}
        </ul>
      )}
      {text !== null && (
        <input autoFocus data-f="colStep:tableName" aria-label={t("colTableName")} aria-invalid={wrong} placeholder="blocks" value={text} spellCheck={false} autoCapitalize="off" autoComplete="off"
          onInput={(e) => { e.stopPropagation(); setText(e.currentTarget.value); setWrong(false); }}
          onChange={() => {}}
          onBlur={() => { if (!text.trim()) setText(null); else add(); }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) add();
            else if (e.key === "Escape") { e.stopPropagation(); setText(null); }
          }} />
      )}
      {wrong && <p className="sqlFail">{t("colTableWrong")}</p>}
      <p className="mu colNote">{t(tables.length > 1 ? "colTogether" : "colOneTable")}</p>
    </div>
  );
}
