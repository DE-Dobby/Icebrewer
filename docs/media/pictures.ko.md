# 0.5.0의 그림

[English](pictures.md)

`make_pictures.py`가 스스로 만드는 예제 프로젝트에서 모든 그림을 한 번에 찍어요.

```bash
python docs/media/make_pictures.py --install
```

Chrome이나 Chromium, `playwright`, `pillow`가 필요해요. 크기는 파일의 픽셀 크기예요.
모두 데스크톱 브라우저의 PC 너비, 1440 × 900 창에서 영상까지 2배로 찍어요. 창의 세로는
**Tables**만 970, 설정 칸을 잘라 낸 그림은 980(조인은 1100)이에요. 기본 README의 그림은 영어이고,
한국어 README에는 한국어 화면과 한국어 단계 이름으로 찍은 그림이 따로 있어요. 가이드 그림 중
`guide-`로 시작하는 부분 그림은 영어이고, 작업 목록·Flow + YAML·코드 화면·변경 기록·실행
기록·테이블은 문서의 언어를 따라요.

커밋하기 전에 모든 그림을 눈으로 확인하세요. 개인 경로, 이름, 주소가 없어야 하고, 잘린
곳이나 의도하지 않은 빈 화면이 없어야 해요.

수집, 예약, Airflow 페이지의 그림(`collect-step`, `schedule-job`, `schedule-tab`,
`airflow-dag`, 각각 `-ko`도)은 스크립트가 만들지 않아요. `examples/collect`의 파일로
만든 프로젝트에서 1280 × 800 창을 두 배 크기로 직접 찍어요. 예약은 진짜 crontab이
아닌 가짜 crontab에 켜요.

| 파일 | 화면 | 보여 줄 상태 | 크기 |
| --- | --- | --- | --- |
| `orders-en.webp`, `orders-ko.webp` (영상, README) | 편집기 | Daily sales(일별 매출): 왼쪽에서 오른쪽으로 놓인 전체 그래프, `orders` 설정, **Add region**(지역 붙이기) 단계, **Preview**, 기준일자를 넣은 **Run**, `shop.daily_by_region`의 **Snapshot**, `amount`의 **Column lineage** | 2880 × 1800 |
| `editor.png`, `editor-ko.png` (website, blog) | 편집기 | **Add region**을 선택: 그래프, 단계 막대, 오른쪽 설정, 아래 결과 | 2880 × 1800 |
| `jobs.png`, `jobs-ko.png` (가이드) | **Jobs** | 왼쪽 메뉴, 작업마다의 **흐름**, 기준일자가 있는 완료한 작업, 실행 중인 주간 내보내기, 실패한 재고 검사, **Run all** | 가로 2880, 목록 끝까지 |
| `flow.png`, `flow-ko.png` (가이드) | 편집기의 **Flow + YAML** | **Add region** 선택: 그래프, YAML에 표시한 그 단계의 줄, 설정과 결과 | 2880 × 1800 |
| `guide-join.png` (가이드) | 편집기 오른쪽 칸 | 조인 설정: 키 열과 나오는 행 | 오른쪽 칸 |
| `guide-filter.png` (가이드) | 편집기 오른쪽 칸 | 조건 한 줄과 남는 행 수가 보이는 필터 | 오른쪽 칸, 세로 1000 |
| `guide-table-step.png` (가이드) | 편집기 오른쪽 칸 | **Replace only the run date**를 고른 테이블 단계 | 오른쪽 칸 |
| `guide-required.png` (가이드) | 편집기 | 단계 막대의 **•••**로 조인을 넣고 **Finish step**을 눌러 필수 칸이 표시된 상태 | 2880 × 1800 |
| `guide-file-chooser.png` (가이드) | 편집기의 파일 선택 창 | 날짜별 CSV 파일이 있는 폴더 | 파일 선택 창 |
| `guide-run-date.png` (가이드) | 기준일자 창 | 어제, Asia/Seoul | 창 크기 |
| `guide-run-dialog.png` (가이드) | 실행 창 | 이전 날짜를 채운 기준일자 | 창 크기 |
| `code.png`, `code-ko.png` (Python) | 넓은 코드 화면 | Python 단계: 입력 열, 코드에 적은 설정값, 코드, **Show result**의 결과와 출력 | 2880 × 1800 |
| `changes.png`, `changes-ko.png` (변경 기록) | **Change history** | 규칙 하나를 바꾼 일별 매출: 위는 전, 아래는 후, 바뀐 조건 | 2880 × 1800 |
| `runs.png`, `runs-ko.png` (가이드) | **Run history** | 일별 작업이 하루에 하나씩 있는 7일, 오늘 선택, 확인할 실행 하나 | 2880 × 1800 |
| `tables.png`, `tables-ko.png` (가이드) | **Tables** | `shop.orders`: 만드는 과정, 스냅샷, 정리, 앞쪽 행 | 2880 × 1940 |
| `social.png` (저장소 미리 보기) | `social.html`로 만듦 | 영어 영상 첫 장면의 그래프와 단계 막대. 둘 다 잘리지 않았는지 확인 | 1280 × 640 |

실행 기록 그림은 스크립트가 일별 작업의 지난 실행을 지난 한 주에 하루 하나씩 옮기고, 작업
목록 그림에서 중간에 멈춘 실행은 지워요. 테이블의 스냅샷 시각은 찍은 때 그대로예요.
