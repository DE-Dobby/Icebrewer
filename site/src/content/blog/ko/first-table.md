---
title: 10분 만에 첫 테이블 만들기
description: Icebrewer에 들어 있는 예제로 설치부터 결과 확인까지 따라 해요.
date: 2026-12-29
tag: 따라 하기
order: 2
---
작은 가게 예제를 만들어 Iceberg 테이블 두 개에 담고, 주문 하나를 고친 뒤 되돌려 볼게요. 빈 폴더에서 Icebrewer 0.4.0으로 따라 해 본 순서예요. 데이터베이스 서버나 클라우드 계정은 필요 없어요.

## 설치하기

macOS나 Linux(glibc 2.28 이상), Python 3.11~3.14와 [uv](https://docs.astral.sh/uv/getting-started/installation/)가 필요해요.

```sh
uv tool install icebrewer
```

## 예제를 만들고 실행하기

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline --lang ko
cd my-pipeline
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
```

`init`은 `example/` 폴더에 작은 파일 세 개를 두고 작업 파일 `shop_sales.yaml`을 만들어요. `--lang ko`를 붙이면 작업과 단계 이름이 한국어예요. `verify`는 실행하면 어떻게 될지 보여 주기만 하고 아무것도 쓰지 않아요. `run`은 테이블 두 개를 적재하고, `history`에는 42행짜리 스냅샷 하나가 보여요.

왜 42행일까요? `example/orders.csv`에는 주문이 48건 있고 작업은 결제된 주문만 남겨요. 그다음 주문마다 회원과 상품 정보를 붙여요. 같은 행으로 분류별 합계 테이블 `demo.sales`도 만들어요.

## 편집기 열기

```sh
icebrewer ui --port 0 --lang ko
```

터미널에 나온 주소를 여세요. 처음 열면 작업이 메모리를 얼마나 쓸지 물어봐요. **가볍게** 그대로 두고 **시작**을 누르면 돼요. 작업의 그래프가 보여요. 작업 목록이 보이면 그 작업을 누르세요.

**demo.order_lines**를 누르면 스냅샷과 행이 보여요. 다 봤으면 Ctrl+C로 서버를 꺼요.

## 주문을 고치고, 담기 전에 확인하기

`example/orders.csv`에서 1001번 주문의 수량을 3에서 5로 고치고 맨 아래에 이 줄을 더해요.

```text
1049,2026-12-01,M01,P01,2,paid
```

```sh
icebrewer verify shop_sales.yaml
```

`demo.order_lines`에는 1건 추가, 1건 변경, 41건 그대로라고 나오고, 바뀐 수량은 전 값과 나란히 보여요. 아직 아무것도 쓰지 않았어요. 편집기의 **미리 보기**에서도 같은 것을 볼 수 있어요.

숫자가 어디에서 왔는지 궁금하면 열의 출처를 물어봐요.

```sh
icebrewer lineage shop_sales.yaml demo.sales.amount
```

## 담고, 되돌리기

```sh
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
icebrewer ui --port 0 --lang ko
```

이제 스냅샷이 두 개이고 새 스냅샷은 43행이에요. 편집기에서 **demo.order_lines**를 누르고, **스냅샷** 탭에서 이전 시점을 골라 **이 시점으로 되돌리기**를 눌러요. 테이블은 다시 42행이 돼요. Ctrl+C로 서버를 꺼요.

## 다음에 볼 것

- [매일 들어오는 파일 처리하기](/blog/daily-files/)
- [사용 안내](docs/guide.ko.md)
- [명령어와 YAML](docs/reference.ko.md)
