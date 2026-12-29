// The video of each language, once its files are in public/video/.
import { existsSync } from 'node:fs';
import path from 'node:path';
import { SITE, asset } from './paths.mjs';

export function video(lang) {
  const has = (file) => existsSync(path.join(SITE, 'public/video', file));
  const picture = ['jpg', 'png', 'webp']
    .flatMap((kind) => [`icebrewer-${lang}.${kind}`, `icebrewer-${lang}-poster.${kind}`, `poster-${lang}.${kind}`])
    .find(has);
  return {
    poster: picture ? asset('video/' + picture) : asset(`media/editor${lang === 'ko' ? '-ko' : ''}.png`),
    file: has(`icebrewer-${lang}.mp4`) ? asset(`video/icebrewer-${lang}.mp4`) : null,
    captions: has(`icebrewer-${lang}.vtt`) ? asset(`video/icebrewer-${lang}.vtt`) : null,
  };
}
