import assert from "node:assert/strict";
import { test } from "node:test";
import { lengthText, markText, saysWhenChanged } from "./incremental.ts";

const year = new Date().getFullYear();

test("a mark without a zone is shown as the database wrote it", () => {
  assert.equal(markText(`${year}-12-23T02:59:30.123456`, "naive"), "December 23 at 02:59");
  assert.equal(markText(`${year}-01-01`, "date"), "January 1");
  assert.equal(markText("2001-03-09T23:00:00.000000", "naive"), "March 9, 2001 at 23:00");
});

test("a number is shown with its digits", () => {
  assert.equal(markText("9223372036854775807", "int"), "9,223,372,036,854,775,807");
});

test("an overlap is counted in its largest whole unit", () => {
  assert.equal(lengthText(600), "10 minutes");
  assert.equal(lengthText(3600), "1 hour");
  assert.equal(lengthText(90), "90 seconds");
  assert.equal(lengthText(172800), "2 days");
});

test("only a whole name of a time of change says when a row was changed", () => {
  for (const name of ["updated_at", "updated", "update_time", "modified_at", "modified", "last_modified", "last_updated",
    "UPDATED_AT", "updatedAt", "LastModifiedDate", "updated_on"]) assert.ok(saysWhenChanged(name), name);
  for (const name of ["password_changed_at", "status_changed_at", "email_updated_at", "exchanged_at", "unchanged_since",
    "changed_at", "updated_by", "update", "created_at", "id"]) assert.ok(!saysWhenChanged(name), name);
});
