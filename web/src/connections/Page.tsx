import { useEffect, useRef } from "react";
import type { Connection } from "../api/types.ts";
import { can, permissionName, useMe } from "../core/can.ts";
import { fill, t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { openMemory } from "../dialogs/memory/Memory.tsx";
import { LanguageChoice } from "../access/Language.tsx";
import { Part } from "../ui/Part.tsx";
import { database, masked } from "./model.ts";
import type { FieldKey } from "./model.ts";
import * as page from "./state.ts";

/** The jobs which read through a connection: registered ones apart from files. */
function Uses({ uses }: { uses: NonNullable<Connection["uses"]> }) {
  const parts = [
    { names: uses.jobs ?? [], n: uses.jobCount ?? uses.jobs?.length ?? 0, text: "connUsedJobs" as const },
    { names: uses.files ?? [], n: uses.fileCount ?? uses.files?.length ?? 0, text: "connUsedFiles" as const },
  ].filter((part) => part.n);
  const said = parts.map((part) => fill(t(part.text), { n: num(part.n) })).join(" · ");
  // Who may not see the jobs has the numbers alone.
  if (!uses.jobs) return <p className="connUses">{said}</p>;
  return (
    <details className="connUses">
      <summary>{said}</summary>
      {parts.map((part) => <p key={part.text}>{parts.length > 1 && <b>{fill(t(part.text), { n: num(part.n) })}: </b>}{part.names.join(", ")}</p>)}
    </details>
  );
}

function Row({ item, catalog }: { item: Connection; catalog: string }) {
  const state = page.store.use();
  const { kind, name, origin } = item;
  const origins: Record<string, string> = { env: t("originenv"), aws: t("originaws"), profile: t("originprofile") };
  const kinds: Record<string, string> = {
    postgres: t("kindPostgreSQL"),
    mysql: t("kindMySQL"),
    s3: t("kindS3"),
    catalog: t("connCatalog"),
    ai: "AI",
    api: t("kindApi"),
  };
  const address = database(kind)
    ? item.host + ":" + item.port + "/" + item.database
    : kind === "s3"
      ? "s3://" + item.bucket
      : masked(item.endpoint ?? "");
  const info = origin === "local" ? t("localLocation") : [kinds[kind], origins[origin] || (kind === "api" ? "" : address)].filter(Boolean).join(" · ");
  const label = origin === "local" ? t("connLocal") : name;
  const key = page.connectionId(item);
  const said = state.said[key];
  const button = (action: string, text: string, act: (item: Connection) => void) => (
    <button
      aria-label={text + " · " + label}
      disabled={state.pressed === state.listing + ":" + key + ":" + action}
      onClick={() => act(item)}
    >
      {text}
    </button>
  );
  return (
    <section>
      <b>{label}</b>
      <span className="detail">{info}</span>
      <span className={said.cls}>{said.text}</span>
      <div className="actions">
        {kind === "catalog" &&
          (name === catalog ? <strong>{t("connCurrent")}</strong> : page.manages() && button("use", t("connUse"), page.use))}
        {/* An AI is changed where its answers are asked for. */}
        {origin === "saved" && kind !== "ai" && page.manages() && button("edit", t("connEdit"), page.edit)}
        {origin !== "local" && kind !== "api" && can("connections", { action: "test" }) && button("try", t("connTry"), page.tryIt)}
        {origin === "saved" && page.manages() && button("remove", t("connRemove"), page.remove)}
      </div>
      {item.uses && <Uses uses={item.uses} />}
    </section>
  );
}

const local: Connection = { name: "local", kind: "catalog", origin: "local" };

type Group = "data" | "catalog" | "api" | "ai";
const groupOf = (kind: string): Group => (kind === "catalog" || kind === "api" || kind === "ai" ? kind : "data");

function Rows({ group }: { group: Group }) {
  const { data, listing } = page.store.use();
  const items = data ? [local, ...data.items] : [];
  return items
    .filter(item => groupOf(item.kind) === group)
    // A new list is drawn anew, as the page in HTML does it.
    .map(item => (
      <Part key={listing + page.connectionId(item)} resetKey={item}>
        <Row item={item} catalog={data!.catalog} />
      </Part>
    ));
}

function Field({ name, label, type }: { name: FieldKey; label: string; type?: string }) {
  const { layout } = page.store.use();
  const field = layout?.fields[name];
  const s3 = layout?.kind === "s3";
  return (
    <label hidden={field?.hidden}>
      {name === "user" ? <span id="userLabel">{s3 ? t("connAccess") : label}</span> : label}
      <input
        id={name}
        type={type}
        min={type ? 1 : undefined}
        max={type ? 65535 : undefined}
        autoComplete={name === "user" || name === "endpoint" ? "off" : undefined}
        required={field?.required && !field.hidden}
      />
    </label>
  );
}

function Form() {
  const state = page.store.use();
  const { layout, editing } = state;
  const address = useRef<HTMLInputElement>(null);
  // "change" and not the typing: React's onChange is the input event.
  useEffect(() => {
    const input = address.current!;
    input.addEventListener("change", page.addressChanged);
    return () => input.removeEventListener("change", page.addressChanged);
  }, []);
  const kind = layout?.kind;
  const secretLabel =
    kind === "s3" ? t("connKey") : kind === "api" ? t("connApiSecret") : kind && !database(kind) ? t("connToken") : t("connPassword");
  return (
    <form
      id="form"
      autoComplete="off"
      hidden={!state.open || !page.manages()}
      onInputCapture={page.resetError}
      onSubmit={e => {
        e.preventDefault();
        page.save(false);
      }}
    >
      <h1 id="heading">{editing ? t("connEdit") : t("connAdd")}</h1>
      <label id="paste" hidden={layout?.manual}>
        {t("connPaste")}
        <input
          id="address"
          ref={address}
          autoComplete="off"
          spellCheck={false}
          placeholder="postgresql://reader@localhost/shop · mysql:// · s3:// · https://"
          required={layout ? !layout.manual : undefined}
          onPaste={e => {
            e.preventDefault();
            page.paste(e.clipboardData.getData("text"));
          }}
          onInput={e => {
            const event = e.nativeEvent as InputEvent;
            if (event.inputType === "insertReplacementText" || !event.inputType || (event.data?.length ?? 0) > 1)
              page.paste(e.currentTarget.value);
          }}
        />
      </label>
      <div id="choices" role="group" aria-label={t("connWhatIs")} hidden={!state.choosing}>
        <b>{t("connWhatIs")}</b>
        <button type="button" data-choice="api" onClick={() => page.choose("api")}>{t("kindApi")}</button>
        <button type="button" data-choice="catalog" onClick={() => page.choose("catalog")}>{t("connCatalog")}</button>
        <button type="button" data-choice="ai" onClick={() => page.choose("ai")}>AI</button>
      </div>
      <div className="grid" id="fields">
        <label hidden={layout ? !layout.manual : undefined}>
          {t("connKind")}
          <select id="kind" onChange={page.kindChanged}>
            <option value="postgres">{t("kindPostgreSQL")}</option>
            <option value="mysql">{t("kindMySQL")}</option>
            <option value="s3">{t("kindS3")}</option>
            <option value="catalog">{t("connCatalog")}</option>
            <option value="api">{t("kindApi")}</option>
            <option value="ai">AI</option>
          </select>
        </label>
        <Field name="host" label={t("fieldhost")} />
        <Field name="port" label={t("fieldport")} type="number" />
        <Field name="user" label={t("fielduser")} />
        <Field name="database" label={t("fielddatabase")} />
        <Field name="bucket" label={t("fieldbucket")} />
        <Field name="region" label={t("fieldregion")} />
        <Field name="endpoint" label={t("fieldendpoint")} />
        <Field name="warehouse" label={t("fieldwarehouse")} />
        <Field name="model" label={t("fieldmodel")} />
      </div>
      <div className="submit">
        <label>
          {t("connNameLabel")}
          <input id="name" required pattern="[a-z_][a-z0-9_]*" autoComplete="off" readOnly={!!editing} />
        </label>
        <label>
          <span id="secretLabel">{secretLabel}</span>
          <input
            id="secret"
            type="password"
            autoComplete="new-password"
            placeholder={editing?.protected ? t("connKeep") : ""}
          />
        </label>
        <button className="primary" id="save" disabled={state.saving}>{t(kind === "api" ? "save" : "connTest")}</button>
      </div>
      <small id="detected">{layout?.detected}</small>{" "}
      <button type="button" className="link" id="manual" hidden={layout?.manual} onClick={page.enterFields}>
        {t("connFields")}
      </button>{" "}
      <label id="secure" hidden={layout?.secureHidden}>
        {/* Not onChange: React does not see that reset() ticked the box again. */}
        <input type="checkbox" id="tls" defaultChecked onInput={page.tlsChanged} />
        {" " + t("connTLSOn")}
      </label>{" "}
      <small id="warning" className="error" hidden={!state.warning}>{t("connTLSOff")}</small>
      <p id="feedback" className="error" role="alert">{state.feedback}</p>
      {state.moved && (
        <div id="moved" role="alert">
          <p className="error">{t("connMoved")}</p>
          <p>{t("connMovedHolds", { address: database(state.moved.kind) ? state.moved.host + ":" + state.moved.port + "/" + state.moved.database : state.moved.kind === "s3" ? "s3://" + state.moved.bucket : masked(state.moved.endpoint ?? "") || "-" })}</p>
          <button type="button" data-moved="file" onClick={page.useFile}>{t("connUseFile")}</button>{" "}
          <button type="button" data-moved="mine" onClick={page.useMine}>{t("connUseMine")}</button>
        </div>
      )}
      <button type="button" id="anyway" hidden={!state.anyway} onClick={() => page.save(true)}>
        {t("connAnyway")}
      </button>{" "}
      <button type="button" id="cancel" onClick={page.cancel}>{t("connCancel")}</button>
    </form>
  );
}

function Parallel() {
  const state = page.parallel.use();
  return (
    <section className="outside" id="parallelSettings" hidden={!state.shown}>
      <b>{t("parallelLimit")}</b>
      <select id="parallelMode" aria-label={t("parallelLimit")} onChange={page.modeChanged}>
        <option value="auto">{state.first || t("parallelDefault")}</option>
        <option value="custom">{t("memoryCustom")}</option>
      </select>
      <input
        id="parallelValue"
        type="number"
        min={1}
        max={9999}
        step={1}
        aria-label={t("parallelCustom")}
        aria-invalid={state.invalid ? state.invalid === "true" : undefined}
        hidden={!state.custom}
        onInput={page.parallelTyped}
      />
      <button id="saveParallel" disabled={state.saving} onClick={page.saveParallel}>{t("save")}</button>
      <span id="parallelStatus" role="status">{state.message}</span>
    </section>
  );
}

/** The button shows the limit which the dialog has left. */
function setMemory() {
  openMemory();
  document.getElementById("memory")!.addEventListener("close", () => page.showMemoryLimit(), { once: true });
}

export function Page() {
  const state = page.store.use();
  const memory = page.memoryLabel.use();
  useMe();
  return (
    <>
      <div id="notice" role="status">{state.notice}</div>
      <h1 className="outside">{t("connectionsTab")}</h1>
      <div id="items"><Part><Rows group="data" /></Part></div>
      <button className="primary" id="open" hidden={state.open || !page.manages()} onClick={() => page.openForm()}>
        {"+ " + t("connAdd")}
      </button>
      <Part><Form /></Part>
      <section className="outside" hidden={!state.data?.items.some((x) => x.kind === "api")}>
        <b>{t("kindApi")}</b>
        <div id="apis"><Part><Rows group="api" /></Part></div>
      </section>
      <section className="outside">
        <b>AI</b>
        <div id="ais">
          <Part><Rows group="ai" /></Part>
          {!can("ai_models") && state.data && !state.data.items.some((x) => x.kind === "ai") && (
            <p className="detail" id="askAi">{t("acAskAi", { permission: permissionName("connections.manage") })}</p>
          )}
          {can("ai_models") && can("ai") && (
            <button type="button" className="link" id="pickAi" onClick={() => page.pickAi()}>
              {state.data?.items.some((x) => x.kind === "ai") ? t("ansChange") : t("aiConnect")}
            </button>
          )}
        </div>
      </section>
      <section className="outside">
        <b>{t("saveWhere")}</b>
        <div id="locations"><Part><Rows group="catalog" /></Part></div>
      </section>
      <section className="outside" hidden={!page.setsMemory()}>
        <b>{t("memoryPanel")}</b>
        <button id="setMemory" onClick={setMemory}>{memory.text}</button>
      </section>
      {page.setsParallel() && <Part><Parallel /></Part>}
      <section className="outside">
        <b>{t("languageLabel")}</b>
        <LanguageChoice id="language" />
      </section>
      <button id="back" hidden={!page.draft()} onClick={page.finish}>{t("connBack")}</button>
    </>
  );
}
