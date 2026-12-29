// What the film says, in both languages. *A word* is drawn in orange. The times
// are seconds of the film; the WebVTT files are written from the same list.
export const WORDS = {
  en: {
    stops: ["Brew", "Taste", "Pour"],
    tagline: [["Brew", " your data. "], ["Taste", " it. "], ["Pour", " it into Apache Iceberg."]],
  },
  ko: {
    stops: ["내리기", "맛보기", "담기"],
    tagline: [["", "데이터를 "], ["내려서", ", "], ["맛보고", ", "], ["", "Apache Iceberg에 "], ["담으세요", ""]],
  },
};

export const CAPTIONS = [
  [6.8, 12.5, "Drop your files, and they become *steps*.", "파일을 끌어다 놓으면 *단계*가 돼요"],
  [12.8, 16.8, "Drag a *line* to connect them.", "*선*을 끌어 단계를 이어요"],
  [17.1, 22.4, "Keep only the *paid* orders.", "*결제된* 주문만 남겨요"],
  [22.8, 30.0, "Join the customers to add a *region*.", "고객 파일과 조인해 *지역*을 붙여요"],
  [31.8, 35.3, "A *check* guards the table.", "*검사*가 테이블을 지켜요"],
  [35.6, 39.1, "If a rule breaks, the table *stays as it was*.", "규칙에 어긋나면 테이블은 *그대로*예요"],
  [39.4, 43.4, "See what will change *before* it loads.", "적재하기 *전에* 바뀔 내용을 봐요"],
  [43.7, 47.5, "*One* order changed, and *one* is new.", "*한 건*은 바뀌고, *한 건*은 새로 들어와요"],
  [49.3, 55.6, "Press Run to load your *Iceberg table*.", "실행을 누르면 *Iceberg 테이블*에 담겨요"],
  [56.0, 61.7, "Go back to an earlier *snapshot* when you need to.", "필요하면 이전 *스냅샷*으로 되돌려요"],
  [62.0, 65.2, "Write *Python* beside its result.", "*파이썬* 코드 옆에서 결과를 바로 봐요"],
  [65.5, 68.5, "Compare a job *before and after* a change.", "작업에서 바뀐 곳을 *전과 후*로 비교해요"],
  [68.8, 71.8, "Look back at your runs, *day by day*.", "실행 기록을 *날짜별로* 돌아봐요"],
];

// Words which stand in the picture itself, for the WebVTT files only.
export const SHOWN = [
  [1.9, 4.9, "Icebrewer: Brew your data. Taste it. Pour it into Apache Iceberg.", "Icebrewer: 데이터를 내려서, 맛보고, Apache Iceberg에 담으세요"],
  [72.9, 74.9, "uv tool install icebrewer\ngithub.com/DE-Dobby/Icebrewer", "uv tool install icebrewer\ngithub.com/DE-Dobby/Icebrewer"],
];

export const LENGTH = 75;
export const POSTER = 55.3;
