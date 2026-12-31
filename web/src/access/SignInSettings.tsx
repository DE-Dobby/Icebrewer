// The company account, its test, which group gets which role, and who may still
// use a password. Settings are saved as a draft and turned on after a test.
import { useEffect, useState } from "react";
import { t } from "../core/i18n.ts";
import { unsaved } from "../core/unsaved.ts";
import { ask, useAction, useLoad } from "./api.ts";
import { exactFailure, failure } from "./failure.ts";
import { Head } from "./Head.tsx";
import type { Tab } from "./Head.tsx";
import { Icon } from "./icons.tsx";
import type { Role } from "./model.ts";
import { CopyField, Waiting } from "./parts.tsx";
import { inOrder } from "./Person.tsx";
import { roleName } from "./words.ts";

type Values = Record<string, string | number | boolean | undefined>;

/** What a test sign-in says of its fault. */
function testSaid(reason: string) {
  const exact = exactFailure(reason);
  if (exact) return t(exact);
  const { what, next } = failure(reason);
  // The person who tries the settings is the administrator already.
  return next && next !== "acFailAskAdmin" ? t(what) + " " + t(next) : t(what);
}

interface Rule {
  value: string;
  role: string;
}
interface Read {
  active: Values | null;
  draft: Values | null;
  tested: null | { name?: string; groups?: string[] | null; roles?: string[]; error?: string };
  rules: Rule[];
  passwords: "all" | "emergency";
  changed?: boolean;
  version?: string;
  redirect_uri: string;
  readonly: boolean;
  has_secret: boolean;
}

/** What was typed and not saved, for as long as the page is open: a look at the
 * roles loses nothing. The secret is never kept here. */
const kept: {
  /** What the server holds, to tell a change from a value typed back. */
  server: Values;
  typed: Values;
  base?: string;
  rules: { base: Rule[]; rules: Rule[] } | null;
} = { server: {}, typed: {}, rules: null };
// Also while another tab of this page is shown.
unsaved(
  () =>
    Object.entries(kept.typed).some(([key, value]) => String(value || "") !== String(kept.server[key] || "")) ||
    (!!kept.rules && JSON.stringify(kept.rules.rules) !== JSON.stringify(kept.rules.base)),
);

const PROVIDERS = [["keycloak", "Keycloak"], ["google", "Google"], ["okta", "Okta"], ["entra", "Microsoft Entra ID"]] as const;

export function SignInSettings({ open }: { open: (tab: Tab) => void }) {
  const found = useLoad(
    () => Promise.all([ask<Read>("signin_get"), ask<{ roles: Role[] }>("roles_list")]),
    [],
  );
  if (!found.data)
    return (
      <>
        <Head tab="signin" open={open} />
        <Waiting error={found.error} retry={found.reload} />
      </>
    );
  return <Settings read={found.data[0]} roles={found.data[1].roles} reload={found.reload} open={open} />;
}

