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
편집기에서는 **수집 → 데이터베이스**를 누르고 **shop_db**를 선택해요.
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
