// The pictures of the docs, served as they are in docs/media.
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { REPO } from '../../lib/paths.mjs';

const folder = path.join(REPO, 'docs/media');
const TYPES = { png: 'image/png', webp: 'image/webp', jpg: 'image/jpeg', svg: 'image/svg+xml' };

export const getStaticPaths = () =>
  readdirSync(folder).filter((f) => path.extname(f).slice(1) in TYPES).map((file) => ({ params: { file } }));

export const GET = ({ params: { file } }) =>
  new Response(readFileSync(path.join(folder, file)), { headers: { 'Content-Type': TYPES[path.extname(file).slice(1)] } });
