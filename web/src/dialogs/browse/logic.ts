// The chooser of files and folders, without the page.
export type Entry = { name: string; dir: boolean; size: number; modified: number; value?: string };

export function fileSize(bytes: number, lang: string) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (bytes >= 1000 && i < units.length - 1) {
    bytes /= 1000;
    i++;
  }
  return new Intl.NumberFormat(lang, { maximumFractionDigits: i && bytes < 10 ? 1 : 0 }).format(bytes) + " " + units[i];
}

export function fileKind(name: string, say: { csv: string; parquet: string; text: string }) {
  const types: Record<string, string> = {
    csv: say.csv, tsv: "TSV", json: "JSON", jsonl: "JSON Lines", parquet: say.parquet,
    orc: "ORC", avro: "Avro", md: "Markdown", markdown: "Markdown", txt: say.text, pdf: "PDF",
  };
  const codecs: Record<string, string> = { gz: "gzip", zst: "Zstandard", bz2: "bzip2", xz: "xz" };
  const parts = name.toLowerCase().split(".");
  const codec = Object.hasOwn(codecs, parts.at(-1)!) ? codecs[parts.at(-1)!] : undefined;
  if (codec) parts.pop();
  const last = parts.at(-1)!;
  const type = Object.hasOwn(types, last) ? types[last] : last;
  return codec ? type + " (" + codec + ")" : type;
}

export const parentFolder = (folder: string) => folder.slice(0, folder.lastIndexOf("/")) || "/";

/** A complete listing filters here. A capped one is filtered by the server. */
export function shownEntries(entries: Entry[], complete: boolean, filter: string) {
  const needle = filter.normalize("NFC").toLowerCase();
  return complete ? entries.filter((e) => e.name.normalize("NFC").toLowerCase().includes(needle)) : entries;
}

export function crumbs(folder: string) {
  const parts = folder.split("/").filter(Boolean);
  return ["/", ...parts].map((name, i) => ({
    text: i && i < parts.length ? name + " /" : name,
    folder: "/" + parts.slice(0, i).join("/"),
    current: i === parts.length,
  }));
}

/** A folder as the job would write it: from the project folder when it is inside. */
export const asWritten = (folder: string, project: string) =>
  folder === project ? "." : folder.startsWith(project + "/") ? folder.slice(project.length + 1) : folder;
