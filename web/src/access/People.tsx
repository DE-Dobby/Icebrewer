// Everybody in one table; who waits for a role stands first.
import { useState } from "react";
import { t } from "../core/i18n.ts";
import { ask, useLoad } from "./api.ts";
import { Head } from "./Head.tsx";
import type { Tab } from "./Head.tsx";
import { Icon } from "./icons.tsx";
import { ordered, overruled } from "./model.ts";
import type { Role, User } from "./model.ts";
import { Avatar, Name, Waiting } from "./parts.tsx";
import { AddPerson, OnePerson } from "./Person.tsx";
import { lastSeen, roleName } from "./words.ts";

export function People({ open }: { open: (tab: Tab) => void }) {
  const found = useLoad(() => ask<{ users: User[]; roles: Role[] }>("users_list"), []);
  const [chosen, setChosen] = useState<User["id"] | "add" | null>(null);
  const data = found.data;
  const user = data?.users.find((u) => u.id === chosen);
  // The list is read again however the panel was left: a change may have been made.
  const close = () => {
    setChosen(null);
    found.reload();
  };
  const account = (u: User) =>
    u.account === "company" ? t("acAccountCompany") : u.account === "both" ? t("acAccountBoth") : t("acAccountPassword");
  return (
    <>
      <Head tab="people" open={open}>
        <button type="button" className="bt p" disabled={!data} onClick={() => setChosen("add")}>
          <Icon name="plus" />{t("acAddPerson")}
        </button>
      </Head>
      {!data ? (
        <Waiting error={found.error} retry={found.reload} />
      ) : (
        <div className="card acTable acPeople" aria-busy={found.loading}>
          {found.error && <p className="acError" role="alert">{found.error}</p>}
          <table>
            <thead>
              <tr>
                <th scope="col">{t("acId")}</th>
                <th scope="col">{t("acColAccount")}</th>
                <th scope="col">{t("acColRole")}</th>
                <th scope="col">{t("acColSeen")}</th>
                <td />
              </tr>
            </thead>
            <tbody>
              {ordered(data.users).map((u) => {
                const groups = overruled(u);
                return (
                  <tr
                    key={u.id}
                    className={"open-row" + (u.disabled ? " gone" : u.waiting ? " wait" : "")}
                    onClick={() => setChosen(u.id)}
                  >
                    <th scope="row">
                      <span className="acName"><Avatar name={u.name} /><Name name={u.name} /></span>
                      {u.emergency && <span className="chip">{t("acEmergencyChip")}</span>}
                      {u.link_pending && <span className="chip o">{t("acLinkSent")}</span>}
                      {u.disabled && <span className="chip">{t("acDisabled")}</span>}
                    </th>
                    <td>{account(u)}</td>
                    <td>
                      {u.waiting && !u.disabled ? (
                        <button type="button" className="bt s" onClick={(e) => { e.stopPropagation(); setChosen(u.id); }}>
                          {t("acGiveRole")}
                        </button>
                      ) : (
                        <>
                          {roleName(u.role ?? u.group_roles[0] ?? null, data.roles)}
                          {groups && <span className="acHint">{t("acByHand", { role: groups.map((id) => roleName(id, data.roles)).join(", ") })}</span>}
                        </>
                      )}
                    </td>
                    <td className="acMu">{lastSeen(u.seen)}</td>
                    <td className="go">
                      <button type="button" aria-label={u.name} onClick={(e) => { e.stopPropagation(); setChosen(u.id); }}>
                        <Icon name="chev" />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!data.users.length && <p className="acState">{t("acNoPeople")}</p>}
        </div>
      )}
      {data && chosen === "add" && <AddPerson roles={data.roles} close={close} />}
      {data && user && <OnePerson key={user.id} user={user} users={data.users} roles={data.roles} close={close} reload={found.reload} />}
    </>
  );
}
