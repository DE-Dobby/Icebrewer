// The one panel about one person: add, role, password link, sign out, disable.
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { fill, t } from "../core/i18n.ts";
import { ask, useAction, useLoad } from "./api.ts";
import { Icon } from "./icons.tsx";
import { overruled } from "./model.ts";
import type { Role, User } from "./model.ts";
import { Avatar, CopyField, JobName, Waiting } from "./parts.tsx";
import { mayDo, roleName } from "./words.ts";
import { timingWords } from "../schedule/timing.ts";

function Panel({ title, line, avatar, close, footer, children }: {
  title: string; line?: string; avatar?: boolean; close: () => void; footer?: ReactNode; children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  return (
    // The keyboard closes it with Escape, which fires "close" as the button does.
    <dialog ref={dialog} className="acPanel" aria-labelledby="personTitle" onCancel={(e) => { e.preventDefault(); close(); }}>
      <header>
        {avatar && <Avatar name={title} />}
        <div>
          <h2 id="personTitle">{title}</h2>
          {line && <p>{line}</p>}
        </div>
        <span className="acSpace" />
        <button type="button" aria-label={t("close")} onClick={close}>×</button>
      </header>
      <div className="body">{children}</div>
      {footer && <footer>{footer}</footer>}
    </dialog>
  );
}

const ORDER = ["viewer", "editor", "admin"];
export const inOrder = (roles: Role[]) =>
  [...roles].sort((a, b) => (a.builtin ? ORDER.indexOf(a.id) : ORDER.length) - (b.builtin ? ORDER.indexOf(b.id) : ORDER.length));

function RoleChoice({ roles, chosen, choose, disabled }: {
  roles: Role[]; chosen: string | null; choose: (id: string) => void; disabled?: boolean;
}) {
  return (
    <fieldset className="acRoles" disabled={disabled}>
      <legend>{t("acColRole")}</legend>
      {inOrder(roles).map((role) => (
        <label key={role.id}>
          <input type="radio" name="role" checked={chosen === role.id} onChange={() => choose(role.id)} />
          {roleName(role.id, roles)}
          {!role.builtin && <span>{t("acCustomRole")}</span>}
        </label>
      ))}
      <p className="acMay" role="status">{mayDo(roles.find((r) => r.id === chosen))}</p>
    </fieldset>
  );
}

export function AddPerson({ roles, close }: { roles: Role[]; close: () => void }) {
  const [name, setName] = useState("");
  const [role, setRole] = useState("viewer");
  const [link, setLink] = useState("");
  const action = useAction();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    action.run(() => ask<{ link: string }>("users_add", { name: name.trim(), role }), (answer) => setLink(answer.link));
  };
  return (
    <Panel
      title={t("acAddPerson")}
      close={close}
      footer={
        link ? (
          <button type="button" className="bt" onClick={close}>{t("close")}</button>
        ) : (
          <button className="bt p" form="addPerson" disabled={action.busy}>
            <Icon name="link" />{t("acAddAndLink")}
          </button>
        )
      }
    >
      <form id="addPerson" className="acForm" onSubmit={submit}>
        <section>
          <label className="f">
            {t("acId")}
            <input value={name} required autoFocus autoComplete="off" readOnly={!!link} onChange={(e) => setName(e.target.value)} />
          </label>
        </section>
        <section>
          <RoleChoice roles={roles} chosen={role} choose={setRole} disabled={!!link} />
        </section>
      </form>
      {link ? (
        <>
          <CopyField text={link} />
          <p className="acMu">{t("acLinkOnce")}</p>
        </>
      ) : (
        <p className="acMu">{t("acCompanyAppears")}</p>
      )}
      <p className="acError" role="alert">{action.error}</p>
    </Panel>
  );
}

interface Schedule {
  job: string;
  name: string;
  when: string;
}

function Disable({ user, close }: { user: User; close: () => void }) {
  const found = useLoad(() => ask<{ schedules: Schedule[] }>("users_schedules", { id: user.id }), [user.id]);
  const [pause, setPause] = useState<string[]>([]);
  const action = useAction();
  const schedules = found.data?.schedules;
  return (
    <section>
      <h3>{t("acDisable")}</h3>
      {!schedules ? (
        <Waiting error={found.error} retry={found.reload} />
      ) : (
        <>
          <p>{t(schedules.length ? "acSchedulesGoOn" : "acNoSchedules")}</p>
          {schedules.length > 0 && (
            <ul className="acList">
              {schedules.map((s) => (
                <li key={s.job}>
                  <label>
                    <input
                      type="checkbox"
                      checked={pause.includes(s.job)}
                      onChange={(e) => setPause(e.target.checked ? [...pause, s.job] : pause.filter((j) => j !== s.job))}
                    />
                    <bdi><JobName id={s.job} name={s.name} /></bdi>
                    <span>{timingWords(s.when)}</span>
                  </label>
                </li>
              ))}
            </ul>
          )}
          <button
            type="button"
            className="bt danger"
            disabled={action.busy}
            onClick={() => action.run(() => ask("users_disable", { id: user.id, disabled: true, pause }), close)}
          >
            {pause.length ? fill(t("acDisablePause"), { count: pause.length }) : t("acDisable")}
          </button>
        </>
      )}
      <p className="acError" role="alert">{action.error}</p>
    </section>
  );
}

