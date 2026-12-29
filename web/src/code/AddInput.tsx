// Another table for the step, or one fewer, without leaving the wide screen.
import { useEffect, useState } from "react";
import { reach } from "../core/graph";
import { t } from "../core/i18n";
import { edit, link, state } from "../core/store";

export function AddInput({ step }: { step: string }) {
  const [open, setOpen] = useState(false);
  const given = new Set(state.E.filter((e) => e[1] === step).map((e) => e[0]));
  const options = Object.keys(state.N).filter((k) => !given.has(k) && !reach(state.E, step, k) && !["load", "chk"].includes(state.N[k].t));
  if (!options.length) return null;
  if (!open)
    return (
      <button type="button" className="sfLink addInput" data-f="code:addInputLink" onClick={() => setOpen(true)}>
        {"+ " + t("codeAddTable")}
      </button>
    );
  return (
    <label className="addInput">
      {t("codeAddTable")}
      <select
        autoFocus
        data-f="code:addInput"
        value=""
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          e.stopPropagation();
          setOpen(false);
        }}
        onChange={(e) => {
          setOpen(false);
          if (e.target.value) link(e.target.value, step);
        }}
      >
        <option value="">{t("chooseParent")}</option>
        {options.map((k) => (
          <option key={k} value={k}>{`${state.N[k].n} · ${k}`}</option>
        ))}
      </select>
    </label>
  );
}

/** Takes a table from the step, or says why the code does not let it go. */
export function DropInput({ step, input, kept }: {
  step: string;
  input: string;
  /** Why the table stays, "" where it may go, or null while that is not known yet. */
  kept: () => string | null;
}) {
  const [why, setWhy] = useState({ said: "", code: "" });
  const code = () => JSON.stringify([state.N[step].c[0][1], kept()]);
  const [pressed, setPressed] = useState(false);
  const act = (said: string) => {
    setPressed(false);
    if (said) return setWhy({ said, code: code() });
    edit(() => void state.E.splice(state.E.findIndex((e) => e[0] === input && e[1] === step), 1));
  };
  // Pressed before the code was read: the press is answered once it is.
  useEffect(() => {
    const said = pressed ? kept() : null;
    if (said !== null) act(said);
  });
  // What was said of a press goes with the next thing done. It goes after the
  // press is through: taking it away earlier would move what is being pressed.
  useEffect(() => {
    if (!why.said) return;
    const done = () => setWhy({ said: "", code: "" });
    const later = setTimeout(() => {
      addEventListener("click", done);
      addEventListener("keydown", done);
    });
    return () => {
      clearTimeout(later);
      removeEventListener("click", done);
      removeEventListener("keydown", done);
    };
  }, [why]);
  return (
    <>
      <button
        type="button"
        className="codeDrop"
        data-f={"code:drop:" + input}
        aria-label={t("codeDropTable", { name: state.N[input].n })}
        title={t("codeDropTable", { name: state.N[input].n })}
        onClick={() => {
          const said = kept();
          if (said === null) return setPressed(true);
          act(said);
        }}
      >
        ×
      </button>
      {why.said && why.code === code() && <p className="sqlFail codeKept" role="alert">{why.said}</p>}
    </>
  );
}
