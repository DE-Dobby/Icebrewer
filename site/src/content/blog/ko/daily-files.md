---
title: 매일 들어오는 파일 처리하기
description: 하루치 파일만 읽고 테이블에서 그날만 바꿔요.
date: 2026-12-29
tag: 기능
order: 3
---
가게에서 주문 파일이 하루에 하나씩 쌓여요. 실행할 때마다 그날 파일만 읽고 테이블의 다른 날은 그대로 두고, 같은 날을 다시 실행해도 행이 두 번 들어가지 않아야 해요. **기준일자**가 이 일을 해요.

## 작업 만들기

빈 폴더를 만들고 그 안에 `orders` 폴더를 둔 뒤, 아래 내용을 `daily.yaml`로 저장해요.

```yaml
name: 일별 매출
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
serve:
  shop.orders:
    from: paid
    mode: replace_date
    date_column: order_date
    check:
      unique: order_id
      min_rows: 1
```

`run_date`는 실행이 어느 날을 다루는지 정해요. 여기서는 서울 시간대의 어제예요. 경로의 `{run_date}`는 그 날짜가 되고, `replace_date`는 그날의 행만 바꿔요.

## 이틀치 담기

첫 번째 파일을 `orders/2026-03-10.csv`로 저장해요.

```text
order_id,order_date,customer_id,amount,status
1,2026-03-10,1001,32000,paid
2,2026-03-10,1002,8500,paid
3,2026-03-10,1003,4200,cancelled
```

두 번째 파일은 `orders/2026-03-11.csv`예요.

```text
order_id,order_date,customer_id,amount,status
4,2026-03-11,1004,9000,paid
5,2026-03-11,1001,6000,paid
```

오늘이 며칠이든 따라 할 수 있게 `--date`로 날짜를 정해요.

```sh
export ICEBREWER_CATALOG=local
icebrewer run daily.yaml --date 2026-03-10
icebrewer run daily.yaml --date 2026-03-11
```

테이블에는 네 행이 있어요.

## 고친 파일이 다시 왔을 때

10일 파일이 다시 왔어요. 1번 주문은 35000이 되었고 3번 주문은 결제가 되었어요. `orders/2026-03-10.csv`의 두 줄을 고치고, 담기 전에 먼저 봐요.

```text
1,2026-03-10,1001,35000,paid
3,2026-03-10,1003,4200,paid
```

```sh
icebrewer verify daily.yaml --date 2026-03-10
```

1건 추가, 1건 변경, 1건 그대로라고 나와요. 이제 담아요.

```sh
icebrewer run daily.yaml --date 2026-03-10
```

다섯 행이 됐어요. 10일이 세 행이고, 11일의 두 행은 그대로예요.

파일에 담을 행이 하나도 없거나 다른 날짜의 행이 섞여 있으면 아무것도 쓰지 않아요. 파일이 없으면 실행이 실패하고 테이블은 그대로예요.

## 놓친 날 채우기

첫날과 마지막 날을 정해요.

```sh
icebrewer run daily.yaml --from 2026-03-10 --to 2026-03-12
```

12일 파일을 두고 실행하면 10일과 11일은 이미 실행했다고 건너뛰고 12일을 담아요. 파일을 고친 뒤처럼 끝난 날도 다시 담으려면 `--again`을 붙여요.

## 매일 아침 돌리기

Icebrewer에는 예약 실행 기능이 없어요. cron 같은 도구가 `icebrewer run daily.yaml`을 부르게 하면 실행할 때마다 규칙대로 날짜를 정해요. [서버에서 실행하기](docs/operations.ko.md)를 보세요. *덧붙임: 0.5.0에는 [예약 실행](docs/schedule.ko.md)이 있어요.*

SQL, 데이터베이스, 검사에서 쓰는 [기준일자](docs/guide.ko.md#기준일자)와 [여러 날 실행](docs/guide.ko.md#여러-날-실행하기)은 사용 안내에 있어요.
