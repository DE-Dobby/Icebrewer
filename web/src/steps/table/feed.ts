// Whether a table takes rows of a collect step, and whether its code remembers
// how far it has read. Read from the text of the file without running it.
import { useEffect, useState } from "react";
import { codeFacts } from "../../core/feed";
import { reach } from "../../core/graph";
import { readData, request } from "../../core/server";
import { fitModes, state } from "../../core/store";

export function useFeed(key: string) {
  const source = Object.keys(state.N).find((x) => state.N[x].t === "collect" && reach(state.E, x, key));
  const step = source ? state.N[source] : undefined;
  const code = step?.c[0][1].trim() ?? "";
  const known = codeFacts.get(code);
  const [read, setRead] = useState<{ code: string; position?: boolean }>();
  useEffect(() => {
    let gone = false;
    if (!step || !code || known?.position !== undefined) return;
    const ask = async <T,>(body: Record<string, unknown>) => readData<T>(await request("python", { job: state.job, code, ...body }));
    void (async () => {
      const text = known?.text ?? (await ask<{ text: string | null }>({ op: "read" })).text;
      if (text == null) return;
      const spec = await ask<{ position?: boolean }>({ op: "inspect", text, collect: true, connections: step.conns ?? [] });
      if (gone) return;
      codeFacts.set(code, { text, position: spec.position });
      fitModes();
      setRead({ code, position: spec.position });
    })().catch(() => {});
    return () => { gone = true; };
  }, [code, known?.position]);
  return { fed: !!source, source, position: known?.position ?? (read?.code === code ? read.position : undefined) };
}
