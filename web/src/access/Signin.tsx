// The one card of signing in, in its states, and the page which says that a
// screen is not for this person (yet).
import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { permissionName } from "../core/can.ts";
import type { Me } from "../core/can.ts";
import { t } from "../core/i18n.ts";
import type { Key } from "../core/i18n.ts";
import { ask, Refusal, signOut, useAction, useLoad } from "./api.ts";
import { failure } from "./failure.ts";
import { Icon } from "./icons.tsx";
import { LanguageChoice } from "./Language.tsx";
import { CopyButton, Waiting } from "./parts.tsx";

const Card = ({ children, title, wide }: { children: ReactNode; title?: string; wide?: boolean }) => (
  <div className="acDoors">
    <div className={"card acDoor" + (wide ? " na" : "")}>
      {!wide && (
        <div className="acBrand">
          <img src="/icebrewer.svg" width="30" height="30" alt="" />
          <b>Icebrewer</b>
        </div>
      )}
      {title && <h1>{title}</h1>}
      {children}
      <LanguageChoice />
    </div>
  </div>
);

/** Only a path of this server is followed. */
export const localPath = (next: unknown) =>
  typeof next === "string" && /^\/(?![/\\])[^\s\\]*$/.test(next) ? next : "/jobs";

const go = (next: unknown) => location.assign(localPath(next));

interface Options {
  company: null | { provider: string; down: boolean };
  passwords: "all" | "emergency";
}

/** Why the way back from the company account ended here. */
function Failed({ reason }: { reason: string }) {
  const { what, next } = failure(reason);
  return (
    <div className="acNote" role="alert">
      <Icon name="warn" />
      <div>
        {t(what)}
        {next && <p>{t(next)}</p>}
      </div>
    </div>
  );
}

function Login({ back, change }: { back: boolean; change: (name: string, next: unknown) => void }) {
  const options = useLoad(() => ask<Options>("login_options"), []);
  const action = useAction();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [wait, setWait] = useState(0);
  useEffect(() => {
    if (!wait) return;
    const timer = setTimeout(() => setWait(wait - 1), 1000);
    return () => clearTimeout(timer);
  }, [wait]);
  const found = options.data;
  if (!found) return <Card><Waiting error={options.error} retry={options.reload} /></Card>;
  const company = found.company;
  const down = company?.down;
  const query = new URLSearchParams(location.search);
  const next = query.get("next");
  const failed = query.get("failed");
  const startCompany = () =>
    location.assign("/oidc/start?purpose=signin" + (next ? "&next=" + encodeURIComponent(localPath(next)) : ""));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    action.run(async () => {
      try {
        return await ask<{ mustChange: boolean; next?: string }>("login", { name, password });
      } catch (e) {
        if (e instanceof Refusal && e.status === 429) setWait(Number(e.data.wait) || 60);
        throw e;
      }
    }, (answer) => (answer.mustChange ? change(name, answer.next ?? next) : go(answer.next ?? next)));
  };
  return (
    <Card>
      <h1 className="sr">{t("acSignInTitle")}</h1>
      {failed !== null && <Failed reason={failed} />}
      {down && (
        <p className="acNote" role="alert"><Icon name="warn" />{t("acCompanyDown")}</p>
      )}
      {company && (
        <>
          <button type="button" className="bt wide" onClick={down ? options.reload : startCompany} disabled={options.loading}>
            <Icon name="building" />
            {down ? t("acRetry") : t("acContinueCompany")}
          </button>
          <div className="acOr">{found.passwords === "emergency" ? t("acEmergencyAdmin") : t("acOr")}</div>
        </>
      )}
      <form onSubmit={submit}>
        <label>
          {t("acId")}
          <input name="name" autoComplete="username" required value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          {t("acPassword")}
          <input type="password" name="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        <button className="bt p wide" disabled={action.busy || wait > 0}>{t("acSignIn")}</button>
        <p className="acError" role="alert">{wait > 0 ? t("acWait", { seconds: wait }) : action.error}</p>
      </form>
      <p className="acHelp acMu">{found.passwords === "emergency" ? t("acEmergencyOnly") : t("acForgot")}</p>
      {/* A failed link of a company account leaves somebody signed in here. */}
      {back && <p className="acHelp"><a href="/jobs">{t("acJobList")}</a></p>}
    </Card>
  );
}

/** A new password: at the first sign-in (the old one was just typed), or with a
 * link somebody was given. */
