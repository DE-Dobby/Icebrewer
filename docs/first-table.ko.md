# 첫 테이블 만들기

[English](first-table.md) · [사용 안내](guide.ko.md)

`my-pipeline` 폴더를 만들고 주문 예제를 실행해 봐요. 카탈로그와 데이터는
`my-pipeline/.icebrewer/`에 저장돼요.
데이터베이스 서버를 띄우거나 클라우드 계정을 연결할 필요가 없어요.
편집을 마치지 않아도 Git에서 제외된 `.icebrewer/` 안의 `.icebrewer/drafts/`에 자동으로 임시 저장돼요.
작업 목록에서 **작성 중**인 작업을 열면 이어서 편집할 수 있어요. 목록에서 실행하면 등록된 버전을 사용해요.

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
```

`init`은 [작은 샘플 파일 세 개](../examples/start/)를 `example/` 폴더에 두고 작업 파일
`shop_sales.yaml`을 만들어요. 마지막 줄을 실행하면 42행이 담긴 스냅샷 하나가 보여요.
편집기에서도 같은 파일을 열어요. 작업 목록이 비어 있으면 **예제로 시작**을 눌러 같은 파일을 만들 수도 있어요.

```sh
icebrewer ui --port 0
```

터미널에 나온 주소를 브라우저에서 열어 보세요. **demo.order_lines**를 누르면 스냅샷이 보여요.
같은 입력으로 다시 **Run**(실행)을 눌러도 행은 그대로예요. 파일을 고치기 전에 터미널에서 Ctrl+C로 서버를 꺼 주세요.

기본 언어는 영어예요. 명령에 `--lang ko`를 붙이거나 `export ICEBREWER_LANG=ko`를 실행하면 한국어로 볼 수 있어요.
`init`에 `--lang ko`를 붙이면 작업과 단계 이름도 한국어로 만들어요.
처음부터 한국어로 열려면 `icebrewer ui --lang ko`를 실행하세요. 편집기에서는 왼쪽 아래 톱니바퀴의 **Language**를 누르고, 다른 화면에서는 왼쪽의 **Connections** 아래 **Language**에서 **한국어**를 누르세요. 브라우저가 선택을 기억해요.

## 내리기 · 주문을 읽고 걸러 내요

왜 42행일까요? `example/orders.csv`에는 주문이 48건 있고, 작업은 결제된 주문만 남겨요.
그다음 주문마다 회원과 상품 정보를 붙여요.

```yaml
collect:
  orders: example/orders.csv
  members: example/members.json
  products: example/products.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
  with_members:
    join: [paid, members]
    by: member_id
    how: left
  order_lines:
    join: [with_members, products]
    by: product_id
    how: left
  category_totals:
    from: order_lines
    group_by: category
    metrics:
      quantity: CAST(sum(quantity) AS BIGINT)
      amount: CAST(sum(quantity * unit_price) AS BIGINT)
```

같은 행으로 분류별 합계 테이블 `demo.sales`도 만들어요.
[SQL을 직접 쓰거나](combine.ko.md) Iceberg 스냅샷을 읽을 수도 있어요.

## 맛보기 · 바뀔 내용을 미리 봐요

적재하기 전에 바뀔 내용을 봐요. `example/orders.csv`에서 1001번 주문의 수량을 3에서 5로 고치고
맨 아래에 `1049,2026-12-01,M01,P01,2,paid`를 한 줄 추가해요.
`shop_sales.yaml`의 `serve` 설정은 번호가 같은 주문을 갱신하고 새 주문을 추가해요.

```yaml
serve:
  demo.order_lines:
    from: order_lines
    mode: upsert
    key: order_id
    check:
      title: Check order IDs
      unique: order_id
      min_rows: 1
  demo.sales:
    from: category_totals
    mode: overwrite
```

```sh
icebrewer verify shop_sales.yaml
icebrewer lineage shop_sales.yaml demo.sales.amount
```

한 건은 바뀌고 한 건은 새로 들어와요. 나머지 41건은 그대로예요.
주문 번호가 겹치지 않는지, 행이 하나 이상인지도 확인해요.
아직 테이블에는 아무것도 쓰지 않았어요.

`icebrewer ui --port 0`을 다시 실행하고 터미널에 나온 주소를 여세요.
**Jobs**(작업 목록)가 보이면 **Shop sales**를 누르세요. 편집기에서 실행한 적이 있으면 목록부터 열려요.
**Preview**(미리 보기)를 누르면 바뀐 주문과 새 주문이 보이고, 바뀐 값은 전 값과 나란히 나와요.
창을 닫고 **demo.sales**를 누르세요. **Column lineage**(열의 출처)에서
`amount`를 고르면 금액이 어느 파일에서 왔는지 알 수 있어요. Ctrl+C로 서버를 꺼 주세요.

## 담기 · 적재하고 이전 상태로 되돌려요

```sh
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
icebrewer ui --port 0
```

새 스냅샷에는 43행이 있어요. 터미널에 나온 주소를 열고, 작업 목록이 보이면 **Shop sales**를 누르세요. 왼쪽의 **History**(실행 기록)에는 날짜별 실행이 보여요. 다시 42행으로 돌아가려면 **demo.order_lines**의
**Snapshot**(스냅샷) 탭에서 이전 시점을 고르고 **Restore snapshot**(이 시점으로 되돌리기) 버튼을 눌러요.
다 봤으면 Ctrl+C로 서버를 꺼 주세요. 나중에 복원하려면 스냅샷 기록을 남겨 두세요.

## 실패한 실행 이어서 실행하기

각 테이블은 검사를 통과하면 바로 게시돼요. 실패한 단계의 하위 단계만 차단되고,
일부 테이블만 적재한 실행은 `partial`로 끝나요. 실패한 단계를 고친 뒤
`icebrewer run shop_sales.yaml --resume`을 실행하면 같은 실행 ID로 남은 테이블을 마저 처리해요.
처음부터 실행하기 전에 게시된 테이블을 확인하세요. 추가 모드에서는 같은 행이 두 번 들어갈 수 있어요.
[이전 결과를 다시 쓰는 조건, 입력 변경, 동시 실행](guide.ko.md#실패한-실행-이어서-실행하기)은 사용 안내에 있어요.
