// Under the list of what may follow: what the chosen function does, with an example.
import type { Help } from "./help";

export function FunctionHelp({ help }: { help: Help }) {
  return (
    <>
      <code>{help.call}</code>
      <p>{help.text()}</p>
      <code className="fnExample">{help.example}</code>
    </>
  );
}
