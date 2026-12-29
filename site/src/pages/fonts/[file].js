// The licences of the fonts, beside the fonts which the site serves.
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { SITE } from '../../lib/paths.mjs';

const LICENCES = {
  'pretendard-LICENSE.txt': 'node_modules/pretendard/dist/LICENSE.txt',
  'ibm-plex-mono-LICENSE.txt': 'node_modules/@fontsource/ibm-plex-mono/LICENSE',
};

export const getStaticPaths = () => Object.keys(LICENCES).map((file) => ({ params: { file } }));

export const GET = ({ params: { file } }) => new Response(readFileSync(path.join(SITE, LICENCES[file])));
