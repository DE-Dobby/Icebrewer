// The program reads the files and draws the pages; nothing is made up here.
import type { Choice, Outline } from "./model.ts";

export type Ask = <T>(action: string, body: Record<string, unknown>) => Promise<T>;
export type ReadBack = { text: string; missing: string[] };

export function partsApi(ask: Ask) {
  return {
    files: async (path: string) => (await ask<{ files: string[] }>("part-files", { path })).files,
    outline: (path: string) => ask<Outline>("outline", { path }),
    async page(path: string, page: number, width: number) {
      const { png } = await ask<{ png: string }>("page-image", { path, page, width });
      const bytes = Uint8Array.from(atob(png), (c) => c.charCodeAt(0));
      const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
      // A canvas, because the editor allows no picture from data in the page.
      const canvas = Object.assign(document.createElement("canvas"), { width: bitmap.width, height: bitmap.height });
      canvas.getContext("2d")!.drawImage(bitmap, 0, 0);
      bitmap.close();
      return canvas;
    },
    read: (path: string, choice: Choice | null) => ask<ReadBack>("read-parts", { path, choice }),
  };
}
export type PartsApi = ReturnType<typeof partsApi>;
