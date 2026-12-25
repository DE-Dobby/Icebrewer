# The contract of the new editor

The editor is React only.
`server.py` serves `editor.html` with `web/editor.js` and `editor.css` inline.

## Files
| Where | What | Owner |
|---|---|---|
| `core/types.ts` | `Step`, `Edge`, `Kind`. A step has the field names of the old `N[key]` | S |
| `core/kinds.ts` | `schema`, `kindText(kind)` (old `T`), `stepNames`, `bandOf`, `W`, `H` | S |
| `core/model.ts` | `serialize`, `openGraph`, rules, `validPairs`, `csvPath`, `docPath` (pure) | S |
| `core/graph.ts` | `reach`, `positionRows`, `B1`, `arrange` (pure) | S |
| `core/store.ts` | the state and every action | S |
| `core/server.ts` | `editorRead`, `request`, `readData`, `onStale`, `stepStale`, `repeatedKey` | S |
| `core/steps.ts` | `stepParent`, `stepSignature`, `stepAsk`, `stepInfo`, `unfinishedBefore` | S |
| `core/values.ts` | `num`, `memorySize`, `composing`, `nameMap`, `columnKind`, `typeName`, `sqlName`... | S |
| `ui/` | shared parts: `ColumnButton`/`ColumnList`, `StepNote`/`StepFailure`/`StepButton`, `useSynced` | who adds them |
| `styles/` | the old CSS word for word, one file per old fragment, imported in the old order by `editor.css`. Already complete: add no rules of your own there unless a rule was made by a script | all |

## State
`const s = useEditor()` (`editor/useEditor.ts`) gives `store.state` and redraws after every change.
The objects are changed **in place**: `React.memo` on a step or on `N` would not see a change.
Outside React: `subscribe`, `getVersion`, `state`.

`N` steps by key, `E` lines `[from,to]`, `S` run state by step, `sel`, `es` (chosen line), `tab`
(`main|cfg|search`), `pick`, `B2` (top of the serve band), `canvasW` (the canvas writes it),
`busy`, `msg`, `runDate`, `validating`, `connections`.

## Actions (`core/store.ts`)
- `edit(change, field?)` — **the way to change a step**: mutate in `change`. It does undo, the draft,
  clears results and redraws. For typing give `field`, e.g. `` `${stepId(n)}:0` ``: one undo step per box.
- `amendEdit()` — what the editor filled in by itself (part of the last edit).
- `redraw()` — after changing view state only (not the graph).
- `selectStep(key, settings?)`, `choose(key)` (no redraw), `selectLine(i)`, `setTab(tab)`
- `add(kind,x,y,from?,between?)`, `link(a,b)`, `remove()`, `tidy()`, `followSource()`
- `undoEdit(redo?)`, `serialize(draft?)`, `stepId(n)` (stays through renames and undo)
- `on(event, hook)`: `edited, amended, added (detail: key), opened, arranged, removed, undone`

## A settings panel
```ts
// steps/summary/index.ts
import { registerStep } from "../../editor/registry";
registerStep("agg", { Panel: Summary, problem: (key, n) => undefined });
// steps/index.ts
import "./summary";
```
`Panel({step, n})` draws the whole settings body of the step: everything inside `#ins` under the
tab bar except `#stepInputs`, so also its `.fs` fields. It is mounted afresh for another step
(its React key is `stepId`), so local state is per step. Read with `useEditor()`, write with `edit`.
Text fields: controlled, `onInput`, `composing(e.nativeEvent)`.
`problem` and `fields` (`Field`) feed the step frame, which marks the elements at their `at` selectors.
The frame writes its hints into your elements from a layout effect, as the old page did; do not draw them.
Columns of the input: `stepInfo(step)` (call while drawing; the page redraws when the answer comes).

## The canvas and other places
`registerPlace("canvas" | "studio" | "dialogs", Component)` in `editor/registry.ts`, imported from
`steps/index.ts` or `pages/editor.tsx`. `canvas` replaces `#vw`, and draws `#emptySteps`, `#lbs`,
`.zm` beside it, inside `.vb`. Cards read `s.N`, `s.S`, `s.sel`; a drag writes `n.x`/`n.y`, calls
`redraw()` while moving and `edit(() => {})` on release. Keys: `selectStep`, `remove`, `add`, `link`.
Unfinished marks on cards: `unfinished.check(key)` of `core/steps.ts`.

## Not there yet (S)
Save, draft, run and progress, conflict dialog, leave guard, step frame, menus (`popup`), step list.

## Filter panel
