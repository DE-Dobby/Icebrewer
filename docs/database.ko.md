# PostgreSQL과 MySQL에서 데이터 수집하기

[English](database.md)

[연결](connections.ko.md)에서 데이터베이스 주소를 테스트하고 저장하세요. 같은 이름의 환경 변수가 우선해요.

`uv tool install "icebrewer[postgres]"` 또는
`uv tool install "icebrewer[mysql]"`로 필요한 드라이버를 설치해요. 쓰는 선택 기능은 한 명령에 모두 적어 주세요.
각각 pg8000(BSD-3-Clause)과 PyMySQL(MIT)을 사용해요.
두 드라이버 모두 파이썬으로 작성됐고, 기본 설치에 SQLGlot(MIT)이 포함돼요.

CLI나 편집기를 시작하기 전에 환경 변수 `ICEBREWER_CONNECTION_SHOP_DB`를 설정해요.
값은 `postgresql://USER:PASSWORD@HOST:5432/DATABASE` 또는
`mysql://USER:PASSWORD@HOST:3306/DATABASE` 형식이에요. 사용자 이름과
비밀번호에 있는 특수 문자는 퍼센트 인코딩해요. 읽기 전용 계정을 따로 만들어 쓰세요.
localhost, 127.0.0.1, ::1 외에는 기본으로 TLS를 사용하고 호스트 이름을 확인해요.
`?sslmode=verify-full`을 붙이면 항상 인증서를 확인해요.
신뢰할 수 있는 개발 환경에서만 `?sslmode=disable`로 암호화를 끄세요.

`icebrewer test-connection shop_db`로 읽기 전용 SELECT를 실행해 연결을 확인해요.
편집기에서는 그래프 아래 막대의 **DB**를 누르고 **shop_db**를 선택해요.
목록에는 연결 이름만 표시돼요. 쿼리는 작업과 함께 저장되고 결과는 미리 보기에
나타날 수 있어요. YAML이나 SQL에 인증 정보를 입력하지 마세요.

```yaml
collect:
  orders:
    connection: shop_db
    table: public.orders
    row_limit: 100000
serve:
  sales.orders:
    from: orders
    mode: overwrite
```

테이블 이름에는 영문자, 숫자, 밑줄을 사용해요. 직접 쿼리를 쓰려면 `table` 대신
`query: SELECT id, amount FROM orders WHERE amount > 0`을 넣으세요.
WITH로 시작해도 되지만 SELECT 문은 하나만 사용할 수 있어요.
문장 중간의 세미콜론, 잠금을 거는 조회, SELECT INTO는 피해 주세요.
열 이름이 겹치면 별칭을 지정해요. 각 수집 단계는 별도의 읽기 전용
REPEATABLE READ 트랜잭션에서 데이터를 읽은 뒤 롤백해요. MySQL에서는 일관된
조회를 위해 InnoDB처럼 트랜잭션을 지원하는 테이블을 사용하세요.
데이터베이스 함수가 외부 시스템에 영향을 줄 수 있으니 신뢰하는 SQL만 실행하세요.
서버는 요청마다 30초 안에 답해야 해요. 큰 정렬이나 집계처럼 첫 행이 나오기까지
더 걸리는 쿼리는 시간 초과로 실패해요. 이때는 materialized view나 테이블에
결과를 미리 만들어 두세요.

한 단계에서 기본 100,000행 또는 Arrow 데이터 128 MiB를 초과하면 실패해요.
조회 조건으로 행을 줄이거나 필요한 열만 선택하세요. 드라이버 버퍼, 한 번에
읽는 최대 512행, 다른 단계와 결과 테이블도 메모리를 사용해요.
개별 값이 너무 크면 메모리가 부족할 수 있어요. 일부 데이터만 읽어 확인하려면
`verify --sample N`을 사용하세요.

## 기준일자

