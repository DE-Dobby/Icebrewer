// "Add connection" inside the editor's panel. The old page mounts its connection
// form there in a shadow root, so its styles stay its own.
import { useEffect, useRef, useState } from "react";
import { createPortal, flushSync } from "react-dom";
import { readPlain, send } from "../../api/client";
import { t } from "../../core/i18n";
import css from "../../styles/connection-form.css?inline";
import { parseAddress, suggestedName, overridden } from "./address.ts";

const keys = ["host", "port", "user", "database", "bucket", "region", "endpoint", "warehouse"] as const;
type Field = (typeof keys)[number];
const databaseFields: Field[] = ["host", "port", "user", "database"];
const empty = {
  kind: "postgres", host: "", port: "", user: "", database: "", bucket: "", region: "", endpoint: "", warehouse: "",
  name: "", secret: "", address: "", tls: true,
};
type Values = typeof empty;

type Props = { onSelect: (name: string) => void; onCancel: () => void };

export function AddConnection(props: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [root, setRoot] = useState<ShadowRoot | null>(null);
  useEffect(() => {
    const element = host.current!;
    setRoot(element.shadowRoot ?? element.attachShadow({ mode: "open" }));
  }, []);
  return (
    <>
      <div ref={host} />
      {root && createPortal(<Form {...props} />, root)}
    </>
  );
}

