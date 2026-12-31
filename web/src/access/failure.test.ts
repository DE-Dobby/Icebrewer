import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { exactFailure, failure } from "./failure.ts";

const read = (lang: string) => JSON.parse(readFileSync(new URL(`../../../icebrewer/${lang}.json`, import.meta.url), "utf8"));
const program = (name: string) => readFileSync(new URL(`../../../icebrewer/${name}.py`, import.meta.url), "utf8");

test("every refusal of a company sign-in has its own words", () => {
  const found = [...program("oidc").matchAll(/(?:Refused|Unreachable)\("(oidc\w+)"/g)].map((m) => m[1]!);
  assert.ok(found.length > 20);
  for (const key of found) assert.notEqual(failure(key).what, "acFailOther", key);
});

test("a key which the address made up says only the general sentence", () => {
  for (const key of ["", "<b>x</b>", "constructor", "__proto__", "wrongPassword"]) {
    assert.equal(failure(key).what, "acFailOther");
    assert.equal(exactFailure(key), null);
  }
});

test("the sentences need nothing filled in, in both languages", () => {
  const keys = ["oidcDenied", "oidcState", "oidcClock", "oidcSlow", "oidcSecretRefused", "accountDisabled", "nothing"];
  for (const lang of ["en", "ko"]) {
    const words = read(lang);
    const all = { ...words, ...words.raised };
    for (const key of keys)
      for (const said of [failure(key).what, failure(key).next, exactFailure(key)])
        if (said) assert.ok(all[said] && !all[said].includes("{"), `${lang} ${said}`);
  }
});
