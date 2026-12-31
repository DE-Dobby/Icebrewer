import assert from "node:assert/strict";
import { test } from "node:test";
import { useStrings } from "../core/i18n.ts";
import { days, moment, parts, until, weekly, words } from "./timing.ts";

test("a timing of the list is read back", () => {
  assert.deepEqual(parts("every 5m"), ["every", "5m"]);
  assert.deepEqual(parts("daily 03:00 Asia/Seoul"), ["daily", "03:00"]);
  assert.deepEqual(parts("cron 0 3 * * * Asia/Seoul"), ["cron", "0 3 * * *"]);
});

test("missed days which follow each other are one range", () => {
  assert.equal(days(["2026-12-29", "2026-12-27", "2026-12-28", "2026-12-20"]), "12/20, 12/27~29");
});

test("a moment is said in the time zone of the file", () => {
  const now = new Date("2026-12-29T10:00:00Z");
  assert.equal(moment("2026-12-29T18:00:00+00:00", "Asia/Seoul", now).endsWith("03:00"), true);
  assert.equal(moment("2026-12-20T00:00:00+00:00", "Asia/Seoul", now), "12/20 09:00");
});

test("less than a minute ahead is not said as zero minutes", () => {
  useStrings({ schedUnderMinute: "in under a minute" } as Record<string, string>);
  const now = new Date("2026-12-29T10:00:00Z");
  assert.equal(until("2026-12-29T10:00:20Z", now), "in under a minute");
});

test("a cron line of days of the week is read as days", () => {
  assert.deepEqual(weekly("0 3 * * 1,3,5"), { time: "03:00", days: [1, 3, 5] });
  assert.deepEqual(weekly("30 14 * * 7,6"), { time: "14:30", days: [0, 6] });
  for (const other of ["0 3 * * 1-5", "*/5 * * * 1", "0 3 1 * 1", "0 3 * * *"]) assert.equal(weekly(other), null);
  assert.equal(words("cron", "0 3 * * 1,3,5"), "Mon·Wed·Fri 03:00");
});
