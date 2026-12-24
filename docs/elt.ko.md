# ETL과 ELT

[English](elt.md) · [사용 안내](guide.ko.md)

ETL은 원본을 읽고 변환한 뒤 결과를 저장해요. ELT는 읽은 원본을 먼저
Iceberg에 저장하고 그 스냅샷을 읽어 변환해요. 원본과 결과는 모두
뷰가 아닌 테이블로 저장해요.

```sh
icebrewer init --elt shop
cd shop
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer run shop_sales.yaml --transform-only
```

예제는 원본 세 개를 `raw.orders`, `raw.members`, `raw.products`에 저장한 뒤
그 사본으로 `demo.order_lines`와 `demo.sales`를 만들어요. 편집기에서 원본 단계를 선택한 뒤 **설정**에서
**원본을 Iceberg에 먼저 저장**을 켜고 테이블 이름을 입력하세요.
미리 보기에서는 실제로 쓰지 않고 저장할 행 수를 보여 줘요.

```yaml
collect:
  online: {path: online/*.csv, only_new: true, save_raw: raw.online}
serve:
  sales.orders: {from: online, mode: overwrite}
```

기본적으로 실행할 때마다 원본 테이블을 교체해요. `only_new: true`를 쓰면
새 파일의 행만 추가하고 처리한 파일 목록을 원본 테이블에 기록해요.
새 파일이 없어도 변환은 저장된 **전체** 행을 읽어요. 결과는 전체 교체나
키 기반 갱신으로 저장하세요. `save_raw`와 `only_new: true`를 함께 쓰면
연결된 모든 대상에서 추가 모드를 쓸 수 없어요. `only_new`를 쓰지 않으면
추가 모드에서 기존 행이 중복될 수 있어 미리 보기에 경고가 나와요.
스냅샷 이력이 만료되면 롤백을 확인할 수 없어 `read: all`만 지원해요.

변환이나 결과 저장이 실패해도 저장한 원본은 남아요. 작업을 고친 뒤
**변환만 다시 실행**을 누르면 현재 원본 스냅샷을 읽어요. 실행할 모든 외부
입력에 저장된 원본이 있어야 해요. 하위 작업을 제외하려면 `--only`를 쓰세요.
일반 Iceberg 입력은 설정한 스냅샷을 읽어요. 같은 `--run-id`로 재시도하면
보존 중인 해당 실행의 원본 스냅샷을 다시 사용해요.

파일, 문서, 데이터베이스 입력에 `save_raw`를 쓸 수 있어요. 입력마다 결과와
다른 고유한 테이블 이름을 쓰세요. 다른 입력에서 이미 사용하는 원본 테이블이라면
`save_raw`에 다른 이름을 지정하세요. 다른 입력의 호환 가능한 테이블을 의도적으로
교체하려면 전체 교체 방식의 입력에 `overwrite_raw: true`를 넣고 실행 후
제거하세요. 스키마가 달라졌다면 새 테이블을 쓰세요.

같은 데이터베이스 연결과 쿼리에서 마지막 세미콜론을 추가하거나 기본 행 제한을 명시해도 같은 요청으로 인식해요. 전체 작업을 새로 실행하면 원본을 다시 읽고, 이어서 실행할 때만 같은 요청에 저장된 스냅샷을 사용해요.