function Choose({ name, send }: { name: string; send: (password: string) => Promise<unknown> }) {
  const action = useAction();
  const [first, setFirst] = useState("");
  const [again, setAgain] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if ([...first].length < 12) return action.setError(t("acPasswordShort"));
    if (first !== again) return action.setError(t("acPasswordsDiffer"));
    action.run(() => send(first));
  };
  return (
    <Card title={t("acChoosePassword")}>
      <form onSubmit={submit}>
        <p>{t("acId")} <b>{name}</b></p>
        {/* So that a password manager saves the password under the name. */}
        <input type="text" name="name" autoComplete="username" value={name} readOnly hidden />
        <label>
          {t("acNewPassword")}
          <input type="password" autoComplete="new-password" required value={first} onChange={(e) => setFirst(e.target.value)} autoFocus />
        </label>
        <label>
          {t("acAgain")}
          <input type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} />
        </label>
        <button className="bt p wide" disabled={action.busy}>{t("acChooseAndEnter")}</button>
        <p className="acError" role="alert">{action.error}</p>
      </form>
      <p className="acHelp acMu">{t("acAtLeast12")}</p>
    </Card>
  );
}

function Join() {
  const token = location.hash.slice(1);
  const who = useLoad(() => ask<{ name: string }>("join_info", { token }), []);
  if (who.data)
    return <Choose name={who.data.name} send={async (password) => {
      const { next } = await ask<{ next?: string }>("join", { token, password });
      go(next ?? "/jobs");
    }} />;
  return (
    <Card>
      {who.error ? (
        <>
          <p role="alert">{who.error}</p>
          <p className="acMu">{t("acLinkGone")}</p>
          <a className="bt wide" href="/login">{t("acToSignIn")}</a>
        </>
      ) : (
        <Waiting retry={who.reload} />
      )}
    </Card>
  );
}

/** The screens by their address, under the names the rail and the pages give them. */
const SCREENS: Record<string, Key> = {
  editor: "acScreenEditor", jobs: "acScreenJobs", history: "acScreenHistory", care: "acScreenTables",
  connections: "connectionsTab", admin: "acAdminNav",
};

/** What opens a screen, as the server rules it: any one of these. */
function opens(me: Me, screen: string) {
  const rule = (me.rules.pages as Record<string, string[] | { any: string[] }>)[screen === "editor" ? "/" : "/" + screen];
  return rule ? (Array.isArray(rule) ? rule : rule.any) : [];
}

/** One page for "waiting for a role" and "not this screen": only the words differ. */
function NoAccess({ me }: { me: Me }) {
  const action = useAction();
  const [said, setSaid] = useState("");
  const waiting = me.waiting || me.view === "waiting";
  const screen = me.needs?.replace(/^\//, "") ?? "";
  const needed = screen ? opens(me, screen) : [];
  const words = needed.length
    ? { screen: t(SCREENS[screen] ?? "acScreenEditor"), permission: needed.map(permissionName).join(t("acOrPermission")) }
    : null;
  return (
    <Card wide>
      <Icon name="lock" className="big" />
      <h1>{waiting ? t("acWaitingTitle") : t("acDeniedTitle")}</h1>
      <p>
        {waiting ? t("acWaitingLine", { name: me.name }) : words ? t("acDeniedScreen", words) : t("acDeniedPlain")}
      </p>
      {me.admins.length > 0 && <p className="acMu">{t("acAdmins", { names: me.admins.join(", ") })}</p>}
      <div className="acRow">
        <CopyButton primary label={t("acCopyRequest")} done={setSaid}
          text={words && !waiting ? t("acRequestScreen", { name: me.name, ...words }) : t("acRequest", { name: me.name })} />
        {!waiting && me.home && <a className="bt" href={me.home}>{t("acToHome")}</a>}
        <button type="button" className="bt" disabled={action.busy} onClick={() => action.run(signOut, (a) => location.assign(a?.provider_url || "/login"))}>
          {t("acSignOut")}
        </button>
      </div>
      <p className="acMu" role="status">{said}</p>
      <p className="acError" role="alert">{action.error}</p>
    </Card>
  );
}

export function Signin({ me }: { me: Me | null }) {
  const [first, setFirst] = useState<{ name: string; next: unknown } | null>(null);
  const change = first ?? (me && (me.view === "password" || me.mustChange) ? { name: me.name, next: location.pathname + location.search } : null);
  if (change)
    return <Choose name={change.name} send={async (password) => {
      await ask("password", { new: password });
      go(location.pathname === "/login" ? change.next : location.pathname + location.search);
    }} />;
  if (location.pathname === "/join") return <Join />;
  if (me && (me.waiting || me.view === "waiting" || me.view === "denied")) return <NoAccess me={me} />;
  return <Login back={!!me} change={(name, next) => setFirst({ name, next })} />;
}
