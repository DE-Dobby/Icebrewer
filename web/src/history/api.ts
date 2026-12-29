import { readData, request } from "../core/server.ts";

/** The server answered with a sentence of what is wrong. */
export class Refused extends Error {}

/** One request of the change history. A silent server throws a TypeError with its sentence. */
export async function ask<T>(action: string, body: unknown = {}): Promise<T> {
  return post<T>("changes_" + action, body);
}
export async function post<T>(route: string, body: unknown): Promise<T> {
  const data = await readData<any>(await request(route, body));
  if (data?.error) throw new Refused(data.error);
  return data as T;
}

/** A request which writes job files. Where its answer is lost, ``wrote`` is told:
 * the files may have been written, so they are to be read again. */
export async function writing<T>(wrote: () => void, work: Promise<T>): Promise<T> {
  try {
    return await work;
  } catch (e) {
    if (!(e instanceof Refused)) wrote();
    throw e;
  }
}
