// The command which connects an AI tool to the table.
import { useRef, useState } from "react";
import { t } from "../core/i18n";
import { can, useMe } from "../core/can";
import { editorRead } from "../core/server";
import type { PanelProps } from "../editor/registry";
import { useEditor } from "../editor/useEditor";

let kind = "code", opened = false;

export function AiTools({ n }: PanelProps) {
  useEditor();
  useMe();
  const table = n.c[0][1].trim();
  return table && can("ai_tools") ? <Box key={table} table={table} /> : null;
}

function Box({ table }: { table: string }) {
  const [data, setData] = useState<any>(null);
  const [, setKind] = useState(kind);
  const [said, setSaid] = useState("");
  const code = useRef<HTMLPreElement>(null);
  const asked = useRef(false);
  const toggle = async (open: boolean) => {
    opened = open;
    if (!open || asked.current) return;
    asked.current = true;
    const answer = await editorRead("ai_tools", { table }).catch((e) => ({ error: e.message }));
    // A failed read is asked again at the next opening.
    if (answer.error) asked.current = false;
    setData(answer);
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code.current!.textContent!);
      setSaid(" " + t("aiCopied"));
    } catch {
      getSelection()!.selectAllChildren(code.current!);
      setSaid(" " + t("aiSelected"));
    }
  };
  return (
    <details className="aiTools" ref={(box) => { if (box && opened && !box.open) box.open = true; }}
      onToggle={(e) => toggle(e.currentTarget.open)}>
      <summary>{t("aiTitle")}</summary>
      <div>
        {data?.error ? <p className="error">{data.error}</p> : data && (
          <>
            <div className="aiKinds">
              {[["code", "Claude Code"], ["desktop", "Claude Desktop"], ["cursor", "Cursor"]].map(([k, label]) => (
                <button key={k} type="button" className="bt" data-f={"ai:" + k} aria-pressed={kind === k}
                  onClick={() => { kind = k; setKind(k); setSaid(""); }}>
                  {label}
                </button>
              ))}
            </div>
            <p className="mu">{t(kind === "code" ? "aiCode" : kind === "desktop" ? "aiDesktop" : "aiCursor")}</p>
            <pre ref={code}>{kind === "code" ? data.code : data.settings}</pre>
            <button type="button" className="bt" onClick={copy}>{t("aiCopy")}</button>
            <span role="status">{said}</span>
            {data.docker && <p className="mu">{t("aiDocker")}</p>}
            <p>{t("aiSends")}</p>
          </>
        )}
      </div>
    </details>
  );
}
