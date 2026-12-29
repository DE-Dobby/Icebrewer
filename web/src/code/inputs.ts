// The columns of a step's inputs, for the code screens. Reading them follows the
// rules of every step editor: large or remote inputs wait until asked.
import { editorRead, onStale } from "../core/server";
import { opens, redraw, serialize, state } from "../core/store";
import { stepSignature } from "../core/steps";
import type { Answer } from "../steps/sql/Box";

const answers = new Map<string, Answer>();
onStale(() => answers.clear());

export const parentsOf = (key: string) => state.E.filter((e) => e[1] === key).map((e) => e[0]);
export const signatureOf = (key: string) => JSON.stringify(parentsOf(key).map((_, i) => stepSignature(key, i)));
export const askStep = <T,>(key: string, want: string, extra: object = {}) =>
  editorRead<T>("step", { job: state.job, revision: state.revision, steps: serialize(), key, want, ...extra }).catch(
    (e) => ({ error: (e as Error).message }) as T,
  );

// Columns of every input, read again only when what feeds them changes.
export function inputs(key: string, load = false): Answer {
  if (!parentsOf(key).length) return { data: { inputs: [] } };
  const signature = signatureOf(key);
  let answer = answers.get(signature);
  // A read which failed is asked again at the next opening.
  if (answer && !(load && answer.data?.deferred) && !(answer.data?.error && answer.at !== opens.count)) return answer;
  const next: Answer = (answer = { loading: true, at: opens.count });
  answers.set(signature, next);
  askStep<Answer["data"]>(key, "inputs", load ? { load: true } : {}).then((data) => {
    Object.assign(next, { loading: false, data });
    redraw();
  });
  return answer;
}
