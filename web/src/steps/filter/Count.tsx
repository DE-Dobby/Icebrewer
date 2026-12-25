// How many rows stay. Never a number for anything but the current input and condition.
import { useEffect, useRef, useState } from "react";
import { lang, t } from "../../core/i18n";
import { stepAsk, stepParent, stepSignature } from "../../core/steps";
import { redraw } from "../../core/store";
import type { Step } from "../../core/types";
import { num } from "../../core/values";
import { StepFailure } from "../../ui/StepParts";
import { conditionProblem, counts, era, type Count as Answer } from "./state";

/** `wait` is how long typing has to rest before the engine is asked. */
export function Count({ step, n, wait }: { step: string; n: Step; wait: React.RefObject<number> }) {
  const box = useRef<HTMLDivElement>(null);
  const [answer, setAnswer] = useState<{ signature: string; data: Answer }>();
  const [busy, setBusy] = useState(false);
  const connected = !!stepParent(step);
  const condition = n.c[0][1].trim();
  const unfinished = !condition || !!conditionProblem(step, n);
  const signature = connected && !unfinished ? JSON.stringify([stepSignature(step), condition]) : "";
  const current = useRef(signature);
  current.current = signature;
  const ask = async (load: boolean) => {
    const asked = era, mine = signature;
    setBusy(true);
    const data = (await stepAsk(step, { mode: "count", condition, load }).catch((e) => ({ error: e.message }))) as Answer;
    setBusy(false);
    if (load && data.total != null) data.at = new Date().toLocaleTimeString(lang());
    if (asked !== era || current.current !== mine) return;
    // A failed read is asked again. A wrong condition stays wrong.
    if (!data.error) counts.set(mine, data);
    setAnswer({ signature: mine, data });
    // The panel which asked may be gone: the one drawn now reads the count kept here.
    redraw();
  };
  useEffect(() => {
    setBusy(false);
    if (!signature || counts.has(signature)) return;
    const timer = window.setTimeout(() => void ask(false), wait.current);
    wait.current = 0;
    return () => clearTimeout(timer);
  }, [signature, era]);
  const data = counts.get(signature) ?? (answer?.signature === signature ? answer.data : undefined);
  const done = !busy && !!data && !data.deferred && !data.error;
  let content: React.ReactNode;
  if (unfinished) content = t("condFinish");
  else if (busy || !data) content = t("condCounting");
  else if (data.deferred)
    content = (
      <button
        type="button"
        className="bt"
        data-f="count"
        onClick={() => {
          box.current!.focus();
          void ask(true);
        }}
      >
        {t("condCount")}
      </button>
    );
  else if (data.error) content = <StepFailure step={step} message={data.error} note={(text) => <span className="error">{text}</span>} />;
  else
    content = (
      <>
        <b>{t(data.kept === 1 ? "condStayOne" : "condStay", { kept: num(data.kept!) })}</b>
        <small>
          {t("condGone", { gone: num(data.total! - data.kept!), total: num(data.total!) })}
          {data.at ? " · " + t("condCountedAt", { time: data.at }) : ""}
        </small>
      </>
    );
  return (
    <div id="condCount" role="status" tabIndex={-1} ref={box} hidden={!connected} className={done ? "done" : undefined}>
      {content}
    </div>
  );
}
