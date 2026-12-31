// The words of the front page. Who it fits sums up the README’s "When to use it".
export const HOME = {
  en: {
    title: 'Brew your data, pour it into Apache Iceberg',
    description: 'A local visual editor and command-line runner that loads files and databases into Apache Iceberg tables with one YAML file. No cluster needed.',
    slogan: ['Brew your data.', 'Taste it.', 'Pour it into Apache Iceberg.'],
    lead: 'Collect, transform and load data into Apache Iceberg with one YAML file. No cluster needed.',
    try: 'Try it in ten minutes',
    brew: {
      title: 'Brew',
      text: 'Read the order file and the customer file, keep the paid orders and add the region of each customer. Draw it as a graph, or write it as YAML.',
      picture: 'The graph of the daily sales job in the editor',
      // The start of the job in the picture: make_pictures.py's daily().
      yaml: `name: Daily sales
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
  customers: customers.csv
transform:
  paid:
    title: Paid orders
    from: orders
    filter: status = 'paid'
  enriched:
    title: Add region
    join: [paid, customers]
    by: customer_id
    how: left
    take: [region]
# ... totals by region, a check and two tables`,
    },
    taste: {
      title: 'Taste',
      text: 'See what would change before anything is written to a table. A changed value stands beside the old one, and a table that fails its checks is not updated.',
      picture: 'The preview window: one changed row and one new row, with the old and the new amount',
    },
    pour: {
      title: 'Pour',
      text: 'Each load leaves a snapshot of the table. If a load was wrong, choose an earlier snapshot and restore it.',
      picture: 'A table, with the job that loads it, its snapshots and its first rows',
    },
    needs: {
      title: 'What you need once it runs every day',
      items: [
        { title: 'What changed, and when', picture: 'changes', text: 'With change history on, each save is recorded in Git, and before and after are drawn as graphs. It is on by default if the project folder is not in a Git repository yet.' },
        { title: 'Did yesterday’s job run?', picture: 'runs', text: 'Run history lists the runs day by day and shows where and why one stopped.' },
        { title: 'When I need my own code', picture: 'code', text: 'Where the built-in steps are not enough, call your own Python function as a step.' },
        { title: 'When a run fails halfway', picture: 'jobs', text: 'Fix the failed step and resume. The run keeps its ID and skips the work that is already done.' },
      ],
    },
    start: {
      title: ['Your first table', 'in ten minutes'],
      text: 'The example comes with its own files, so you have no data to prepare. You need no database server and no cloud account, only macOS or Linux, Python 3.11–3.14 and uv.',
      more: 'Read the steps',
      commands: [
        ['Install', 'uv tool install icebrewer'],
        ['Make the example', 'export ICEBREWER_CATALOG=local\nicebrewer init my-pipeline\ncd my-pipeline'],
        ['Open the editor', 'icebrewer ui'],
      ],
    },
    fit: {
      title: 'Is it for you?', yes: 'It fits', no: 'It does not fit',
      fits: ['You work on one computer, alone or with a few people.', 'Your data fits in that computer’s memory.', 'You want Iceberg tables without running a cluster.'],
      memory: ['How much memory a job uses', 'docs/guide/#memory-limit'],
      not: [
        ['Several tables must change all at once.', 'docs/guide/#publication-and-recovery'],
        ['Jobs must run while your computer is off.', 'docs/schedule/'],
        ['People need separate projects, or rights per table.', 'docs/sign-in/#what-the-roles-do-not-protect'],
        ['You work on Windows.', 'docs/install/'],
        ['You want to run projects you do not trust.', 'https://github.com/DE-Dobby/Icebrewer/blob/main/SECURITY.md'],
        ['Other tools roll back tables in your REST catalog while you load.', 'docs/catalog/#concurrent-writes'],
      ],
    },
  },
  ko: {
    title: '데이터를 내려서 Apache Iceberg에 담으세요',
    description: '파일과 데이터베이스의 데이터를 YAML 파일 하나로 Apache Iceberg 테이블에 적재하는 로컬 편집기와 명령줄 도구예요. 클러스터는 필요 없어요.',
    slogan: ['데이터를 내려서,', '맛보고,', 'Apache Iceberg에', '담으세요'],
    lead: 'YAML 파일 하나로 데이터를 수집하고 변환해 Apache Iceberg에 적재해요. 클러스터는 필요 없어요.',
    try: '10분 만에 해 보기',
    brew: {
      title: '내리기',
      text: '주문 파일과 고객 파일을 읽고, 결제된 주문만 남기고, 고객의 지역을 붙여요. 그림으로 그려도 되고 파일에 직접 써도 돼요.',
      picture: '편집기에서 본 일별 매출 작업의 그래프',
      yaml: `name: 일별 매출
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
  customers: customers.csv
transform:
  paid:
    title: 결제 주문
    from: orders
    filter: status = 'paid'
  enriched:
    title: 지역 붙이기
    join: [paid, customers]
    by: customer_id
    how: left
    take: [region]
# ... 지역별 합계, 검사, 테이블 두 개`,
    },
    taste: {
      title: '맛보기',
      text: '테이블에 쓰기 전에 무엇이 달라지는지 먼저 봐요. 바뀔 값은 전 값과 나란히 나오고, 검사를 통과하지 못한 테이블은 바뀌지 않아요.',
      picture: '미리 보기 화면: 바뀌는 행 하나와 새 행 하나, 금액의 전 값과 새 값',
    },
    pour: {
      title: '담기',
      text: '담을 때마다 테이블의 스냅샷이 남아요. 잘못 담았으면 이전 스냅샷을 골라 되돌려요.',
      picture: '테이블을 만드는 작업, 스냅샷, 앞쪽 행을 보여 주는 화면',
    },
    needs: {
      title: '매일 쓰다 보면 필요한 것',
      items: [
        { title: '무엇이 언제 바뀌었는지', picture: 'changes', text: '변경 기록을 켜면 저장할 때마다 Git에 남고, 전과 후를 그림으로 비교해요. 아직 Git 저장소가 아닌 프로젝트 폴더에서는 기본으로 켜져 있어요.' },
        { title: '어제 작업이 잘 돌았는지', picture: 'runs', text: '실행 기록에서 날짜별 실행과 어디서 왜 멈췄는지 봐요.' },
        { title: '직접 짠 코드를 넣고 싶을 때', picture: 'code', text: '기본 단계만으로 모자랄 때 직접 만든 파이썬 함수를 단계로 써요.' },
        { title: '중간에 실패했을 때', picture: 'jobs', text: '실패한 단계를 고친 뒤 이어서 실행해요. 같은 실행 ID로, 이미 끝난 일은 건너뛰어요.' },
      ],
    },
    start: {
      title: ['10분이면', '첫 테이블이 생겨요'],
      text: '예제 파일이 들어 있어서 준비할 데이터가 없어요. 데이터베이스 서버나 클라우드 계정도 필요 없어요. macOS나 Linux, Python 3.11~3.14와 uv가 있으면 돼요.',
      more: '따라 하는 순서 보기',
      commands: [
        ['설치', 'uv tool install icebrewer'],
        ['예제 만들기', 'export ICEBREWER_CATALOG=local\nicebrewer init my-pipeline --lang ko\ncd my-pipeline'],
        ['편집기 열기', 'icebrewer ui --lang ko'],
      ],
    },
    fit: {
      title: '나에게 맞을까요?', yes: '이럴 때 맞아요', no: '이럴 땐 맞지 않아요',
      fits: ['컴퓨터 한 대에서 혼자 또는 몇 사람이 작업해요.', '데이터가 그 컴퓨터의 메모리에 들어가요.', '클러스터 없이 Iceberg 테이블을 만들고 싶어요.'],
      memory: ['작업이 메모리를 얼마나 쓰는지 보기', 'docs/guide/#메모리-한도'],
      not: [
        ['여러 테이블이 한 번에 바뀌어야 해요.', 'docs/guide/#적재와-복구'],
        ['컴퓨터가 꺼져 있어도 작업이 돌아야 해요.', 'docs/schedule/'],
        ['사람마다 프로젝트를 나누거나 테이블별 권한이 필요해요.', 'docs/sign-in/#역할이-막아-주지-않는-것'],
        ['Windows에서 작업해요.', 'docs/install/'],
        ['신뢰할 수 없는 프로젝트를 실행하려 해요.', 'https://github.com/DE-Dobby/Icebrewer/blob/main/SECURITY.md'],
        ['적재하는 동안 다른 도구가 REST 카탈로그의 테이블을 되돌려요.', 'docs/catalog/#동시-쓰기'],
      ],
    },
  },
};
