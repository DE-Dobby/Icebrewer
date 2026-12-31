// The roles on the left, what each may do on the right, by screen. The built-in
// ones keep their names; what administrators may do is locked.
import { useEffect, useRef, useState } from "react";
import list from "../../../icebrewer/permissions.json" with { type: "json" };
import { jobAi } from "../core/can.ts";
import { fill, t } from "../core/i18n.ts";
import type { Key } from "../core/i18n.ts";
import { ask, useAction, useLoad } from "./api.ts";
import { Head } from "./Head.tsx";
import type { Tab } from "./Head.tsx";
import { Icon } from "./icons.tsx";
import { toggled } from "./model.ts";
import { unsaved as unsavedWhile } from "../core/unsaved.ts";
import type { Role } from "./model.ts";
import { Waiting } from "./parts.tsx";
import { inOrder } from "./Person.tsx";
import { roleName } from "./words.ts";

const GROUPS: Record<string, Key> = {
  jobs: "acGroupJobs", tables: "acGroupTables", connections: "acGroupConnections", record: "acGroupRecord",
};
const TICKS: Record<string, Key> = {
  "jobs.view": "acTickJobsView", "jobs.run": "acTickJobsRun", "jobs.edit": "acTickJobsEdit",
  "python.write": "acTickPython", "ai.use": "acTickAi", "tables.view": "acTickTablesView",
  "tables.download": "acTickDownload", "tables.maintain": "acTickMaintain",
  "connections.manage": "acTickConnections", "audit.view": "acTickAudit",
};
const NOTES: Record<string, Key> = {
  "jobs.view": "acRiskView", "jobs.edit": "acRiskEdit", "python.write": "acRiskPython", "ai.use": "acRiskAi",
  "tables.maintain": "acRiskMaintain", "connections.manage": "acRiskConnections",
};

interface Draft {
  name: string;
  permissions: string[];
  /** Of the role as it was when the first change was made. */
  version?: number;
}
/** The key of a role which is not saved yet. */
const NEW = "";