function Form({ onSelect, onCancel }: Props) {
  const [v, setValues] = useState<Values>(empty);
  const latest = useRef(v);
  latest.current = v;
  const [opened, setOpened] = useState(false);
  const [manual, setManual] = useState(false);
  // Which fields show is decided when the address or kind changes, not while one is typed in.
  const [layout, setLayout] = useState({ values: empty, manual: false });
  const [notice, setNotice] = useState("");
  const [feedback, setFeedback] = useState("");
  const [anyway, setAnyway] = useState(false);
  const [saving, setSaving] = useState(false);
  const revision = useRef<string | undefined>(undefined);
  const parsed = useRef(""), suggested = useRef(""), alive = useRef(true);
  // Counts the changes of the form, for a test which ends after one.
  const edits = useRef(0);
  const address = useRef<HTMLInputElement>(null), kindBox = useRef<HTMLSelectElement>(null);

  const api = async (body: Record<string, unknown>) => {
    body.revision = revision.current;
    const reply = await readPlain<any>(await send("connections", body));
    if (reply.error) throw Error(reply.error);
    if (reply.revision) revision.current = reply.revision;
    return reply;
  };
  const change = (next: Partial<Values>) => {
    latest.current = { ...latest.current, ...next };
    setValues(latest.current);
  };
  const lay = (byHand = manual) => setLayout({ values: latest.current, manual: byHand });
  const resetError = () => {
    edits.current++;
    setFeedback("");
    setAnyway(false);
  };

  useEffect(() => {
    alive.current = true;
    api({}).then(
      (data) => {
        if (!alive.current) return;
        const fixed = overridden(data);
        if (fixed) setNotice(t("connOverride").replace("{location}", () => (fixed === "local" ? t("connLocal") : fixed)));
        flushSync(() => setOpened(true));
        address.current?.focus();
      },
      (e) => alive.current && setNotice(e.message),
    );
    return () => void (alive.current = false);
  }, []);

  const parse = (text: string) => {
    resetError();
    const cleared: Partial<Values> = { address: "", secret: "" };
    for (const k of keys) cleared[k] = "";
    change(cleared);
    const found = parseAddress(text);
    if (!found) return setFeedback(t("connAddress"));
    let name = latest.current.name;
    if (!name || name === suggested.current) name = suggested.current = suggestedName(found.base);
    change({ ...found.fields, kind: found.kind, tls: found.tls, name, address: (parsed.current = found.href), secret: found.password });
    lay();
  };
  // React's onChange is the input event; this is the one when the box is left.
  useEffect(() => {
    const box = address.current;
    if (!box) return;
    const left = () => {
      if (box.value !== parsed.current) parse(box.value);
    };
    box.addEventListener("change", left);
    return () => box.removeEventListener("change", left);
  });

  const save = async (despite: boolean) => {
    if (saving) return;
    const now = latest.current;
    if (!manual && (!parsed.current || parsed.current !== now.address)) return setFeedback(t("connAddress"));
    const body: Record<string, unknown> = {
      action: "add", name: now.name, kind: now.kind, secret: now.secret, tls: now.tls, anyway: despite,
    };
    for (const k of databaseFields) body[k] = now[k];
    setSaving(true);
    setFeedback(despite ? "" : t("connSaving"));
    const tested = edits.current;
    try {
      const result = await api(body);
      // A response can arrive after another step has been selected.
      if (!alive.current) return;
      if (result.failure) {
        setFeedback(result.failure);
        setAnyway(tested === edits.current);
        return;
      }
      onSelect(now.name);
    } catch (e: any) {
      if (alive.current) setFeedback(e.message);
    } finally {
      if (alive.current) setSaving(false);
    }
  };

  const at = layout.values;
  const shown = (k: Field) =>
    databaseFields.includes(k) && (layout.manual || (k !== "port" && !at[k] && !!at.address));
  const text = (k: Field, more: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <input id={k} value={v[k]} required={databaseFields.includes(k) && k !== "port"} onInput={(e) => change({ [k]: e.currentTarget.value })} {...more} />
  );
  const labels: Record<Field, React.ReactNode> = {
    host: t("fieldhost"), port: t("fieldport"), user: <span id="userLabel">{t("fielduser")}</span>,
    database: t("fielddatabase"), bucket: t("fieldbucket"), region: t("fieldregion"), endpoint: t("fieldendpoint"),
    warehouse: t("fieldwarehouse"),
  };
  const more: Partial<Record<Field, React.InputHTMLAttributes<HTMLInputElement>>> = {
    port: { type: "number", min: "1", max: "65535" }, user: { autoComplete: "off" }, endpoint: { autoComplete: "off" },
  };
  return (
    <>
      <style>{css}</style>
      <main className="inline">
        <div id="notice" role="status">{notice}</div>
        <form
          id="form"
          autoComplete="off"
          hidden={!opened}
          // After the box has taken what was typed: a redraw before that puts the old value back.
          onInput={(e) => {
            const box = e.target as Element;
            // The address clears it before reading itself, and a list only once it has changed.
            if (box !== address.current && box.tagName !== "SELECT") resetError();
          }}
          onSubmit={(e) => {
            e.preventDefault();
            save(false);
          }}
        >
          <h1 id="heading">{t("connAdd")}</h1>
          <label id="paste" hidden={manual}>
            {t("connPaste")}
            <input
              id="address"
              ref={address}
              autoComplete="off"
              spellCheck={false}
              placeholder="postgresql://reader@localhost/shop"
              required={!manual}
              value={v.address}
              onPaste={(e) => {
                e.preventDefault();
                parse(e.clipboardData.getData("text"));
              }}
              onInput={(e) => {
                const value = e.currentTarget.value;
                const { inputType, data } = e.nativeEvent as InputEvent;
                resetError();
                change({ address: value });
                if (inputType === "insertReplacementText" || !inputType || (data?.length ?? 0) > 1) parse(value);
              }}
            />
          </label>
          <div className="grid" id="fields">
            <label hidden={!layout.manual}>
              {t("connKind")}
              <select
                id="kind"
                ref={kindBox}
                value={v.kind}
                onChange={(e) => {
                  resetError();
                  change({ kind: e.target.value, secret: "" });
                  lay();
                }}
              >
                <option value="postgres">{t("kindPostgreSQL")}</option>
                <option value="mysql">{t("kindMySQL")}</option>
              </select>
            </label>
            {keys.map((k) => (
              <label key={k} hidden={!shown(k)}>
                {labels[k]}
                {text(k, more[k])}
              </label>
            ))}
          </div>
          <div className="submit">
            <label>
              {t("connNameLabel")}
              <input id="name" required pattern="[a-z_][a-z0-9_]*" autoComplete="off" value={v.name} onInput={(e) => change({ name: e.currentTarget.value })} />
            </label>
            <label>
              <span id="secretLabel">{t("connPassword")}</span>
              <input id="secret" type="password" autoComplete="new-password" value={v.secret} onInput={(e) => change({ secret: e.currentTarget.value })} />
            </label>
            <button className="primary" id="save" disabled={saving}>{t("connTest")}</button>
          </div>
          <small id="detected">
            {layout.manual || !at.address ? "" : at.kind === "mysql" ? t("kindMySQL") : t("kindPostgreSQL")}
          </small>
          {"\n"}
          <button
            type="button"
            className="link"
            id="manual"
            hidden={manual}
            onClick={() => {
              flushSync(() => {
                setManual(true);
                lay(true);
              });
              kindBox.current?.focus();
            }}
          >
            {t("connFields")}
          </button>
          {"\n"}
          <label id="secure">
            <input type="checkbox" id="tls" checked={v.tls} onChange={(e) => change({ tls: e.target.checked })} /> {t("connTLSOn")}
          </label>
          {"\n"}
          <small id="warning" className="error" hidden={v.tls}>{t("connTLSOff")}</small>
          {"\n"}
          <p id="feedback" className="error" role="alert">{feedback}</p>
          {"\n"}
          <button type="button" id="anyway" hidden={!anyway} onClick={() => save(true)}>{t("connAnyway")}</button>
          {"\n"}
          <button type="button" id="cancel" onClick={onCancel}>{t("connCancel")}</button>
        </form>
      </main>
    </>
  );
}
