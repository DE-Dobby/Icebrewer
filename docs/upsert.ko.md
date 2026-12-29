# 키로 행을 갱신하거나 추가하기

[English](upsert.md)

```yaml
collect:
  customers: customers.csv
serve:
  shop.customers:
    from: customers
    mode: upsert
    key: [region, customer_id]
    check:
      unique: [region, customer_id]
```

키 열이 하나면 `key: customer_id`로 지정해요. 편집기에서는 **증분**의 **키로 갱신**을
선택하고 목록에서 키 열을 골라요. 입력과 대상 테이블 각각에서 키 하나가
행 하나를 가리켜야 해요. 이번에 바꾸지 않는 행도 검사해요. 키에 중복이나
NULL이 있으면 예시를 최대 세 개 보여 주고 적재를 멈춰요. 먼저 데이터를
수정하세요. 키로는 중첩되지 않은 열을 사용해요.

처음 적재할 때는 입력을 기준으로 테이블을 만들어요. 그다음부터는 기존 테이블과
같은 최상위 열을 모두 보내야 하고 Iceberg 형식도 호환돼야 해요.
열 순서는 달라도 돼요. 빠진 열이나 새 열이 있으면 실패해요. 변환 단계에서
열을 맞추거나, 새 열을 받으려면 [`new_columns: add`](reference.ko.md#새-열)를
적으세요. 키가 일치하면 NULL을 포함해
행 전체를 갱신해요. 값이 양쪽 모두 NULL이거나 양쪽 모두 NaN이면 같다고 봐요.
입력에 없는 키는 [`remove_missing`](#없어진-행-지우기)을 쓰지 않는 한 그대로 남아요.

`columns`를 쓰면 `key`와 `replace_by`에는 테이블의 열 이름을 적어요. 새 테이블은
[파티션과 정렬](reference.ko.md#열과-테이블-옵션)도 정할 수 있어요. 다시 쓰는
파일도 테이블의 정렬 순서를 따르고, 파티션 값이 바뀐 행은 새 파티션으로 옮겨요.

## 한 번에 읽은 정정 데이터에서 최신 행 남기기

읽을 파일 두 개에 같은 키가 있으면 갱신 전에 한 행을 골라 주세요. 각 행에
키별로 증가하는 정수 버전 번호를 빈칸 없이 넣어요. 예를 들어 두 파일에
id가 1이고 버전이 각각 1, 2인 행이 있다면 아래 쿼리는 버전 2를 남겨요.

```yaml
collect:
  changes: {path: day*.csv, only_new: true}
transform:
  latest:
    from: changes
    sql: |
      SELECT DISTINCT ON (id) * FROM changes ORDER BY id, rev DESC
serve:
  demo.latest: {from: latest, mode: upsert, key: id}
```

복합 키라면 두 절 모두에 키 열 전체를 같은 순서로 먼저 적어 주세요.
버전 번호가 같을 수 있다면 순서를 확정할 열을 정렬 기준 끝에 추가하세요.
파일 순서와 `dedupe`만으로는 어떤 행이 남을지 보장할 수 없어요. 이 쿼리는
이번에 읽는 행끼리만 비교해요. 다음 실행에 예전 버전이 도착하면 대상에
이미 저장된 최신 행을 덮어쓸 수 있어요.

## 문서의 모든 조각 교체하기

```yaml
collect:
  pieces: pieces.parquet
serve:
  shop.pieces:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
```

변경한 문서마다 **새 조각 전체**를 보내세요. 그룹을 구분하는 열은 키에 포함해야
해요. 변경된 문서의 조각을 한 번에 교체하면서 더 이상 없는 조각은 삭제해요.
입력에 없는 문서는 유지해요. 조각을 하나도 보내지 않는 방식으로 문서를 지울
수는 없으니 `remove_missing`을 쓰세요. 조각이 모두 같으면 다시 쓰지 않아요. 전체 문서의 교체 결과를
판단할 때는 일부 행만 미리 보지 마세요.

## 없어진 행 지우기

실행할 때마다 전체가 들어오는 입력(문서 폴더, 매일 밤 내보내기 등)을 테이블에
그대로 비출 수 있어요.

```yaml
collect:
  customers: customers.csv
serve:
  shop.customers:
    from: customers
    mode: upsert
    key: customer_id
    remove_missing: 20%
```

입력에 없는 키의 행은 지워요. `replace_by`를 쓰면 입력에 그 값이 없는 그룹
전체를 지워요. 비율은 한 번 실행이 지울 수 있는 양을 테이블의 행 수나 그룹 수로
세어(내림) 제한해요. 하나뿐인 경우가 아니면 하나는 항상
지울 수 있고, `0%`이면 하나도 지울 수 없어요. 넘으면 실행이 멈추고 몇 개가 없어지는지와 앞의 몇 개를
보여 주며 아무것도 바꾸지 않아요. `true`는 개수에 제한 없이 지워요. 입력에 행이
하나도 없으면 항상 멈춰요.

입력은 전체여야 해요. 테이블 위에 `only_new`나 기준일자가 있는 작업은 받지 않고,
`verify --sample`도 받지 않아요. `filter`, `join`, `dedupe` 단계에서 빠진 행도
없어진 것으로 봐요. `LIMIT`이나 현재 시각 조건이 있는 데이터베이스 쿼리도 일부만
읽지만 Icebrewer는 알 수 없어요.

지운 행은 **이전 스냅샷에 남아 있고**, Icebrewer는 스냅샷을 지우지 않아요.
완전히 지워야 하는 데이터는 다른 도구로 스냅샷 만료와 파일 정리를 해야 해요.

## 미리 보기, 검사와 복구

`icebrewer verify path.yaml`은 데이터를 쓰지 않고 추가, 갱신, 변경 없음, 삭제
행 수와 변경 전후 예시를 최대 다섯 건 보여 줘요. 앞의 세 수를 합하면 입력
행 수예요. 삭제는 사라진 조각과 `remove_missing`이 지운 행을 세고, 변경 없음은 입력 중 기존 값과 일치한
행만 세요. 실행할 때는 반영 예정인 전체 데이터를 검사해요. DataFusion이
키로 행 위치를 찾고 PyIceberg가 변경된 파일만 다시 써요. 같은 파일의 다른
행이 이동해도 갱신으로 세지 않아요. 전체 테이블과 입력, 키 인덱스가 메모리에
들어가야 해요.

변경이 없으면 데이터 스냅샷을 만들지 않아요. 대신 Iceberg 테이블 속성에 실행
기록을 남기고, `only_new`를 쓰면 현재 스냅샷에 연결된 파일 목록 위치도 저장해요.
실행 기록은 계속 쌓여요. 롤백한 뒤에도 완료된 실행 ID로는 다시 적재하지 않아요.
다시 반영하려면 새 ID를 쓰세요. 롤백하면 선택한 스냅샷의 파일 목록도 복원돼요.
실행 중 main이 바뀌면 반영에 실패해요. SQLite는 진행 기록 속성으로,
[REST는 전용 태그로](catalog.ko.md#동시-쓰기) 충돌을 확인해요. 실행이 중단되면
어떤 스냅샷에서도 쓰지 않는 파일이 남을 수 있어요.
