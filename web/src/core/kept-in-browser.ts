// The browser's storage, which it may block or fill: then every access throws.
// The page goes on, and keeps in itself what could not be stored.
type Area = "localStorage" | "sessionStorage";

const unstored = new Map<string, string>();

export function read(area: Area, key: string): string | null {
  const held = unstored.get(area + key);
  if (held !== undefined) return held;
  try {
    return globalThis[area].getItem(key);
  } catch {
    return null;
  }
}

export function write(area: Area, key: string, value: string) {
  try {
    globalThis[area].setItem(key, value);
    unstored.delete(area + key);
  } catch {
    unstored.set(area + key, value);
  }
}

export function drop(area: Area, key: string) {
  unstored.delete(area + key);
  try {
    globalThis[area].removeItem(key);
  } catch {
    // Nothing was stored.
  }
}