function Settings({ read, roles, reload, open }: { read: Read; roles: Role[]; reload: () => Promise<void>; open: (tab: Tab) => void }) {
  // What was typed; the server's values show through where nothing was.
  const [typed, setTyped] = useState<Values>(() => kept.typed);
  const [secret, setSecret] = useState("");
  useEffect(() => unsaved(() => !!secret), [secret]);
  // The draft as it was when typing began, which a save starts from.
  const [base, setBase] = useState<string | undefined>(() => kept.base);
  useEffect(() => void Object.assign(kept, { typed, base }), [typed, base]);
  // What was typed when a colleague saved first, to compare with theirs.
  const [mine, setMine] = useState<Values>({});
  const server: Values = { provider: "keycloak", ...(read.draft ?? read.active ?? {}) };
  useEffect(() => void (kept.server = server));
  const values: Values = { ...server, ...typed };
  const action = useAction();
  const dirty = Object.keys(typed).length > 0 || !!secret;
  const tested = !dirty ? read.tested : null;
  const passed = !!tested && !tested.error;
  // A passed test of what is on already leaves nothing to turn on.
  const toTurnOn = passed && read.changed !== false;
  const version = base ?? read.version;
  const set = (key: string, value: string | number | boolean) => {
    setBase(version);
    setTyped((v) => ({ ...v, [key]: value }));
  };
  /** A refusal because a colleague saved first shows theirs and keeps mine. */
  const overtaken = async (work: () => Promise<unknown>) => {
    try {
      await work();
    } catch (e) {
      if ((e as { status?: number }).status === 409) {
        await reload();
        setMine(typed);
        setTyped({});
        setSecret("");
        setBase(undefined);
      }
      throw e;
    }
  };
  const field = (key: string, label: string, props: { type?: string; placeholder?: string; required?: boolean } = {}) => (
    <label className="f">
      {label}
      <input
        {...props}
        value={String(values[key] ?? "")}
        onChange={(e) => set(key, props.type === "number" && e.target.value ? Number(e.target.value) : e.target.value)}
      />
    </label>
  );
  const test = () =>
    action.run(async () => {
      if (!read.readonly) {
        const filled = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "" && v !== undefined));
        await overtaken(async () => {
          await ask("signin_save", { values: filled, version, ...(secret ? { secret } : {}) });
          // Saved: from here on the server's values are shown.
          await reload();
          setTyped({});
          setBase(undefined);
          setMine({});
        });
      }
      return ask<{ url: string }>("signin_test");
    }, ({ url }) => location.assign(url));
  const change = (operation: "signin_enable" | "signin_off") =>
    action.run(() => overtaken(() => ask(operation, operation === "signin_enable" ? { version } : {})), () => void reload());
  const LABELS: Record<string, string> = {
    provider: t("acProvider"), client_id: t("acClientId"), issuer: t("acIssuer"), groups_claim: t("acGroupsClaim"),
    scopes: t("acScopes"), hosted_domain: t("acDomain"), ca_file: t("acCaFile"), session_hours: t("acSessionHours"),
    sign_out_at_provider: t("acProviderSignOut"),
  };
  return (
    <>
      <Head tab="signin" open={open}>
        {read.active && !toTurnOn && <span className="acMu">{t("acIsOn")}</span>}
        {read.active && !read.readonly && !toTurnOn && (
          <button type="button" className="bt" disabled={action.busy} onClick={() => change("signin_off")}>{t("acTurnOff")}</button>
        )}
        {!read.readonly && (toTurnOn || !read.active) && (
          <button type="button" className="bt p" disabled={!passed || action.busy} onClick={() => change("signin_enable")}>
            {t("acTurnOn")}
          </button>
        )}
      </Head>
      <div className="acSet">
        <form className="card acPad acForm" onSubmit={(e) => { e.preventDefault(); test(); }}>
          <h2>{t("acCompany")}</h2>
          {read.readonly && <p className="acMu">{t("acFromFile")}</p>}
          <fieldset disabled={read.readonly}>
            <div className="acCols">
              <label className="f">
                {t("acProvider")}
                <select value={String(values.provider)} onChange={(e) => set("provider", e.target.value)}>
                  {PROVIDERS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
                  <option value="generic">{t("acOtherProvider")}</option>
                </select>
              </label>
              {field("client_id", t("acClientId"), { required: true })}
            </div>
            {field("issuer", t("acIssuer"), { type: "url", required: true, placeholder: "https://" })}
            <label className="f">
              {t("acSecret")}
              <input type="password" autoComplete="off" value={secret} placeholder={read.has_secret ? t("acSecretKept") : ""} onChange={(e) => setSecret(e.target.value)} />
            </label>
          </fieldset>
          <b>{t("acRedirect")}</b>
          <CopyField text={read.redirect_uri} />
          <details>
            <summary><Icon name="chev" />{t("acMore")}</summary>
            <fieldset disabled={read.readonly}>
              {field("groups_claim", t("acGroupsClaim"), { placeholder: values.provider === "entra" ? "roles" : "groups" })}
              {field("scopes", t("acScopes"), { placeholder: "openid profile email" })}
              {values.provider === "google" && field("hosted_domain", t("acDomain"), { required: true })}
              {field("ca_file", t("acCaFile"))}
              {field("session_hours", t("acSessionHours"), { type: "number", placeholder: "12" })}
              <label className="acRow">
                <input type="checkbox" checked={!!values.sign_out_at_provider} onChange={(e) => set("sign_out_at_provider", e.target.checked)} />
                {t("acProviderSignOut")}
              </label>
            </fieldset>
          </details>
          <div className="acTest">
            {!read.readonly && <button className="bt" disabled={action.busy}>{t("acTest")}</button>}
            {tested &&
              (tested.error ? (
                <p className="acBad" role="alert">{testSaid(tested.error)}</p>
              ) : (
                <p role="status">
                  <Icon name="check" className="acOk" />{" "}
                  {/* Who came and what they may do stand out. */}
                  {t("acTestAs").split(/\{(\w+)\}/).map((part, i) =>
                    part === "name" ? (
                      <b key={i}>{tested.name}</b>
                    ) : part === "roles" ? (
                      <b key={i}>{(tested.roles ?? []).map((id) => roleName(id, roles)).join(", ") || t("acNone")}</b>
                    ) : part === "groups" ? (
                      tested.groups ? tested.groups.join(", ") || t("acNone") : t("acNoGroupsSent")
                    ) : (
                      part
                    ),
                  )}
                </p>
              ))}
          </div>
          <p className="acError" role="alert">{action.error}</p>
          {Object.entries(mine).filter(([key, value]) => String(value) !== String(values[key] ?? "")).map(([key, value]) => (
            <p key={key} className="acHint">
              {t("acYouHad", { what: `${LABELS[key]} = ${typeof value === "boolean" ? t(value ? "acTicked" : "acNotTicked") : value}` })}
            </p>
          ))}
        </form>
        <div>
          <Groups saved={read.rules} roles={roles} readonly={read.readonly} reload={reload} />
          <Passwords value={read.passwords} readonly={read.readonly} reload={reload} />
        </div>
      </div>
    </>
  );
}

