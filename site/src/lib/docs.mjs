// Which files of the repository are pages, and the order of the menu.
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { REPO } from './paths.mjs';

// Written for those who release Icebrewer, or for PyPI: left on GitHub.
const NOT_PAGES = new Set(['licenses', 'package', 'releasing']);

export const docNames = readdirSync(path.join(REPO, 'docs'))
  .filter((f) => f.endsWith('.md') && !f.endsWith('.ko.md'))
  .map((f) => f.slice(0, -3))
  .filter((name) => !NOT_PAGES.has(name))
  .sort();

/** The source of a doc. A doc without a Korean file is shown in English. */
export function docSource(name, lang) {
  const korean = `docs/${name}.ko.md`;
  if (lang === 'ko') {
    try {
      return { from: korean, text: readFileSync(path.join(REPO, korean), 'utf-8'), translated: true };
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
  }
  const from = `docs/${name}.md`;
  return { from, text: readFileSync(path.join(REPO, from), 'utf-8'), translated: lang === 'en' };
}

/** The page which a file of the repository became, if it became one. */
export function docPage(file) {
  const lang = file.endsWith('.ko.md') ? 'ko' : 'en';
  const english = file.replace(/\.ko\.md$/, '.md');
  if (english === 'CHANGELOG.md') return { lang, path: 'changelog/' };
  const found = /^docs\/([^/]+)\.md$/.exec(english);
  if (found && docNames.includes(found[1])) return { lang, path: `docs/${found[1]}/` };
  return null;
}

// Sections of the README which are pages too: from one heading to another.
const README_PAGES = {
  install: {
    en: { file: 'README.md', from: 'Install', to: 'Your first table' },
    ko: { file: 'README.ko.md', from: '설치하기', to: '첫 테이블 만들기' },
  },
};

export function readmeSection(file, from, to) {
  const lines = readFileSync(path.join(REPO, file), 'utf-8').split('\n');
  const start = lines.indexOf('## ' + from);
  const end = lines.indexOf('## ' + to);
  if (start < 0 || end <= start) throw new Error(`${file}: no section from "${from}" to "${to}"`);
  return lines.slice(start, end).join('\n');
}

/** The source of the page `name`: a doc, or a section of the README. */
export function pageSource(name, lang) {
  const readme = README_PAGES[name];
  if (!readme) return docSource(name, lang);
  const { file, from, to } = readme[lang];
  // Its first heading becomes the title of the page.
  const text = readmeSection(file, from, to).replace(/^## /, '# ');
  return { from: file, text, translated: true };
}

export const pageNames = [...Object.keys(README_PAGES), ...docNames];

// What one wants to do, then where it is written: [page, anchor, label].
// An anchor is a pair where the two languages differ.
const MENU = [
  { en: 'Start', ko: '시작', items: [
    ['', null, { en: 'Overview', ko: '처음 화면' }],
    ['install', null, { en: 'Install', ko: '설치하기' }],
    ['first-table', null, { en: 'Your first table', ko: '첫 테이블 만들기' }],
    ['guide', null, { en: 'Full guide', ko: '사용 안내' }],
  ] },
  { en: 'Make jobs', ko: '작업 만들기', items: [
    ['formats', null, { en: 'Read files and S3', ko: '파일과 S3 읽기' }],
    ['database', null, { en: 'PostgreSQL and MySQL', ko: 'PostgreSQL과 MySQL' }],
    ['connections', null, { en: 'Connections', ko: '연결' }],
    ['only-new', null, { en: 'Read only new files', ko: '새 파일만 읽기' }],
    ['guide', ['transform-steps', '변환-단계'], { en: 'Filter, join, aggregate', ko: '거르기, 조인, 집계' }],
    ['combine', null, { en: 'Union and join rules', ko: '합치기와 조인 규칙' }],
    ['python', null, { en: 'Python steps', ko: '파이썬 단계' }],
    ['collect', null, { en: 'Collect with Python', ko: 'Python으로 수집' }],
    ['guide', ['row-counts-and-checks', '행-수와-검사'], { en: 'Checks', ko: '검사' }],
    ['upsert', null, { en: 'Update or insert', ko: '키로 갱신·추가' }],
    ['elt', null, { en: 'ETL and ELT', ko: 'ETL과 ELT' }],
  ] },
  { en: 'Run every day', ko: '매일 돌리기', items: [
    ['schedule', null, { en: 'Schedules', ko: '예약 실행' }],
    ['airflow', null, { en: 'Airflow', ko: 'Airflow' }],
    ['guide', ['run-date', '기준일자'], { en: 'Run date', ko: '기준일자' }],
    ['guide', ['run-several-days', '여러-날-실행하기'], { en: 'Run several days', ko: '여러 날 실행하기' }],
    ['guide', ['resume-a-failed-run', '실패한-실행-이어서-실행하기'], { en: 'Resume a failed run', ko: '실패한 실행 이어서 하기' }],
    ['operations', null, { en: 'Run on a server', ko: '서버에서 실행하기' }],
    ['sign-in', null, { en: 'Sign-in and permissions', ko: '로그인과 권한' }],
    ['docker', null, { en: 'Docker', ko: 'Docker' }],
    ['notify', null, { en: 'Notifications', ko: '실행 알림' }],
  ] },
  { en: 'Look after', ko: '관리하기', items: [
    ['guide', ['compare-before-loading', '적재-전-변경-사항-비교'], { en: 'Preview before loading', ko: '담기 전에 비교하기' }],
    ['changes', null, { en: 'Change history', ko: '변경 기록' }],
    ['care', null, { en: 'Table care', ko: '테이블 정리' }],
    ['lineage', null, { en: 'Trace a column', ko: '열의 출처 추적' }],
    ['export', null, { en: 'Export a table', ko: '테이블 내보내기' }],
    ['maintenance', null, { en: 'Upgrades and privacy', ko: '업그레이드와 개인정보' }],
  ] },
  { en: 'Reference', ko: '참고', items: [
    ['reference', null, { en: 'CLI and YAML', ko: '명령어와 YAML' }],
    ['catalog', null, { en: 'Catalogs', ko: '카탈로그' }],
    ['guide', ['memory-limit', '메모리-한도'], { en: 'Memory limit', ko: '메모리 한도' }],
    ['performance', null, { en: 'Run time and memory', ko: '실행 시간과 메모리' }],
    ['vectors', null, { en: 'Document search', ko: '문서 검색' }],
    ['live-checks', null, { en: 'Local server tests', ko: '로컬 서버 테스트' }],
  ] },
];

/** The menu in one language. A new doc appears under Reference by itself. */
export function menu(lang, titleOf) {
  const listed = new Set(MENU.flatMap((g) => g.items.map(([name]) => name)));
  return MENU.map((group, index) => {
    const items = group.items.map(([name, anchor, label]) => ({
      name,
      anchor: anchor ? anchor[lang === 'ko' ? 1 : 0] : null,
      label: label[lang],
    }));
    if (index === MENU.length - 1) {
      for (const name of docNames) {
        if (!listed.has(name)) items.push({ name, anchor: null, label: titleOf(name) });
      }
    }
    return { heading: group[lang], items };
  });
}
