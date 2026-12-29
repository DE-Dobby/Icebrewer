import { t } from "../core/i18n";
import { selectStep, use, state } from "../core/store";
import { unfinishedBefore } from "../core/steps";

export function StepButton(props: { className: string; id: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" className={props.className} data-f={props.id} onClick={props.onClick}>
      {props.children}
    </button>
  );
}

export const StepNote = ({ children }: { children: React.ReactNode }) => <p className="sfNote">{children}</p>;

// A failed read of the input. While an earlier step is unfinished, that is why.
export function StepFailure(props: { step: string; message: string; note?: (text: string) => React.ReactNode }) {
  const blocker = unfinishedBefore(props.step);
  if (!blocker) return props.note ? props.note(props.message) : <StepNote>{props.message}</StepNote>;
  const name = state.N[blocker].n, last = name.charCodeAt(name.length - 1) - 0xac00;
  // Korean writes "to" differently after most final consonants.
  const go = last >= 0 && last < 11172 && last % 28 && last % 28 !== 8 ? "stepGoClosed" : "stepGo";
  return (
    <div className="sfWait">
      <b>{t("stepFinishFirst", { name })}</b>
      <button
        type="button"
        className="sfLink"
        data-f="unfinished"
        // A field losing focus shows its message, which would move the link mid-click.
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => { selectStep(blocker); use(); }}
      >
        {t(go, { name })}
      </button>
    </div>
  );
}