function Groups({ saved, roles, readonly, reload }: { saved: Rule[]; roles: Role[]; readonly: boolean; reload: () => Promise<void> }) {
  // The rules as changed here, and as they were when the first change was made.
  const [edit, setEdit] = useState(() => kept.rules);
  useEffect(() => void (kept.rules = edit), [edit]);
  const [mine, setMine] = useState<Rule[] | null>(null);
  const rules = edit?.rules ?? saved;
  const setEdited = (next: Rule[]) => setEdit({ base: edit?.base ?? saved, rules: next });
  const has = (list: Rule[], r: Rule) => list.some((o) => o.value === r.value && o.role === r.role);
  const action = useAction();
  const save = () =>
    action.run(
      async () => {
        try {
          await ask("signin_rules", { rules, was: edit!.base });
        } catch (e) {
          if ((e as { status?: number }).status === 409) {
            await reload();
            setMine(rules);
            setEdit(null);
          }
          throw e;
        }
        await reload();
      },
      () => {
        setMine(null);
        setEdit(null);
      },
    );
  const set = (at: number, rule: Partial<Rule>) => setEdited(rules.map((r, i) => (i === at ? { ...r, ...rule } : r)));
  return (
    <div className="card acPad">
      <h2>{t("acGroupRules")}</h2>
      <table className="acGroups">
        <tbody>
          {rules.map((rule, i) => (
            <tr key={i}>
              <td><input aria-label={t("acGroup")} placeholder={t("acGroup")} disabled={readonly} value={rule.value} onChange={(e) => set(i, { value: e.target.value })} /></td>
              <td>
                <select aria-label={t("acColRole")} disabled={readonly} value={rule.role} onChange={(e) => set(i, { role: e.target.value })}>
                  {inOrder(roles).map((r) => <option key={r.id} value={r.id}>{roleName(r.id, roles)}</option>)}
                </select>
              </td>
              <td>
                {!readonly && <button type="button" className="x" aria-label={t("acRemoveRule") + " " + rule.value} onClick={() => setEdited(rules.filter((_, j) => j !== i))}>×</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="acRow">
        {!readonly && (
          <button type="button" className="bt s" onClick={() => setEdited([...rules, { value: "", role: "viewer" }])}>
            <Icon name="plus" />{t("acAddGroup")}
          </button>
        )}
        <span className="acSpace" />
        {edit && (
          <button type="button" className="bt s" disabled={action.busy || rules.some((r) => !r.value.trim())} onClick={save}>
            {t("acSaveRules")}
          </button>
        )}
      </div>
      <p className="acError" role="alert">{action.error}</p>
      {mine?.filter((r) => !has(rules, r)).map((r) => (
        <p key={r.value + r.role} className="acHint">{t("acYouHad", { what: `${r.value} → ${roleName(r.role, roles)}` })}</p>
      ))}
      <p className="acMu">{t("acRulesNote")}</p>
    </div>
  );
}

function Passwords({ value, readonly, reload }: { value: Read["passwords"]; readonly: boolean; reload: () => Promise<void> }) {
  const action = useAction();
  return (
    <div className="card acPad">
      <h2 id="passwordSignIn">{t("acPasswordSignIn")}</h2>
      <div className="acSeg" role="group" aria-labelledby="passwordSignIn">
        {(["all", "emergency"] as const).map((choice) => (
          <button
            key={choice}
            type="button"
            aria-pressed={value === choice}
            disabled={readonly || action.busy}
            onClick={() => value !== choice && action.run(async () => { await ask("signin_passwords", { value: choice }); await reload(); })}
          >
            {t(choice === "all" ? "acEveryone" : "acOnlyEmergency")}
          </button>
        ))}
      </div>
      <p className="acError" role="alert">{action.error}</p>
    </div>
  );
}
