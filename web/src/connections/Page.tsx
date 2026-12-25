import { useEffect, useRef } from "react";
import type { Connection } from "../api/types.ts";
import { t } from "../core/i18n.ts";
import { openMemory } from "../dialogs/memory/Memory.tsx";
import "../styles/preferences.css";
import { Part } from "../ui/Part.tsx";
import { database } from "./model.ts";
import type { FieldKey } from "./model.ts";
import * as page from "./state.ts";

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
  };
  const address = database(kind)
    ? item.host + ":" + item.port + "/" + item.database
    : kind === "s3"
      ? "s3://" + item.bucket
      : item.endpoint;
  const info = origin === "local" ? t("localLocation") : kinds[kind] + " · " + (origins[origin] || address);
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
          (name === catalog ? <strong>{t("connCurrent")}</strong> : button("use", t("connUse"), page.use))}
        {/* An AI is changed where its answers are asked for. */}
        {origin === "saved" && kind !== "ai" && button("edit", t("connEdit"), page.edit)}
        {origin !== "local" && button("try", t("connTry"), page.tryIt)}
        {origin === "saved" && button("remove", t("connRemove"), page.remove)}
      </div>
    </section>
  );
}

const local: Connection = { name: "local", kind: "catalog", origin: "local" };

function Rows({ catalogs }: { catalogs: boolean }) {
  const { data, listing } = page.store.use();
  const items = data ? [local, ...data.items] : [];
  return items
    .filter(item => (item.kind === "catalog") === catalogs)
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
        required={field?.required}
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
    kind === "s3" ? t("connKey") : kind && !database(kind) ? t("connToken") : t("connPassword");
  return (
    <form
      id="form"
      autoComplete="off"
      hidden={!state.open}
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
      <div className="grid" id="fields">
        <label hidden={layout ? !layout.manual : undefined}>
          {t("connKind")}
          <select id="kind" onChange={page.kindChanged}>
            <option value="postgres">{t("kindPostgreSQL")}</option>
            <option value="mysql">{t("kindMySQL")}</option>
            <option value="s3">{t("kindS3")}</option>
            <option value="catalog">{t("connCatalog")}</option>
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
        <button className="primary" id="save" disabled={state.saving}>{t("connTest")}</button>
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
  return (
    <>
      <div id="notice" role="status">{state.notice}</div>
      <h1 className="outside">{t("jobSettings")}</h1>
      <b className="outside">{t("connectionsTab")}</b>
      <div id="items"><Part><Rows catalogs={false} /></Part></div>
      <button className="primary" id="open" hidden={state.open} onClick={() => page.openForm()}>
        {"+ " + t("connAdd")}
      </button>
      <Part><Form /></Part>
      <section className="outside">
        <b>{t("saveWhere")}</b>
        <div id="locations"><Part><Rows catalogs /></Part></div>
      </section>
      <section className="outside">
        <b>{t("memoryPanel")}</b>
        <button id="setMemory" onClick={setMemory}>{memory.text}</button>
      </section>
      <Part><Parallel /></Part>
      <section className="outside">
        <b>{t("languageLabel")}</b>
        <button id="language" onClick={page.changeLanguage}>{t("currentLanguage") + " → " + t("otherLang")}</button>
      </section>
      <button id="back" hidden={!page.draft()} onClick={page.finish}>{t("connBack")}</button>
    </>
  );
}
