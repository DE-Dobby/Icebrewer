/* Which changes applied from the talk are in the job now. Each apply has a
   number; the job stands at a place in their order, which only apply, undo and
   redo move. Two equal jobs at different places are so kept apart. */

/** One apply: its number in the order, and the job before and after it. */
export interface Step { seq: number; before: string; after: string }

/** `at`: 2·seq is just before apply `seq`, 2·seq+1 just after it. `file`: the
 * place where the job was last seen to be its file's. `redo`: where each undo
 * came from, as the editor's redo holds the job. `disk`: where the first step of
 * this page's undo leads to the file as it was, as after a reload of an unsaved
 * job, the place of that file; `popped`: that step is undone at present. */
export interface Place { at: number; file: number; redo: { at: number; now: string }[]; disk: number | null; popped: boolean }

export const start = (at = 0, file = 0): Place => ({ at, file, redo: [], disk: null, popped: false });

export const isIn = (place: Place, seq: number) => place.at >= 2 * seq + 1;

/** The number of the next apply: those which were undone give way to it. */
export const nextSeq = (place: Place) => Math.floor((place.at + 1) / 2);

/** An edit by hand: nothing can be redone any more, the file neither. */
export const edited = (place: Place): Place => ({ ...place, redo: [], disk: place.popped ? null : place.disk, popped: false });

export function applied(place: Place): Place {
  const seq = nextSeq(place), next = edited(place), upTo = (at: number) => Math.min(at, 2 * seq);
  return { ...next, at: 2 * seq + 1, file: upTo(next.file), disk: next.disk === null ? null : upTo(next.disk) };
}

/** The job was just saved: the file holds this place. */
export const filed = (place: Place): Place => ({ ...place, file: place.at });

const points = (steps: Step[]) => steps.flatMap((x) => [{ at: 2 * x.seq, job: x.before }, { at: 2 * x.seq + 1, job: x.after }]).sort((a, b) => a.at - b.at);

/** After one undo, from the job `from` to the job `now`. `bottom`: nothing is
 * left to undo. */
export function undone(steps: Step[], place: Place, from: string, now: string, bottom = false): Place {
  const redo = [...place.redo, { at: place.at, now: from }];
  // To the file as it was read: its place is known.
  if (bottom && place.disk !== null) return { ...place, at: place.disk, redo, popped: true };
  const all = points(steps);
  const here = all.find((p) => p.at === place.at)?.job;
  // Only cards moved, or an edit on top of this place was taken back.
  if (now === from || (now === here && from !== here)) return { ...place, redo };
  const earlier = all.filter((p) => p.at < place.at && p.job === now).pop();
  return { ...place, at: earlier ? earlier.at : place.at, redo };
}

/** After one redo, to the job `now`. */
export function redone(steps: Step[], place: Place, now: string): Place {
  const redo = place.redo.slice(0, -1), back = place.redo[place.redo.length - 1];
  const at = back ? (back.now === now ? back.at : place.at) : points(steps).find((p) => p.at > place.at && p.job === now)?.at ?? place.at;
  return { ...place, at, redo, popped: false };
}

/** The talk is read beside a job. `disk`: the job is restored and unsaved, so it
 * is the one which was left; else it is the file's. */
export function reread(steps: Step[], place: Place, now: string, disk: boolean): Place {
  if (disk) return { ...place, disk: place.file };
  const here = points(steps).find((p) => p.at === place.at)?.job;
  return { ...place, at: here === now ? place.at : place.file, disk: null };
}