export function Roles({ open }: { open: (tab: Tab) => void }) {
  const found = useLoad(() => ask<{ roles: Role[] }>("roles_list"), []);
  const [chosen, setChosen] = useState<string | null>(null);
  // Kept per role, so that looking at another loses nothing which was ticked.
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  // What was ticked when a colleague saved first, to compare with theirs.
  const [mine, setMine] = useState<Record<string, Draft>>({});
  const [deleting, setDeleting] = useState(false);
  const [said, setSaid] = useState("");
  // A tick which was set and taken back is no change.
  useEffect(
    () =>
      unsavedWhile(() =>
        Object.entries(drafts).some(([which, d]) => {
          if (which === NEW) return !!d.name || d.permissions.length > 0;
          const saved = found.data?.roles.find((r) => r.id === which);
          return !saved || d.name !== saved.name || [...d.permissions].sort().join() !== [...saved.permissions].sort().join();
        }),
      ),
    [drafts, found.data],
  );
  const action = useAction();
  const roles = found.data ? inOrder(found.data.roles) : [];
  const creating = chosen === NEW;
  const role = creating ? undefined : (roles.find((r) => r.id === chosen) ?? roles.find((r) => !r.builtin) ?? roles[0]);
  const key = creating ? NEW : (role?.id ?? NEW);
  const builtin = !!role?.builtin;
  const locked = role?.id === "admin";
  const draft: Draft = drafts[key] || {
    name: role?.name ?? "", permissions: role?.permissions ?? [], version: role?.version,
  };
  const had = mine[key];
  const unsaved = creating || (!!role && !!drafts[key]);
  const change = (next: Partial<Draft>) => {
    setSaid("");
    setDrafts((d) => ({ ...d, [key]: { ...draft, ...next } }));
  };
  const forget = (which: string) => setDrafts(({ [which]: _, ...rest }) => rest);
  const choose = (id: string) => {
    setSaid("");
    action.setError("");
    setDeleting(false);
    setChosen(id);
  };
  const create = (start: Draft) => {
    setDrafts((d) => ({ ...d, [NEW]: d[NEW] ?? start }));
    choose(NEW);
  };
  const save = () =>
    action.run(
      async () => {
        try {
          return await ask<{ id: string }>("roles_save", {
            ...(role ? { id: role.id, version: draft.version } : {}),
            ...(builtin ? {} : { name: draft.name.trim() }),
            permissions: draft.permissions,
          });
        } catch (e) {
          // Somebody else saved meanwhile: show theirs under the sentence.
          if ((e as { status?: number }).status === 409) {
            await found.reload();
            // A name which is taken stays as typed; a role saved meanwhile
            // starts again from theirs, so that nothing of it is lost.
            if (role) {
              const fresh = (await ask<{ roles: Role[] }>("roles_list")).roles.find((r) => r.id === role.id);
              if (fresh && fresh.version !== draft.version) {
                setMine((m) => ({ ...m, [key]: draft }));
                forget(key);
              }
            }
          }
          throw e;
        }
      },
      async ({ id }) => {
        await found.reload();
        forget(key);
        setMine(({ [key]: _, ...rest }) => rest);
        setChosen(id);
        setSaid(t("acSaveDone"));
      },
    );
  const reset = () =>
    action.run(
      async () => {
        try {
          await ask("roles_reset", { id: key, version: role!.version });
        } catch (e) {
          if ((e as { status?: number }).status === 409) await found.reload();
          throw e;
        }
      },
      async () => {
        await found.reload();
        forget(key);
        setMine(({ [key]: _, ...rest }) => rest);
        setSaid(t("acSaveDone"));
      },
    );
  return (
    <>
      <Head tab="roles" open={open} />
      {!found.data ? (
        <Waiting error={found.error} retry={found.reload} />
      ) : (
        <div className="acTwo">
          <div className="card acRoleList">
            {roles.map((r, i) => (
              <div key={r.id}>
                {!r.builtin && i > 0 && roles[i - 1]!.builtin && <hr />}
                <button type="button" className="item" aria-current={!creating && r.id === role?.id} onClick={() => choose(r.id)}>
                  {roleName(r.id, roles)}
                  <span>
                    {t(r.builtin ? "acBaseRole" : "acCustomRole")}
                    {" · "}
                    {t(r.people === 1 ? "acPeopleOne" : "acPeopleMany", { n: r.people })}
                  </span>
                </button>
              </div>
            ))}
            {creating && (
              <button type="button" className="item" aria-current="true">{draft.name || t("acNewRole")}</button>
            )}
            <button type="button" className="bt wide" onClick={() => create({ name: "", permissions: [] })}>
              <Icon name="plus" />{t("acNewRole")}
            </button>
          </div>
          <div className="card">
            <div className="acRoleHead">
              {builtin ? (
                <h2>{roleName(role!.id, roles)}</h2>
              ) : (
                <input aria-label={t("acRoleName")} placeholder={t("acRoleName")} value={draft.name} onChange={(e) => change({ name: e.target.value })} />
              )}
              <span className="acSpace" />
              {role?.changed && (
                <button type="button" className="bt" disabled={action.busy} onClick={reset}>{t("acBackToDefault")}</button>
              )}
              {builtin && !locked && (
                <button
                  type="button"
                  className="bt"
                  onClick={() => create({ name: fill(t("acCopyOf"), { name: roleName(role!.id, roles) }), permissions: role!.permissions })}
                >
                  {t("acCopyRole")}
                </button>
              )}
              {!builtin && role && (
                <button type="button" className="bt" disabled={action.busy} onClick={() => setDeleting(true)}>{t("acDeleteRole")}</button>
              )}
              {creating && (
                <button type="button" className="bt" onClick={() => { forget(NEW); setChosen(null); }}>{t("acCancel")}</button>
              )}
              {!locked && (
                <button type="button" className="bt p" disabled={!unsaved || (!builtin && !draft.name.trim()) || action.busy} onClick={save}>
                  {t("save")}
                </button>
              )}
            </div>
            {locked && <p className="acRoleSays">{t("acAdminAll")}</p>}
            {unsaved && !!role?.people && (
              <p className="acRoleSays">{t(role.people === 1 ? "acReachOne" : "acReachMany", { n: role.people })}</p>
            )}
            <p className="acError" role="alert">{action.error}</p>
            {had && role && had.name !== role.name && <p className="acHint">{t("acYouHad", { what: had.name })}</p>}
            <p className="acMu sr" role="status">{said}</p>
            <table className="acTicks">
              <tbody>
                {Object.entries(GROUPS).map(([group, title]) => {
                  const inGroup = list.permissions.filter((p) => p.group === group && (p.name !== "ai.use" || jobAi()));
                  return inGroup.map((p, i) => (
                    <tr key={p.name}>
                      {i === 0 && <th scope="rowgroup" rowSpan={inGroup.length}>{t(title)}</th>}
                      <td>
                        <label>
                          <input
                            type="checkbox"
                            disabled={locked}
                            checked={locked || draft.permissions.includes(p.name)}
                            onChange={(e) => change({ permissions: toggled(draft.permissions, p.name, e.target.checked) })}
                          />
                          {t(TICKS[p.name]!)}
                        </label>
                      </td>
                      <td className={"risk" + (p.name === "jobs.view" ? " calm" : "")}>
                        {NOTES[p.name] && t(NOTES[p.name]!)}
                        {had && had.permissions.includes(p.name) !== draft.permissions.includes(p.name) && (
                          <span className="acHint">{t("acYouHad", { what: t(had.permissions.includes(p.name) ? "acTicked" : "acNotTicked") })}</span>
                        )}
                      </td>
                    </tr>
                  ));
                })}
              </tbody>
            </table>
            <p className="acFoot"><Icon name="lock" />{t("acAdminOnly")}</p>
          </div>
        </div>
      )}
      {deleting && role && !role.builtin && (
        <Delete
          role={role}
          roles={roles}
          close={() => setDeleting(false)}
          done={() => {
            setDeleting(false);
            forget(role.id);
            setChosen(null);
            found.reload();
          }}
        />
      )}
    </>
  );
}