export function OnePerson({ user, users, roles, close, reload }: {
  user: User; users: User[]; roles: Role[]; close: () => void; reload: () => Promise<void>;
}) {
  const [role, setRole] = useState(user.role);
  // The role given by hand as this panel shows it, which a save starts from.
  const hand = user.hand ? user.role : null;
  const [mine, setMine] = useState<string | null>(null);
  useEffect(() => setRole(user.role), [user.role, user.hand]);
  const [link, setLink] = useState("");
  const [into, setInto] = useState("");
  const [said, setSaid] = useState("");
  const action = useAction();
  const give = (next: string | null) =>
    action.run(async () => {
      try {
        await ask("users_role", { id: user.id, role: next, was: hand });
      } catch (e) {
        if ((e as { status?: number }).status === 409) {
          setMine(next);
          await reload();
        }
        throw e;
      }
    }, close);
  const byPassword = user.account !== "company";
  const others = users.filter((u) => u.id !== user.id && !u.emergency && !u.waiting && !u.disabled && u.account === "password");
  const groups = overruled(user);
  const line = user.account === "company" ? t("acAccountCompany") : user.account === "both" ? t("acAccountBoth") : t("acPasswordAccount");
  return (
    <Panel
      title={user.name}
      line={line}
      avatar
      close={close}
      footer={
        !user.emergency && !user.disabled && (
          <button
            type="button"
            className="bt p"
            disabled={action.busy || !role || (role === user.role && user.hand)}
            onClick={() => give(role)}
          >
            {t("save")}
          </button>
        )
      }
    >
      <section>
        {user.emergency ? (
          <p>{t("acEmergencyFixed")}</p>
        ) : (
          <RoleChoice roles={roles} chosen={role} choose={setRole} disabled={user.disabled} />
        )}
        {mine && mine !== role && <p className="acHint">{t("acYouHad", { what: roleName(mine, roles) })}</p>}
        {groups && (
          <p className="acRow">
            <span className="acMu">{t("acByHand", { role: groups.map((id) => roleName(id, roles)).join(", ") })}</span>
            <button type="button" className="bt s" disabled={action.busy} onClick={() => give(null)}>
              {t("acFollowGroups")}
            </button>
          </p>
        )}
      </section>
      {user.waiting && others.length > 0 && (
        <section>
          <h3>{t("acMerge")}</h3>
          <div className="acRow">
            <select aria-label={t("acMergeChoose")} value={into} onChange={(e) => setInto(e.target.value)}>
              <option value="">{t("acMergeChoose")}</option>
              {others.map((u) => <option key={u.id} value={String(u.id)}>{u.name}</option>)}
            </select>
            <button
              type="button"
              className="bt"
              disabled={!into || action.busy}
              onClick={() => action.run(() => ask("users_merge", { id: user.id, into: others.find((u) => String(u.id) === into)!.id }), close)}
            >
              {t("acMergeDo")}
            </button>
          </div>
        </section>
      )}
      {!user.disabled && (
        <section>
          <h3>{t("acSignInTitle")}</h3>
          <div className="acRow even">
            {byPassword && (
              <button
                type="button"
                className="bt"
                disabled={action.busy}
                onClick={() => action.run(() => ask<{ link: string }>("users_link", { id: user.id }), (a) => setLink(a.link))}
              >
                <Icon name="link" />{t("acNewLink")}
              </button>
            )}
            <button
              type="button"
              className="bt"
              disabled={action.busy}
              onClick={() => {
                setSaid("");
                action.run(() => ask("users_signout", { id: user.id }), () => setSaid(t("acSignedOutAll")));
              }}
            >
              <Icon name="devices" />{t("acSignOutAll")}
            </button>
          </div>
          {link && (
            <>
              <CopyField text={link} />
              <p className="acMu">{t("acLinkOnce")}</p>
            </>
          )}
          <p className="acMu" role="status">{said}</p>
        </section>
      )}
      <p className="acError" role="alert">{action.error}</p>
      {user.disabled ? (
        <section>
          <button type="button" className="bt" disabled={action.busy} onClick={() => action.run(() => ask("users_disable", { id: user.id, disabled: false, pause: [] }), close)}>
            {t("acEnable")}
          </button>
        </section>
      ) : (
        !user.emergency && <Disable user={user} close={close} />
      )}
    </Panel>
  );
}