[기준일자](guide.ko.md#기준일자)가 있는 작업은 `date_column`으로 테이블의 하루치만
읽거나 쿼리에 `$run_date`를 쓸 수 있어요. 둘 다 바인딩한 값이며 행은
데이터베이스에서 걸러요. `date_column`에는 `table`과 날짜 또는 타임스탬프 열이
필요해요. PostgreSQL `timestamptz`와 MySQL `TIMESTAMP`는 작업 시간대의 자정을
기준으로 하고, `timestamp`와 `DATETIME`은 적힌 그대로 비교해요.

`$run_date`가 있는 PostgreSQL 쿼리는 작업의 시간대로 실행해요. MySQL 세션은
UTC를 유지하므로 `TIMESTAMP` 열의 하루치를 읽을 때는 `date_column`을 쓰세요.

PostgreSQL 17과 MySQL 8.4 서버로 시험했어요.

## 바뀐 행만 읽기

데이터베이스 수집 단계에 `incremental`을 적으면 처음 한 번은 전부 읽고, 다음부터는
기준 열의 값이 지난번보다 새로워진 행만 읽어요. 편집기에서는 **바뀐 행만 읽기**를
켜고 기준 열을 골라요. 그러면 그 수집 단계의 결과에 **이번에 읽을 행 보기**가 생겨요.
지금 실행하면 읽을 행 가운데 앞부분을 기준 열을 표시해서 보여 주고, 아무것도 담지
않아요.

```yaml
collect:
  orders:
    connection: shop_db
    table: public.orders
    incremental: updated_at
serve:
  sales.orders:
    from: orders
    mode: upsert
    key: id
```

기준 열은 정수, 날짜, 타임스탬프 중 하나이고 모든 행에 값이 있어야 해요. 어디까지
읽었는지는 테이블의 스냅샷에 행과 같은 커밋으로 적혀요. 그래서 실행이 실패하면 위치도
그대로이고, 롤백하면 행과 함께 이전 위치로 돌아가요. 바뀐 행이 없어도 더 읽은
위치를 남기려고 빈 스냅샷을 쓸 수 있어요.

`upsert`에서 시각 열은 지난번 값보다 `overlap`만큼 앞부터 읽어요. 따로 적지 않으면
10분이고, `overlap: 1h`, `2d`, `0`처럼 바꿀 수 있어요. 날짜 열은 하루 단위로 올려서
계산해요. 정수 열은 앞당기지 않고 지난번 값과 같은 행부터 다시 읽어요. `append`는
지난번 값보다 큰 행만 읽고 `overlap`을 쓸 수 없어요.

읽히지 않는 것은 다음과 같아요.

- 원본에서 지운 행은 테이블에 남아요. 필터나 쿼리의 `WHERE`를 더는 통과하지 못하는
  행도 예전 값 그대로 남아요.
- 기준 열을 바꾸지 않은 수정은 읽히지 않아요.
- `overlap`보다 늦게 저장되면서 값은 그 이전인 행은 읽히지 않아요. 데이터베이스는
  커밋 전에 `updated_at` 시각과 일련번호를 정하므로 실제로 생길 수 있어요. `append`는
  앞당겨 읽지 않아서, 더 큰 `id`를 읽은 뒤에 작은 `id`의 행이 커밋되면 그 행은
  빠져요. 이렇게 들어올 수 있다면 `upsert`를 쓰세요.
- 조인한 다른 테이블만 바뀌면 이미 적재한 행에는 반영되지 않아요.
- `append`에서, 마지막으로 읽은 값과 같은 값의 행이 읽은 뒤에 들어오면 빠져요. 시각을
  초 단위까지만 저장하면 생기기 쉬워요.
- 원본을 비우거나 번호를 다시 매긴 뒤 마지막 값보다 커진 경우예요. 처음부터 다시
  읽거나 새 테이블에 적재하세요.
- 시간대 없는 시각은 가을에 시계를 되돌리면 한 번 더 나와요. `overlap`이 그 구간까지
  닿지 않으면 되돌아간 시간의 행이 빠져요.

`upsert`에서 전부 다시 읽으려면 `icebrewer run orders --from-start`를 실행하거나
**처음부터 다시 읽기**를 눌러요. 지운 행은 그래도 남아요. Icebrewer가 알아서 다시
읽지는 않아요. `append`는 모든 행이 한 번 더 들어가므로 `--from-start`를 쓸 수 없어요.
새 테이블에 적재하세요.

다시 시도와 이어서 하기는 마지막 지점부터 다시 읽고, `run --all`은 작업마다 바뀐 행을
읽어요. 이어서 하기는 처음 읽던 대로 읽으므로 `--from-start`는 `--resume`, `--all`,
`--from`과 함께 쓸 수 없어요. 바뀐 행만 읽는 작업은 날짜 범위로 실행할 수 없어요.
날짜마다 그날의 행이 아니라 지난 실행 뒤에 바뀐 행을 읽게 되니까요.

다음 경우에는 실행과 미리 보기가 멈추고 해결 방법을 알려 줘요.

- 기준 열이 빈 행이 있어요. MySQL의 0 날짜도 빈 값으로 봐요.
- 미래이거나 범위를 벗어난 값이 있거나, 가장 큰 값이 지난번보다 작아졌어요.
- 지난번 이후 연결, 테이블, 쿼리, 기준 열이 바뀌었거나, 연결 이름이 가리키는 서버나
  데이터베이스, 또는 수집과 테이블 사이의 단계가 바뀌었어요(검사와 제목은 바꿔도 돼요).
- 다른 작업이 테이블을 덮어썼거나, 만료된 이력 때문에 덮어썼는지 알 수 없어요.
- 원본을 읽는 동안 다른 실행이나 롤백이 테이블을 바꿨어요.
- `append` 대상 테이블에 이 방식으로 적재하지 않은 행이 있어요.

바뀐 행만으로도 결과가 같은 작업만 받아요.

- 데이터베이스 수집 하나가 테이블 하나를 `upsert`나 `append`로 채워요.
  `remove_missing`, `replace_by`, `date_column`, `$run_date`, `save_raw`와는 함께
  쓸 수 없어요.
- 쿼리, 필터, SQL 단계는 행 단위 처리만 돼요. 집계, `DISTINCT`, `LIMIT`, 윈도 함수,
  서브쿼리, 쿼리 안의 조인은 안 돼요. Icebrewer가 모르는 함수도 거절하고, 때에 따라
  달라지는 `'now'`, `'today'`, `'tomorrow'`, `'yesterday'`도 거절해요.
- `append`의 기준 열은 정수나 타임스탬프여야 해요. 날짜는 단위가 너무 커요.
- 나누기 단계는 쓸 수 없어요. 글이 짧아지면 예전 조각이 테이블에 남아요.
- 조인 단계는 바뀐 행을 모두 남겨야 해요. 이 수집이 첫 번째인 left 조인이나 두
  번째인 right 조인만 돼요.
- 합치기와 한 행 남기기는 `upsert`에서만 돼요. 한 행 남기기는 테이블의 키를
  기준으로 기준 열의 최신 값을 남겨야 해요.
- 집계 단계는 쓸 수 없어요.

데이터베이스 뷰 안은 Icebrewer가 볼 수 없어요. 집계, 개수 제한, 조인이 있는 뷰에는
`incremental`을 쓰지 마세요.

## 형식과 한도

Arrow에서는 최대 76자리까지 고정 소수점의 정밀도와 소수 자릿수를 유지해요.
정밀도 제한이 없는 PostgreSQL NUMERIC은 DECIMAL(p,s)로 변환하세요.
시간대가 있는 시각은 UTC로, JSON과 UUID는 문자열로, PostgreSQL 1차원 배열은
목록으로 읽어요. MySQL의 부호 없는 정수는 범위를 유지하고 TIME은 기간으로
읽어요. TINYINT(1)은 0, 1, NULL만 허용해요. BIT(1)은 불리언, 더 넓은 BIT는 부호 없는 64비트 정수로 읽어요.
0으로 채운 날짜는 NULLIF나
명시적 형 변환으로 처리하세요. 지원하지 않는 형식은 오류에 이름이 표시돼요.
부호 없는 정수나 38자리를 넘는 소수 등은 적재 전에 Iceberg가 지원하는 형식으로 변환하세요.

PostgreSQL을 직접 테스트하려면 가상 환경에 postgres 옵션과 pytest, `pgserver`를
설치한 뒤 `python -m pytest tests/test_database.py`를 실행하세요.
테스트가 로컬 서버를 따로 시작하고 종료해요.
[로컬 MySQL과 Polaris 테스트](live-checks.ko.md)에서 Docker 실행 방법을 확인하세요.
