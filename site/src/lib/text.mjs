// Words of the site's own pages. The docs and the change log are not here:
// they are read from the repository.
export const TEXT = {
  en: {
    start: 'Get started', docs: 'Docs', blog: 'Blog', changelog: 'Change log', github: 'GitHub',
    other: '한국어', otherLang: 'ko', skip: 'Skip to the text', enlarge: 'Open full size', nav: 'Main',
    search: 'Search docs and posts', searchShort: 'Search', close: 'Close', nothing: 'Nothing found.',
    searchOff: 'Search is not available.', results: (n) => (n === 1 ? '1 page' : `${n} pages`),
    onThisPage: 'On this page', menu: 'Menu of the docs', copy: 'Copy', copied: 'Copied',
    security: 'Security', contributing: 'Contributing',
    trademarks: 'Apache Iceberg and Apache DataFusion are trademarks of the Apache Software Foundation. Icebrewer is an independent project, neither affiliated with nor endorsed by the Foundation.',
    edit: 'This page on GitHub', untranslated: 'This page is not translated yet.',
    latest: 'Latest posts', allPosts: 'All posts', rss: 'RSS',
    watch: 'Watch the video', play: 'Play', pause: 'Pause', seek: 'Position in the video', fullScreen: 'Full screen', captions: 'Captions',
    screen: 'The Icebrewer editor with the graph of a daily sales job',
  },
  ko: {
    start: '시작하기', docs: '설명서', blog: '블로그', changelog: '변경 내역', github: 'GitHub',
    other: 'English', otherLang: 'en', skip: '본문으로 건너뛰기', enlarge: '크게 보기', nav: '주 메뉴',
    search: '설명서와 글에서 찾기', searchShort: '찾기', close: '닫기', nothing: '찾은 것이 없어요.',
    searchOff: '지금은 찾을 수 없어요.', results: (n) => `${n}개 페이지`,
    onThisPage: '이 페이지에서', menu: '설명서 목차', copy: '복사', copied: '복사했어요',
    security: '보안 안내', contributing: '기여하기',
    trademarks: 'Apache Iceberg와 Apache DataFusion은 Apache Software Foundation의 상표예요. Icebrewer는 재단과 제휴 관계가 없으며 재단의 공식 추천을 받지 않은 독립 프로젝트예요.',
    edit: 'GitHub에서 보기', untranslated: '이 페이지는 아직 번역되지 않았어요.',
    latest: '최근 글', allPosts: '글 모두 보기', rss: 'RSS',
    watch: '영상 보기', play: '재생', pause: '멈춤', seek: '영상 위치', fullScreen: '전체 화면', captions: '자막',
    screen: '일별 매출 작업의 그래프를 연 Icebrewer 편집기',
  },
};