function Delete({ role, roles, close, done }: { role: Role; roles: Role[]; close: () => void; done: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [to, setTo] = useState("");
  const action = useAction();
  const used = role.people + role.groups > 0;
  useEffect(() => {
    dialog.current!.showModal();
  }, []);
  return (
    <dialog ref={dialog} aria-labelledby="deleteRole" onCancel={(e) => { e.preventDefault(); close(); }}>
      <h3 id="deleteRole">{t("acDeleteAsk", { name: role.name })}</h3>
      {used && (
        <p>
          <label>
            {t("acMoveTo", { people: role.people, groups: role.groups })}{" "}
            <select value={to} onChange={(e) => setTo(e.target.value)}>
              <option value="" />
              {roles.filter((r) => r.id !== role.id).map((r) => <option key={r.id} value={r.id}>{roleName(r.id, roles)}</option>)}
            </select>
          </label>
        </p>
      )}
      <p className="acError" role="alert">{action.error}</p>
      <div className="acRow">
        <span className="acSpace" />
        <button type="button" className="bt" onClick={close}>{t("acCancel")}</button>
        <button
          type="button"
          className="bt p"
          disabled={action.busy || (used && !to)}
          onClick={() => action.run(() => ask("roles_delete", { id: role.id, ...(to ? { move_to: to } : {}) }), done)}
        >
          {t("acDeleteRole")}
        </button>
      </div>
    </dialog>
  );
}
