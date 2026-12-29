// Each changed setting before and after, and the lines of code.
import { fill, t } from "../core/i18n.ts";
import { settingLabel, settingWords, stepLabel } from "./model.ts";
import type { Difference, FileChange, Line, Setting } from "./types.ts";

/** A change of a long file is shown with a few lines around it. */
export function near(lines: Line[], around = 3) {
  const keep = lines.map(() => false);
  lines.forEach((line, i) => {
    if (line.op !== "same") for (let j = i - around; j <= i + around; j++) if (j >= 0 && j < lines.length) keep[j] = true;
  });
  const out: (Line | null)[] = [];
  lines.forEach((line, i) => (keep[i] ? out.push(line) : out.at(-1) !== null && out.push(null)));
  return out;
}

const MOST_LINES = 400;

export function Lines({ lines }: { lines: Line[] }) {
  const shown = near(lines);
  return (
    <pre className="hsLines">
      {shown.slice(0, MOST_LINES).map((line, i) =>
        line ? (
          <span key={i} className={line.op}>
            <i aria-hidden="true">{line.op === "added" ? "+" : line.op === "removed" ? "−" : " "}</i>
            {line.op !== "same" && <em className="hsOnly">{line.op === "added" ? t("histAddedLine") : t("histRemovedLine")}</em>}
            {line.text + "\n"}
          </span>
        ) : <span key={i} className="skip">{"⋯\n"}</span>,
      )}
      {shown.length > MOST_LINES && <span className="skip">{fill(t("histMoreLines"), { count: shown.length - MOST_LINES })}</span>}
    </pre>
  );
}

export function File({ file, title }: { file: FileChange; title?: string }) {
  return (
    <details className="hsFile" open={file.lines.length <= 60}>
      <summary>
        <code>{title ?? file.path}</code>
        <span className="added">+{file.added}</span>
        <span className="removed">−{file.removed}</span>
      </summary>
      <Lines lines={file.lines} />
    </details>
  );
}

type Names = Record<string, string>;

function Values({ type, setting, names = {} }: { type: string; setting: Setting; names?: Names }) {
  const said = (value: unknown) => settingWords(type, setting.setting, value, names);
  return (
    <div className="hsSetting">
      <h5>{settingLabel(type, setting.setting)}</h5>
      {setting.lines ? <Lines lines={setting.lines} /> : (
        <dl>
          <dt>{t("histBefore")}</dt>
          <dd>{said(setting.before)}</dd>
          <dt>{t("histAfter")}</dt>
          <dd>{said(setting.after)}</dd>
        </dl>
      )}
    </div>
  );
}

export function Details({ difference, path, names }: { difference: Difference; path: string; names: Names }) {
  const code = difference.files.filter((file) => file.path !== path);
  const own = difference.files.filter((file) => file.path === path);
  return (
    <div className="hsDetails">
      {difference.changed.map((step) => (
        <article key={step.id} id={"hs-" + step.id} tabIndex={-1} className="changed">
          <h4>{stepLabel(step)}<small>{t("histChanged")}</small></h4>
          {step.settings.map((setting) => <Values key={setting.setting} type={step.type} setting={setting} names={names} />)}
          {!step.settings.length && !step.code.length && <p>{fill(t("histWasNamed"), { name: step.before_name ?? step.before_id })}</p>}
          {!!step.code.length && <p>{fill(t("histSeeCode"), { files: step.code.join(", ") })}</p>}
        </article>
      ))}
      {([["added", difference.added, t("histNewStep")], ["removed", difference.removed, t("histGone")]] as const).map(([kind, steps, words]) =>
        steps.map((step) => (
          <article key={kind + step.id} id={"hs-" + step.id + (kind === "removed" ? "\u0000" : "")} tabIndex={-1} className={kind}>
            <h4>{stepLabel(step)}<small>{words}</small></h4>
          </article>
        )),
      )}
      {!!difference.job.length && (
        <article className="changed">
          <h4>{t("histJobSettings")}</h4>
          {difference.job.map((setting) => <Values key={setting.setting} type="" setting={setting} />)}
        </article>
      )}
      {!!code.length && (
        <article>
          <h4>{t("histCode")}</h4>
          {code.map((file) => <File key={file.path} file={file} />)}
        </article>
      )}
      {own.map((file) => (
        <details key={file.path} className="hsJobFile" open={difference.unreadable}>
          <summary>{t("histJobFile")}</summary>
          <Lines lines={file.lines} />
        </details>
      ))}
    </div>
  );
}
