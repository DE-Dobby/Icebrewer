// What the step does to the rows. Never a number for anything but the current
// input and settings.
import { useEffect, useRef, useState } from "react";
import { t } from "../../core/i18n";
import { serialize, redraw } from "../../core/store";
import { stepParent } from "../../core/steps";
import type { Step } from "../../core/types";
import { num } from "../../core/values";
import { StepFailure } from "../../ui/StepParts";
import { ask, effectKey, effects, era, problem, summary, type Data } from "./state";
import { failureText } from "./Table";

/** `wait` is how long typing has to rest before the engine is asked. */
export function Effect({ step, n, wait }: { step: string; n: Step; wait: React.RefObject<number> }) {
  const connected = !!stepParent(step);
  const unfinished = connected && !!problem(step, n);
  const signature = connected && !unfinished ? effectKey(step) : "";
  const current = useRef(signature);
  current.current = signature;
  const [asking, setAsking] = useState(false);
  const run = async (load: boolean) => {
    const mine = signature, asked = era;
    setAsking(true);
    const data = await ask(step, serialize(), load);
    if (asked !== era) return;
    // A failed read is asked again. A wrong setting stays wrong.
    if (!data.error || data.column) effects.set(mine, data);
    if (current.current !== mine) return;
    setAsking(false);
    setLast({ signature: mine, data });
    // The rows carry the strict conversion's complaint.
    redraw();
  };
  const [last, setLast] = useState<{ signature: string; data: Data }>();
  useEffect(() => {
    setAsking(false);
    if (!signature || effects.has(signature)) return;
    const timer = window.setTimeout(() => void run(false), wait.current);
    wait.current = 300;
    return () => clearTimeout(timer);
  }, [signature, era, effects.size === 0]);
  const data = effects.get(signature) ?? (last?.signature === signature ? last.data : undefined);
  let content: React.ReactNode, done = false;
  if (unfinished) content = t("tidyFinish");
  else if (asking || !data) content = t("tidyCalculating");
  else if (data.deferred)
    content = (
      <button type="button" className="bt" data-f="count" onClick={() => void run(true)}>
        {t("tidyCount")}
      </button>
    );
  else if (data.error) content = <StepFailure step={step} message={failureText(data)} note={(text) => <span className="error">{text}</span>} />;
  else {
    done = true;
    content = (
      <>
        <b>{t("tidyOut", { rows: num(data.rows_out!), columns: num(data.columns!.length) })}</b>
        {data.partial && <small>{t("tidyPartial")}</small>}
      </>
    );
  }
  return (
    <div id="tidyEffect" role="status" hidden={!connected} className={done ? "done" : undefined}>
      <small>{summary(n)}</small>
      {content}
    </div>
  );
}
