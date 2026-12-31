# Python으로 수집하기

[English](collect.md) · [CLI와 YAML 참조](reference.ko.md#collect)

수집 단계는 프로젝트의 `collect` 함수로 행을 가져와요. API, 노드, 그 밖에 Python이
닿는 곳이면 돼요. 어디까지 읽었는지 기억해 두면 다음 실행은 거기부터 읽어요.

```yaml
collect:
  numbers:
    python: code/numbers.py
serve:
  demo.numbers: {from: numbers, mode: append}
```

```python
import pyarrow as pa

from icebrewer import Position


def collect(position=None, *, upto: int = 25, per_run: int = 10):
    start = position or 0
    end = min(start + per_run, upto)
    if start >= end:
        return
    yield pa.table({"n": pa.array(range(start, end), pa.int64())})
    yield Position(end, label=f"{end} numbers", more=end < upto)
```

위의 것은 `numbers.yaml`, 아래 것은 `code/numbers.py`로 저장해요. 계정도 서비스도
필요 없어요.

```sh
icebrewer python on
icebrewer verify numbers.yaml
icebrewer run numbers.yaml
icebrewer position numbers.yaml
icebrewer run numbers.yaml
```

- `python on`은 코드를 허용해요. 먼저 읽어 보세요. [켜기](python.ko.md#켜기)를 참고하세요.
- `verify`는 10행을 보여 주고 아무것도 쓰지 않아요.
- `run`은 25행을 적재해요. `more=True`면 같은 실행에서 함수를 다시 부르므로 세 번
  돌아요.
- `position`은 `25 numbers`를 보여 줘요.
- 두 번째 `run`은 새 것이 없다고 해요.

## 함수

함수 이름은 `collect`예요. 다음을 순서대로 yield해요.

1. 행이 담긴 `pyarrow` 테이블. 여러 개여도 돼요.
2. 그다음 `Position(value, label=None, more=False)`.

`position`은 마지막으로 저장된 실행이 yield한 값이고, 처음에는 `None`이에요.
매개변수 `position`이 없는 함수는 아무것도 기억하지 않아요. `Position`을 yield하지
않고 매번 다시 읽어요.

- `value`는 글자, 숫자, 참/거짓, 이것들의 목록이나 사전이며 4,096바이트까지예요.
  연결의 비밀값을 담으면 안 돼요.
- `label`은 사람이 보는 글이에요.
- `more=True`는 지금 한 번 더 부르라는 뜻이에요. 한 실행은 100번 또는 10분까지
  이어지고, 다른 작업이 차례를 기다리면 더 일찍 멈춰요.

위치는 행과 같은 테이블 커밋에 함께 저장돼요. 그래서 행과 위치가 어긋나지 않아요.

그 밖의 매개변수는 이래요.

- `connections`에 적은 이름의 매개변수는 그 비밀값을 받아요.
- `run_date`는 [기준일자](reference.ko.md#기준일자)를 받아요.
- 나머지 매개변수는 기본값이 있어야 해요. `settings`로 정하는 설정이에요.

```yaml
collect:
  orders:
    python: code/orders.py
    connections: [shop]
    settings: {per_run: 100}
    time_limit: 600
```

`time_limit`은 함수 한 번의 시간 제한(초)이에요. 안 적으면 600, 최대 86400이에요.

## 적재 방식

위치가 있으면 `append`, `upsert`, `replace_from`을 써요. `overwrite`,
`replace_date`, `create`는 행이 사라질 수 있어서 거절해요.

위치가 없으면 `upsert`, `overwrite`, `replace_date`, `create`를 써요. `append`는
실행할 때마다 같은 행이 또 쌓여서 거절해요.

조인처럼 행이 빠질 수 있는 변환도 거절해요.

화면에서는 테이블의 **적재 방식**에 **어떤 값부터 바꾸기**가 있어요. 기준 열을 고르고,
되돌아갈 수 있는 한도는 접힌 곳에서 적어요. 결과를 볼 때 코드가 `ReplaceFrom`을 보내면
결과에 알려 주고 **이 방식으로 설정**으로 바꿔요.

## 연결

비밀값은 작업 파일에 적지 않아요. `connections`에 이름을 적고 한 번 저장해요.

```sh
icebrewer connections add shop
```

종류는 `api`를 고르세요. 키가 든 주소 같은 비밀값 하나를 담아요. 환경 변수
`ICEBREWER_CONNECTION_SHOP`이 있으면 그것을 먼저 쓰므로 서버에서 편해요. 없으면
저장한 연결을 써요.

화면에서는 **연결**을 열고 **연결 추가**를 누른 뒤 주소를 붙여넣어요. 무슨 주소인지
알 수 없으면 화면이 물어보니 **API·코드**를 고르고, 이름을 적어 저장해요. 주소를
호출하지 않고, 저장한 값은 다시 보여주지 않아요. 수집 단계 패널의 **+ 연결 추가**는
작업을 벗어나지 않고 같은 일을 해요.

편집기에서 수집 단계를 고르면 패널에 지난 실행이 어디까지 읽었는지, 코드 파일, 만드는
테이블, 연결이 보여요.

![수집 단계를 고른 편집기: 기억한 위치, 코드 파일, 연결](media/collect-step-ko.png)

허용한 코드는 비밀값을 받아요. 허용하기 전에 읽어 보세요.

## 블록체인 노드

[examples/collect](../examples/collect) 폴더에는 내 컴퓨터에서 도는 가짜 노드가
있어서 계정 없이 해 볼 수 있어요. 폴더를 복사하고, 터미널 하나에서 실행해요.

```sh
python fake_services.py
```

`export` 네 줄이 나와요. 다른 터미널에서 같은 폴더로 가서 그 네 줄을 실행한 뒤
다음을 해요.

```sh
icebrewer python on
icebrewer verify bitcoin.yaml
icebrewer run bitcoin.yaml
icebrewer position bitcoin.yaml
icebrewer run bitcoin.yaml --from-start
```

```yaml
collect:
  chain:
    python: code/bitcoin.py
    tables: [blocks, txs]
    connections: [bitcoin_node]
    settings: {per_run: 10}
serve:
  btc.blocks: {from: chain.blocks, mode: replace_from, column: height, check: {unique: hash}}
  btc.txs: {from: chain.txs, mode: replace_from, column: height}
retry: {times: 3, wait: 30s}
```

`ethereum.yaml`은 열 이름만 `number`이고 같아요. 금액은 숫자 열에 담기에 너무 커서
글자로 저장해요.

### 체인이 바뀔 때

노드는 마지막 블록들을 바꿀 수 있어요. 예제는 읽은 블록의 해시를 기억해 두고, 노드에
아직 있는 마지막 블록을 찾은 뒤, 행을 보내기 전에 `ReplaceFrom(height)`를 한 번
yield해요.

```python
from icebrewer import Position, ReplaceFrom
```

`column`을 적은 `mode: replace_from`은 그 값부터의 행을 지우고 새 행을 써요. 열은
정수, 날짜, 시각이어야 해요. 모든 행은 그 값 이상이어야 해요.

`max_back`은 실수를 막아요. `ReplaceFrom`이 가장 새 값보다 이 폭을 넘게 아래면
거절하고 아무것도 저장하지 않아요. 숫자 열이면 정수이고 안 적으면 1000, 날짜나
시각 열이면 `7d`, `12h` 같은 시간이고 안 적으면 `7d`예요. `--from-start`에는
적용하지 않아요.

## 여러 테이블

`tables`를 적으면 함수는 테이블 이름에서 테이블로 가는 사전을 yield하고, 각 테이블은
`from: chain.blocks`처럼 적재해요. 모든 테이블과 위치는 커밋 한 번에 저장돼요. 다
바뀌거나 하나도 안 바뀌어요.

로컬 카탈로그는 이렇게 할 수 있어요. REST 카탈로그는 `transactions/commit`
엔드포인트가 있어야 해요. 없으면 코드를 실행하기 전에 거절해요. 어떤 카탈로그는
테이블을 만드는 권한도 필요해요.

수집 단계 두 개를 union으로 한 테이블에 합칠 수 있어요. 각자 위치를 따로 두고,
테이블은 함께 저장돼요.

## 작업이 바뀌었을 때

단계는 이름, 읽는 연결 주소, 테이블과 단계의 구성이 지난 실행과 같을 때만 스스로
위치부터 이어서 읽어요. 코드나 설정만 바뀌면 이어서 읽고 한 번 알려 줘요.

그 밖의 변경은 실행을 멈추고 물어요. 테이블을 넣거나 빼거나 다시 넣을 때, 단계를
새 이름이나 옛 이름으로 넣거나 이름을 바꾸거나 맞바꾸거나 합치거나 나눌 때예요.
바뀐 것은 작업 전체를 한 번에
묻고, 답은 두 가지예요.

```sh
icebrewer run bitcoin.yaml --new-tables from-start
icebrewer run bitcoin.yaml --new-tables from-now
```

`from-start`는 단계의 모든 테이블을 원본에서 새로 만들어요. 행이 두 번 쌓이지
않고, 원본이 더 이상 주지 않는 행은 없어져요. 밖에서 쓴 테이블이나 같은 실행을
담고 있지 않은 테이블에도 통해요. `upsert`에서 원본이 한 키에 여러 행을 주면
어느 것이 최신인지 알 수 없어 이렇게 만들 수 없어요. `from-now`를 쓰거나
`collect()`에서 키마다 한 행만 주세요.

`from-now`는 이어서 읽어요. 새 테이블이나 새 단계는 지금 위치부터 시작하고 그 전의
행은 없어요. 이름을 바꾼 단계라면 `--was 새이름=옛이름`도 적어야 옛 위치부터
이어 읽어요. 적지 않으면 새 단계로 봐요. `--was`는 이름 바꾸기에만
답해요.

답은 보여 준 것에만 통해요. 물은 뒤에 작업이 또 바뀌면 다시 물어요. 마지막 거부에
적힌 것을 쓰고, 그 테이블에 쓰는 실행이 있기 전까지만 통해요. `--shown s.e2,s.o2`로
직접 적을 수도 있어요.

## 실행이 강제 종료된 뒤

실행이 강제 종료돼도 저장된 것은 남아요. 다음 실행은 저장된 위치부터 이어 읽어요.
행이 두 번 쓰이지 않아요.

## 처음부터 다시 읽기

```sh
icebrewer run bitcoin.yaml --from-start
```

위치를 무시하고 함수는 `None`을 받아요. `replace_from`이나 `upsert`면 행이 오는 대로
테이블을 다시 써요. `append`면 모든 행이 또 쌓이므로 거절해요. 새 테이블에 적재하세요.
일부만 다시 읽으려면 테이블을 되돌린 뒤 `--from-start` 없이 실행해요.

단계가 읽는 대상이 바뀌면(다른 작업 파일, 단계 이름, 연결 주소의 호스트) 실행을
거절해요. 위치가 거기서도 맞다면 단계를 열고 **같은 곳이에요,
이어서 읽기**를 누르거나 `--same-source`로 한 번 실행해요.

## 제한

- `verify`는 저장된 위치에서 서비스를 한 번 부르고 1,000행에서 멈추며 아무것도 쓰지
  않아요.
- 수집 단계가 채우는 테이블은 최근 스냅샷 300개를 남겨요. `icebrewer rollback`은
  거기까지 돌아갈 수 있어요. 함께 저장한 테이블은 한 커밋으로 같이 되돌려요.
- 위치는 4,096바이트까지예요. 기억할 것이 많으면 `bitcoin.py`처럼 오래된 것은 적게
  남기세요.
- 체인이 예제가 남긴 해시보다 더 깊이 바뀌면 멈추고 알려 줘요. `--from-start`로 다시
  읽으세요.
- 수집 단계는 격리 환경이 아니에요. [켜기](python.ko.md#켜기)를 참고하세요.

작업을 정해진 시각에 스스로 돌리려면 [예약 실행](schedule.ko.md), Airflow를 쓰려면
[Airflow](airflow.ko.md)를 보세요.
