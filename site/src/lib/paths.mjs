// Addresses of the site and of the repository it is built from.
import { existsSync } from 'node:fs';
import path from 'node:path';

export const BASE = '/Icebrewer/';
export const ORIGIN = 'https://de-dobby.github.io';
export const REPOSITORY = 'https://github.com/DE-Dobby/Icebrewer';
export const LANGS = ['en', 'ko'];
// The build runs in site/.
export const SITE = process.cwd();
export const REPO = path.resolve(SITE, '..');

/** The address of a page: url('ko', 'docs/guide/') is /Icebrewer/ko/docs/guide/. */
export const url = (lang, page = '') => BASE + (lang === 'ko' ? 'ko/' : '') + page;
/** The address of a file which is the same in every language. */
export const asset = (file) => BASE + file;
export const absolute = (address) => ORIGIN + address;
export const inRepo = (file) => existsSync(path.join(REPO, file));

export const langPaths = () => [
  { params: { lang: undefined }, props: { lang: 'en' } },
  { params: { lang: 'ko' }, props: { lang: 'ko' } },
];
