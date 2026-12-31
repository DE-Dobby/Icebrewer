# Icebrewer 명령과 YAML 문법

[사용 안내](guide.ko.md) · [영문 안내](guide.md) · [English reference](reference.md)

## 실패한 실행 이어서 실행하기

각 테이블은 검사를 통과하면 바로 게시돼요. 실패한 단계의 하위 단계만 차단돼요.
일부 테이블이 게시된 경우 상태는 `partial`이며 종료 코드는 0이 아니고 후속 작업은 시작하지 않아요.
실패한 단계를 고친 뒤 `icebrewer run daily --resume`을 실행하면 같은 실행 ID로 남은 테이블만 처리해요.
`--run-id`를 함께 지정하면 마지막으로 실패한 실행의 ID와 같아야 해요.

이어서 실행은 실패한 실행의 [기준일자](#기준일자)를 그대로 쓰고 다른 `--date`는 거절해요.

새 실행을 시작하거나 이미 게시한 테이블의 입력 정의를 바꾸면 이어서 실행할 수 없어요.
같은 작업 파일과 원본 폴더에서만 이어서 실행할 수 있어요. 프로젝트 안의 파일은 프로젝트 기준 상대 경로가 같아야 해요. 로컬 입력은 상대 경로와 파일 내용으로 확인해요. 프로젝트를 다른 곳에 마운트해도 이 검사는 그대로지만, 작업 등록과 Iceberg 메타데이터에는 절대 경로가 남아 있을 수 있어요. 이어서 실행할 때 같은 Iceberg 읽기나 원본 저장 요청은 처음 기록한 스냅샷을 사용해요. 첫 스냅샷이 없던 Iceberg 입력은 이어서 실행해도 빈 테이블로 읽어요. 입력 테이블을 삭제하고 같은 이름으로 다시 만들면 UUID가 달라져요. 스냅샷을 바꿔도 이어서 실행할 수 없으므로 이미 적재한 대상을 확인한 뒤 처음부터 실행하세요.

첫 실행에서는 각 단계가 따로 입력을 읽어요. 아직 적재하지 않은 테이블은 파일 경로, 구분자, 자료형을 고치거나 단계 이름을 바꾸고 SQL 같은 단계를 추가할 수 있어요. 파일 패턴을 단일 파일로 좁혀도 이미 읽은 파일이 하나라도 겹치면 원래 파일 목록 전체의 순서, 이름, 실제 경로와 내용을 다시 확인해요. 새 요청은 새 데이터를 읽을 수 있어요.

`sales/*/orders.csv`에서는 `sales`가 가리키는 실제 폴더를 확인해요.
`*/orders.csv`는 대소문자까지 그대로 비교해요. 패턴을 바꾸면 다른 입력을 읽을 수 있어요.
심볼릭 링크 뒤의 `..`는 링크가 가리키는 폴더의 상위 폴더예요. 파일 경로의 `~`는 그대로 읽어요.
폴더를 확인할 수 없으면 파일을 직접 다시 읽지 않아요.
`save_raw`로 저장한 뒤 원본 폴더를 옮겼어도 경로 표기와 설정이 같으면 기록한 원본 스냅샷으로 이어서 실행할 수 있어요.

데이터베이스 연결, 쿼리, 행 제한이 같으면 보관한 결과를 사용해요. Iceberg의 현재 버전과 지정한 스냅샷은 별도 요청이에요. 원본 저장 요청이 같으면 파일이나 데이터베이스를 다시 확인하지 않고 저장한 스냅샷을 사용해요. 저장된 원본 테이블을 직접 읽는 요청은 별개예요. 같은 요청의 결과가 서로 다르면 각 단계가 자기 결과를 쓰도록 기존 단계 이름을 유지하세요. 입력을 잃었다면 이미 게시된 테이블을 확인한 뒤 새로 시작하세요.

데이터베이스와 새 임베딩 결과는 프로젝트마다 `.icebrewer/resume` 아래에 4 GiB까지 보관해요.
이 한도는 `ICEBREWER_KEEP_BYTES`로 바꿔요. 공간이 부족해도 실행은 계속되지만 이어서 실행할 수 없어요.
성공한 실행은 보관한 결과를 지워요. 새로 실행하면 7일이 지난 것을 포함해 예전 결과를 정리해요.
롤백해도 실행 기록은 남아요. 롤백한 테이블을 다시 적재하려면 새로 실행하세요.

독립적인 단계는 동시에 실행돼요. `icebrewer run daily --parallel 1`로 한 번에 한 단계씩 실행할 수 있어요.
편집기에 저장한 동시 실행 수보다 명령줄 옵션이 우선해요. 기본값 `auto`는 CPU 수, 메모리 한도의
GiB 정수 부분, 4 중 가장 작은 값이며 최소 1이에요. 모든 단계가 메모리 한도를 공유해요.
조인과 유니온은 모든 입력을 기다려요. 마지막으로 사용하는 단계가 끝나면 입력을 해제해요.
메모리가 부족하면 동시 실행 수를 줄이고 병렬 처리 중 한도에 걸린 단계는 순차적으로 다시 시도해요.

## 명령줄

명령 앞에 `icebrewer`를 붙여요. 대괄호는 선택 인수예요.
`icebrewer --version`은 버전을, 명령 뒤의 `--help`는 도움말을 보여 줘요.
`--root DIR`로 프로젝트 폴더를 정하고(기본값은 현재 폴더), `--lang en`이나 `--lang ko`로
언어를 정하고, 데이터를 돌려주는 명령에는 `--json`을 써요. `run --json`, `logs --json`, `list --json`에는 건수만 담고 샘플 행, 예시 값, 겹친 키, Python 코드가 출력한 내용은 담지 않아서 로그에 남겨도 돼요. 다만 오류 문장에는 값이 나올 수 있어요. `verify --json`에는 샘플 행이 있어요. UI는 로컬 HTTP 서버를 띄워요.

`list`, `logs`, `history`, `export`, `delete`, `rollback`과 `connections test`,
`remove`는 프로젝트가 없는 폴더에서는 오류로 끝나고, 아무것도 만들지 않아요.

`--root`를 주지 않았고, YAML 파일이 자체 `.icebrewer`가 있는 폴더나 그 아래에
있는데 현재 폴더가 다르면 `run`, `verify`, `apply`, `ui`가 stderr에 경고해요.
두 폴더와 붙여야 할 `--root`를 알려 드리고, 명령은 전처럼 현재 폴더를 써서
계속돼요. cron 같은 타이머는 홈 폴더에서 시작하니 `--root`를 꼭 붙여 주세요.

시스템이나 브라우저 언어와 상관없이 영어가 기본값이에요. 명령줄은 `--lang`을
`ICEBREWER_LANG`보다 먼저 써요. 편집기와 작업 목록도 처음 방문할 때는 같은 순서예요.
그 뒤에는 브라우저에서 고른 언어를 1년 동안 우선해요.

| 명령 | 용도 |
| --- | --- |
| `init [--elt] [DIRECTORY]` | 가게 매출 예제를 만들어요. |
| `lineage TARGET [COLUMN]` | 실행하지 않고 열의 출처를 추적해요. |
| `notify test NAME` | 테스트 알림을 보내요. |
| `run [--memory MEMORY] [TARGET] [--all] [--stop-on-failure] [--date DATE] [--transform-only] [--resume] [--accept] [--from-start] [--same-source] [--new-tables {from-start,from-now}] [--was WAS] [--shown SHOWN] [--parallel PARALLEL] [--run-id RUN_ID] [--at AT] [--only] [--retry RETRY] [--from FIRST] [--to LAST] [--again] [--wait WAIT] [--skip-if-waiting]` | 파일이나 등록한 작업을 실행해요. |
| `verify [--memory MEMORY] TARGET [--date DATE] [--against AGAINST] [--key KEY] [--tolerance TOLERANCE] [--sample SAMPLE]` | 적재하지 않고 작업이나 파일을 미리 확인해요. |
| `search TABLE QUERY [--limit LIMIT] [--snapshot SNAPSHOT]` | Iceberg 벡터 테이블을 검색해요. |
| `ask TABLE QUESTION [--limit LIMIT]` | 벡터 테이블에서 질문에 답하고 출처를 보여 줘요. |
| `eval TABLE QUESTIONS [--top TOP] [--snapshot SNAPSHOT] [--against AGAINST]` | 검색이 맞는 문서를 찾는지 재요. |
| `reembed [--memory MEMORY] TABLE [--model {accurate,fast}] [--yes]` | 테이블의 벡터를 다른 모델로 다시 만들어요. `--yes`가 없으면 조각 수만 알려 줘요. |
| `mcp TABLES` | AI 도구에 표준 입출력으로 문서 검색을 제공해요. |
| `connections {list,add,test,remove} [NAME] [--stdin] [--yes]` | 연결을 조회, 추가, 테스트, 삭제해요. |
| `test-connection NAME` | 이름을 지정한 데이터베이스 연결을 확인해요. |
| `ui [--memory MEMORY] [FILE] [--publish-port PUBLISH_PORT] [--url URL] [--host HOST] [--no-sign-in] [--auth-config AUTH_CONFIG] [--trusted-proxy TRUSTED_PROXY] [--insecure-http] [--port PORT]` | 작업 목록을 열거나 YAML 파일을 편집해요. |
| `memory [CHOICE] [--jobs JOBS]` | 모든 작업이 함께 쓸 메모리를 보거나 골라요. |
| `python [{status,on,off}] [--interpreter {icebrewer,venv}]` | 이 프로젝트의 Python 코드를 이 컴퓨터에서 실행할지 보거나 정해요. |
| `apply [--memory MEMORY] FILE [--name NAME] [--date DATE]` | YAML 파일을 등록하거나 적용한 버전을 갱신해요. |
| `list` | 작업 목록과 최근 결과, 파일 변경 여부를 보여 줘요. 경로로 실행한 파일은 목록에 없고, .yaml을 뺀 파일 이름으로 logs를 실행하면 기록이 보여요. |
| `logs JOB [RUN_ID]` | 지난 실행이나 한 실행의 단계를 보여 줘요. |
| `delete JOB` | 테이블은 남기고 작업 등록을 해제해요. |
| `history TABLE` | 게시한 스냅샷을 보여 줘요. |
| `export [--memory MEMORY] TABLE FILE [--snapshot SNAPSHOT] [--overwrite] [--excel]` | 테이블 스냅샷을 파일로 내보내요. |
| `rollback TABLE SNAPSHOT [--dry-run] [--yes]` | 선택한 스냅샷으로 되돌려요. |
| `position TARGET` | 수집 단계마다 어디까지 읽었는지 보여 줘요. |
| `maintain [TABLE] [--all] [--yes] [--expire] [--compact] [--orphans] [--keep-days KEEP_DAYS] [--keep KEEP]` | 테이블 정리를 미리 보거나 해요: 오래된 스냅샷, 작은 파일, 쓰이지 않는 파일. |
| `changes {status,list,show,compare,restore,record,mode,remote,check,send,receive} VALUES [--title TITLE] [--yes] [--choose CHOOSE]` | 작업의 변경 기록을 보고, 비교하고, 되돌리고, Git으로 나눠요. |
| `schedule [{status,on,off,pause,resume,runs-on,run,tick}] [NAME] [--env-file ENV_FILE] [--print] [--one ONE] [--every]` | 이 컴퓨터에서 작업을 예약 실행해요. |
| `airflow [--job JOB] [--worker-root WORKER_ROOT] [--executable EXECUTABLE] [--queue QUEUE]` | 작업의 Airflow DAG 파일을 출력해요. |
| `users {list,reset-password,sign-out}` | 계정 목록, 비밀번호 새로 정하기, 로그아웃시키기. |
| `auth {show,password,off}` | 로그인 방식을 보거나 바꿔요. |
| `audit list` | 누가 무엇을 했는지 기록을 읽어요. |

`users`, `auth`, `audit list`의 옵션은 [로그인](sign-in.ko.md)에 있어요.

- [연결](connections.ko.md)은 `list`를 뺀 모든 동작에 이름이 필요해요. 비밀 값은
  `add NAME --stdin`으로 넣고, 자동화에서 삭제할 때는 `remove NAME --yes`로 확인해요.
- 컨테이너에서는 `ui --publish-port PORT`를 쓰기 전에 [편집기 공개](docker.ko.md)를 보세요. 기본 수신 주소는 loopback뿐이에요.
- `users`, `auth`, `audit`은 비밀번호를 묻지 않고 `--root` 프로젝트의 계정을 다뤄요. [서버에서 쓰는 명령](sign-in.ko.md#서버에서-쓰는-명령)을 보세요.
- [테이블 내보내기](export.ko.md)는 로컬 `.parquet`, `.csv`, `.csv.gz`, `.jsonl` 파일을 만들어요.
  이전 버전은 `history`의 스냅샷 ID로 내보내요. `--overwrite`는 있는 파일을 바꾸고
  `--excel`은 CSV에 UTF-8 BOM을 붙여요.
- `--memory`는 `auto`나 `8GB`, `512MB`, `1.5GiB`, `512MiB` 같은 양수 크기를 받아요.
  이번 실행이 쓸 몫이에요. `ICEBREWER_MEMORY`와 프로젝트에 저장한
  [한도](guide.ko.md#작업-하나나-프로젝트-하나의-한도)보다 우선해요.
- `memory light`, `normal`, `much`나 `6GB` 같은 크기와 `--jobs 2`로
  [이 컴퓨터의 작업이 함께 쓸 양](guide.ko.md#모든-작업이-함께-쓰는-메모리)을 골라요. 값을 빼면
  지금 고른 값을 보여 줘요.
- `run`은 [차례](guide.ko.md#차례-기다리기)가 올 때까지 기다려요. `--wait 30m`은 가장 오래
  기다릴 시간이에요(`s`, `m`, `h`). `--wait 0`은 기다리지 않아요. 그 안에 시작하지 못하면
  아무것도 바꾸지 않고 종료 코드 75로 끝나요. `--skip-if-waiting`은 같은 작업이 같은
  기준일자와 같은 옵션으로 이미 기다리고 있으면 종료 코드 0으로 끝나요([세는 기준](guide.ko.md#스케줄러와-함께-쓰기)). `--json`을 쓰면 둘 다 `{"started": false}`와
  이유를 출력해요.
- `TARGET`은 `.yaml`이나 `.yml`로 끝나는 YAML 경로 또는 등록한 작업 ID예요. 상대 YAML
  경로는 `--root`를 써도 현재 폴더에서 시작해요. `icebrewer --root sub init` 뒤에 상위
  폴더에서는 `icebrewer --root sub run sub/shop_sales.yaml`로 실행해요.
  `TABLE`은 `namespace.table`이에요. 대상 열 하나를 추적하려면 `namespace.table.column`을
  적어요. [열 리니지](lineage.ko.md)를 보세요.
- `init`은 기본으로 현재 폴더를 써요. 상대 폴더는 `--root` 아래에서 찾아요. 파일을
  덮어쓰지 않고 `shop_sales.yaml`과 `example/`의 예제 파일 셋을 만들어요.
  초기화한 폴더에서는 작업을 등록하기 전까지 `ui`가 이 예제를 열어요. 기본 포트는
  8765예요. 빈 포트를 쓰려면 `--port 0`을 지정해요.
- `apply`와 편집기의 **작업 저장**은 검사를 통과한 파일을 등록해요. 명령줄에서 YAML
  경로를 실행해도 등록은 바뀌지 않아요. 편집기의 실행은 작업 체인 전체가 성공해야
  기존 등록을 바꿔요. `run --only`는 후속 작업을 건너뛰어요. `run --all`은 등록한 작업을 모두 실행하고, `run --all --resume`은 그 실행에서 끝내지 못한 것만 실행해요. [모든 작업 실행하기](guide.ko.md#모든-작업-실행하기)를 보세요. 실행 ID는 같은 입력을
  재시도할 때만 다시 쓰세요. 롤백에는 `history`의 스냅샷 ID를 써요.
  작업은 프로젝트 안의 경로로 구분해요. 같은 카탈로그를 쓰는 두 프로젝트에 이름이 같은
  작업 파일이 있으면 실행 ID를 서로 다르게 지정하세요. 예를 들어 앞에 프로젝트 이름을 붙여요.
- `--date YYYY-MM-DD`는 그 명령에서 작업의 [기준일자](#기준일자)를 대신해요.
  `run_date`가 없는 작업은 거절해요.
- `--from D1 --to D2`는 [기간의 날마다 실행해요](guide.ko.md#여러-날-실행하기). `--again`은
  이미 성공한 날도 다시 실행해요. `--retry N`은 이번 실행을
  [저절로 다시 시도할](guide.ko.md#저절로-다시-시도하기) 횟수예요.
- `verify`는 검사에 실패하면 상태 1로 끝나요. `--sample`은 원본마다 읽는 행 수를
  제한해요. `--against`에는 기준 파일이나 등록한 ID를 적어요. `--key`는 쉼표로 구분한
  이름을 받아요. `--tolerance`는 [비교](guide.ko.md#적재-전-변경-사항-비교)의 float 절대 허용
  오차예요.
- `run --from-start`는 처음부터 다시 읽고, `--same-source`는 수집 대상이 바뀐 것을 한 번
  받아들여요. `--at`은 `2026-12-29T03:00:00+00:00`처럼 실행이 적재할 날짜를 정하는
  시각이에요. [수집](collect.ko.md#처음부터-다시-읽기)을 보세요.
- `run JOB --accept`는 보류한 실행의 데이터를 보류한 그대로 한 번 적재해요.
  실행을 언제 보류할지는 작업의 `hold:`로 정해요. [가이드](guide.ko.md#보류한-실행)를 보세요.
- `rollback`: 마지막으로 함께 저장한 테이블도 같이 되돌려요(지금 작업 파일 내용과 상관없어요). 그 뒤로 이 테이블 없이 저장한 테이블은 그대로 두고, 그중 하나가 추가되기 전 시점은 거절해요. 무엇이 빠지고 남는지, 다른 작업의 어떤 적재가 빠지는지 먼저 알려 주고 터미널에서는 물어봐요. `--dry-run`은 바꾸지 않고, `--yes`는 묻지 않아요.
- `position`은 파일이나 등록한 작업을 받아요.
- `schedule`은 예약을 보여 줘요. `pause`와 `resume`은 작업, `all` 항목을 뜻하는 `all`, 모든 항목인 `--every`를
  받아요. `on`은
  `--env-file`과 `--print`, `tick`은 `--one`을 받아요. [예약 실행](schedule.ko.md)을 보세요.
- `airflow`는 DAG 파일을 출력해요. [Airflow](airflow.ko.md)를 보세요.
- 설정과 선택 의존성은 [데이터베이스 원본](database.ko.md), [알림](notify.ko.md),
  [벡터 검색](vectors.ko.md)을 보세요.

## YAML

[Python 단계](python.ko.md): `python: code/x.py`, `from`, `settings`, `time_limit`, `icebrewer python [status|on|off]`.

- 구역 `collect`, `transform`, `serve`, `version`, `name`, `after`, `notify`, `run_date`, `retry`, `hold`.
- CSV 옵션 `delimiter`, `encoding`, `header`, `types`.
- `header`에는 `true`, `false` 또는 [열 이름 목록](formats.ko.md#머리글-위에-제목이-있는-파일)을 써요.
- 변환 `dedupe`, `embed`, `filter`, `group_by`, `join`, `python`, `split`, `sql`, `union`.
- 적재 방식 `append`, `create`, `overwrite`, `upsert`, `replace_date`, `replace_from`.
- 검사 `unique`, `min_rows`, `not_null`, `values`, `range`, `exists_in`, `search`.
- `search: {questions: questions.csv, top: 3, min: 3}`는 질문 목록 중 `min`개 이상이
  `top`위 안에서 맞는 문서를 찾지 못하면 적재를 멈춰요. [검색 재기](vectors.ko.md#검색-재기)를
  보세요.
- 단계에서 `columns`나 `skip`으로 [열을 바꿀](#열을-바꾸는-변환-단계) 수 있어요.

```yaml
version: 1
name: Paid orders
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: amount > 0
serve:
  sales.orders:
    from: paid
    mode: upsert
    key: id
    check:
      unique: id
      min_rows: 2
```

지원하는 버전은 정수 `1`뿐이고 기본값이에요. `name`은 작업 이름, `title`은 단계 이름이에요.
원본과 변환에는 `[a-z_][a-z_0-9]*` 형식의 고유한 ID를 붙여요. 앞서 실행할 작업 ID는
`after`에 적어요. `notify`에는 `to`와 이벤트 목록 `on`을 적어요. 입력 한도는
[보안 안내](../SECURITY.md)를 보세요.

### Collect

`python`이 있는 단계는 `collect` 함수에서 행을 받아요. [Python으로 수집하기](collect.ko.md)를
보세요. 키는 `python`(프로젝트 안의 `.py` 파일), `tables`(돌려주는 테이블 이름. 그러면
`from: step.table`), `connections`(받을 비밀값의 이름), `settings`(나머지 매개변수의 값),
`time_limit`(초, 1~86400, 안 적으면 600), `title`이에요.

```yaml
collect:
  chain:
    python: code/bitcoin.py
    tables: [blocks, txs]
    connections: [bitcoin_node]
    settings: {per_run: 10}
serve:
  btc.blocks: {from: chain.blocks, mode: replace_from, column: height}
  btc.txs: {from: chain.txs, mode: replace_from, column: height}
```

비밀값은 `ICEBREWER_CONNECTION_<NAME>`에서, 없으면 종류가 `api`인 저장한 연결에서 와요.

YAML 파일 기준의 상대 경로를 적거나, `path`, CSV 옵션, 선택 항목
[`only_new`](only-new.ko.md)를 담은 매핑을 적어요. [형식](formats.ko.md)을 보세요.
파일, 문서, 데이터베이스 원본에는 `save_raw: raw.orders`를 쓸 수 있어요. 다른 원본이
가진 호환되는 테이블을 바꾸려면 그 실행에만 `only_new: false`와 함께
`overwrite_raw: true`를 지정하고 끝나면 `overwrite_raw`를 지우세요. 변환은 게시한 테이블
전체를 읽어요(`read: all`). `init --elt`로 예제를 만들고
`run shop_sales.yaml --transform-only`로 저장한 스냅샷을 사용해요.
추가, 재시도, 덮어쓰기는 [ETL과 ELT](elt.ko.md)를 보세요.
Iceberg에는 `table`과 선택 항목 `snapshot`을 써요. 데이터베이스 원본에는 `connection`과
`table`이나 `query` 중 하나가 필요하고 `row_limit`은 선택이에요.
`table`을 쓰면 `date_column`으로 [기준일자](#기준일자)만 읽어요.

### Transform

단계마다 작업 하나를 골라요. `filter`(조건), `dedupe`(열이나 목록), `split`(크기와 선택
항목 `overlap`, [`cite`](vectors.ko.md#조각이-어디에서-왔는지)), `embed`(열)는 `from`에 입력 ID를 적어요. `split`은 문장을 500자까지, 크기가 더
크면 그 길이까지 자르지 않고, 더 긴 문장은 잘라요. `sql`에는 관계 이름으로 쓸 ID
하나나 목록을 적어요. `group_by`에는 묶는 식과, 이름에 SQL 식을 대응시킨 `metrics`를
적어요. 전체 합계는 빈 문자열로 둬요.

[`union`과 `join`](combine.ko.md)은 입력 목록을 바로 적어요.
`missing: null`은 union에서 없는 열을 채워요. join에는 `by`가 필요하고 `how`는
`inner`(기본값), `left`, `right`, `full`을 받아요.

### 열을 바꾸는 변환 단계

`columns`가 있는 단계는 입력 하나의 열을 바꾸고 행 수는 바꾸지 않아요.

```yaml
collect:
  orders: orders.csv
transform:
  tidy:
    from: orders
    columns:
      order_id: {from: id}
      amount: {type: "decimal(18,2)"}
      net: {sql: amount - fee, type: "decimal(18,2)"}
    skip: [memo]
```

`from`과 함께 `columns`나 `skip`, 또는 둘 다 적어요. `columns`에는 달라지는 것만
적으며 `skip`이 있으면 비워 둘 수 있어요. 열에는 `from`과 `type` 중 하나나 둘을
적거나, `sql`과 선택 사항인 `type`을 적어요. `from`과 `sql`은 함께 쓸 수 없어요.
열은 들어온 순서를 유지하고, 새 열은 적은 순서대로 뒤에 붙고, 적지 않은 열은 그대로
지나가요. 없는 이름은 오류예요. 바꾼 이름이나 새 열의 이름이 대소문자만 다른 경우를
포함해 다른 열과 겹쳐도 오류예요. 처음부터 대소문자만 다른 열은 그대로 지나가요.
`type`의 형식과 엄격한 변환 규칙은 [대상 열](#열과-테이블-옵션)과 같아요.
CSV 열을 `string`으로 바꾸면 앞 단계가 그 열로 계산하지 않고 같은 데이터를 읽는 다른 단계가(작성 중인
단계 포함) 없을 때 `1.50` 같은 표기를 유지해요. 그렇지 않으면 `collect`의 `types`로 지정하세요.

`sql`은 들어온 열로 행마다 계산하는 식 하나예요. 필요한 이름은 `"Order ID"`처럼
따옴표로 감싸세요. 집계, 윈도 함수, 하위 쿼리, `unnest`, `random()`, `uuid()`는 쓸 수
없어요. [범위 검사](#로컬-sql과-프로젝트-경로)가 적용돼요. `date_trunc` 결과처럼
나노초 시각은 값이 바뀌지 않으면 마이크로초로 저장해요.

DataFusion은 `date_trunc`를 1677년부터 2262년까지만 다루는 나노초로 계산해요.
`filter`, `group_by`, 열 `sql`에서는 `9999-12-31`처럼 범위를 벗어난 날짜와 UTC 또는
시간대 없는 시각도 `day`, `week`, `month`, `quarter`, `year`로 자를 수 있어요. 범위
때문에 실패한 단계는 날짜 계산으로 다시 실행하며 작성한 텍스트는 바뀌지 않아요. 이때
날짜의 결과는 마이크로초 시각이에요. `sql` 단계나 시각을 범위 밖의 상수와 비교하는 것
처럼 계산할 수 없는 경우에는 그 값을 알려 주고 멈춰요.

### 조인할 열, 최신 행, 그룹 이름

조인에는 두 번째 입력에서 가져올 열을 `take`로 적을 수 있어요. 적지 않으면 모두
가져오고 `take: []`는 아무것도 가져오지 않아요. 조인 키는 적지 마세요. 열 순서는 입력
순서를 따르고, 양쪽에 있는 이름은 [union과 join 규칙](combine.ko.md)대로 바꿔요.

`dedupe`에는 열 하나 또는 목록을 적으며 NULL 키는 서로 같다고 봐요. `keep`이 없으면
키마다 아무 행 하나가 남아요. `keep: {latest: updated_at}`이나
`keep: {oldest: updated_at}`은 값이 가장 크거나 작은 행을 남겨요. NULL은 어떤 값에도
지고 NaN은 모든 숫자보다 커요. 여러 행이 같으면 나머지 값으로 정하므로 스레드 수나
입력 순서가 달라도 같은 행이 남고, 미리보기와 실행이 동점인 키의 수를 알려 줘요.
남은 행은 들어온 순서를 유지해요. `keep`은 메모리에서 키를 정렬하므로
[메모리 한도](guide.ko.md#메모리-한도)에 포함돼요.

`group_by`는 전처럼 SQL 텍스트로 적거나
`{판매 월: "date_trunc('month', sold_at)"}`처럼 출력 이름과 식의 매핑으로 적어요.
지표와 그룹 이름은 빈 텍스트와 제어 문자를 빼면 무엇이든 쓸 수 있고, 같은 이름을 두 번
쓸 수 없어요.

### Serve

테이블 이름을 키로 쓰고 `from`과 `mode`를 적어요. append는 행을 더하고, create는 새
테이블이어야 하고, overwrite는 내용을 바꿔요. `replace_date`는 `date_column`을 받아
[기준일자](#기준일자)의 행만 바꿔요. 여러 새 파일에 같은 키가 있으면
[SQL로 최신 버전을 고르세요](upsert.ko.md). [upsert](upsert.ko.md)는 `key`(열 하나나 목록)를
쓰고, 묶음을 통째로 바꿀 때는 `replace_by`를, 입력에서 사라진 행을 지울 때는
[`remove_missing`](upsert.ko.md#없어진-행-지우기)을 적어요. [품질 규칙](guide.ko.md#행-수와-검사)은
`check` 아래에 적어요. 준비한 결과가 통과해야 게시해요. 어느 행에도 값이 없는 열은 어떤
타입으로 들어오든 테이블 열의 타입을 따라요. `required`와 키 검사는 그대로 해요. 새
테이블은 그 타입을 알 수 없으니 `types`나 `columns`를 지정하거나 그 열을 빼 주세요.

`replace_from`은 Python 수집 단계 뒤에서만 써요. `column`(정수, 날짜, 시각 열)을 받아
`ReplaceFrom` 값부터의 행을 지워요. `max_back`은 가장 새 값보다 너무 아래인 값을
거절해요. 정수이거나 `7d`, `12h` 같은 시간이고, 안 적으면 1000 또는 `7d`예요.
[체인이 바뀔 때](collect.ko.md#체인이-바뀔-때)를 보세요.

### 새 열

기본값은 입력에 테이블에 없는 열이 있으면 적재를 멈추는 것이에요. 적재 대상에
`new_columns: add`를 적으면 멈추지 않고 열을 추가해요.

```yaml
collect:
  orders: orders.csv
serve:
  shop.orders:
    from: orders
    mode: append          # upsert, overwrite, replace_date도 돼요
    new_columns: add      # stop(기본값) 또는 add
```

새 열과 행은 한 번의 커밋으로 게시해요. 그래서 검사에 걸리거나 중간에 멈춘
실행은 둘 다 남기지 않아요. 전에 넣은 행은 새 열이 비어 있어요. `upsert`는
입력에 없는 행이, `replace_date`는 다른 날짜의 행이 비어 있어요. 값이 하나도
없는 열은 아직 타입을 알 수 없어서 값이 들어온 뒤에 추가해요. 값이 더 넓은
타입이 필요하면 같은 설정으로 `int`를 `long`으로, `float`를 `double`로 넓혀요.
그 밖의 타입은 바꾸지 않고, 열을 지우거나 이름을 바꾸지 않아요. struct나 list
안의 새 필드는 추가하지 않아요.

다음과 같으면 아무것도 바꾸지 않고 멈춰요.

- 테이블의 열이 없어지고 새 열이 생긴 경우. 이름이 바뀐 것처럼 보여요.
- 새 이름이 다른 이름과 대소문자나 앞뒤 공백만 다른 경우.
- 숫자, 날짜, 참/거짓 열에 글자가 들어온 경우.

열을 지우는 방법은 없고, **롤백해도 열은 없어지지 않아요.** 행만 예전으로
돌아가고 열은 빈 채로 남아요. 헤더의 오타도 그대로 열이 되니 먼저 미리 보기로
확인하세요. 미리 보기는 새 열의 이름과 타입, 비게 될 행 수를 알려 줘요. 열을
추가한 실행은 [알림](notify.ko.md)에 경고로 나가고, `run --json`의
`added_columns`에 열 이름이 담겨요.

`save_raw` 테이블과, `only_new`나 파일 패턴으로 읽는 소스의 파일들은 그 소스를
받는 모든 테이블이 `add`일 때 같은 선택을 따라요. 그러면 나중 파일에 새 열이
있어도 돼요. `only_new`는 이미 적재한 파일에 있던 열이 없는 파일은 여전히
거절해요.

### 열과 테이블 옵션

적재 대상에는 `columns`, `skip`, `table`도 적을 수 있어요. 셋 다 선택 항목이에요.

```yaml
collect:
  daily: orders.csv
serve:
  shop.daily_orders:
    from: daily
    mode: upsert
    key: order_id
    columns:
      amount: {from: amt, type: "decimal(18,2)"}
      order_id: {required: true}
    skip: [memo]
    table:
      partition: [day(order_date)]
      sort: [order_id, amount desc]
      compression: zstd
```

`columns`에는 들어오는 열과 다른 것만 적어요. 키는 테이블의 열 이름이에요.
`from`은 들어오는 열 이름이고 생략하면 같은 이름이에요. `type`은 들어오는 타입,
`required`는 false가 기본값이에요. 적지 않은 열은 그대로 지나가고 `skip`에 적은
열은 넣지 않아요. 없는 이름, 중복 이름, 대소문자만 다른 이름은 오류예요.
`key`, `replace_by`, `partition`, `sort`에는 테이블의 열 이름을 써요. `check`에는
계속 들어오는 열 이름을 써요. 뺀 열을 검사하면 새로 들어오는 행만 봐요.

타입은 `boolean`, `int`, `long`, `float`, `double`, `decimal(p,s)`, `date`,
`timestamp`, `timestamptz`, `time`, `string`, `binary`예요. 변환하면서 값을 NULL로 바꾸거나
반올림하거나 자르거나 넘치게 두지 않아요. 문자열은 평범한 숫자, `true`/`false`,
ISO 형식의 날짜나 시각이어야 해요. `timestamptz`로 바꿀 문자열에는 `Z`나 오프셋이
있어야 하고 `timestamp`로 바꿀 문자열에는 없어야 해요. float는 가장 짧은 십진
표기를 거쳐 decimal이 돼요. 오류에는 열, 타입, 값 하나를 보여 주고 실행 기록과
알림에는 오류 종류만 남겨요. `remove_missing`이 멈춘 경우만 예외로, 실행
기록에 없어질 항목의 이름을 다섯 개까지 남겨요. 시간대가 있는 열은 `timestamptz`로 적재해요.
시각은 그대로이고 시간대 이름은 남지 않아요. `required: true`는 필수 열을 만들고, NULL이 있으면 게시하기 전에
적재를 멈춰요.

이미 있는 테이블은 열, 타입, 필수 여부를 그대로 써요. `type`이 다르면 오류이고
테이블 구조는 바꾸지 않아요.

`columns`, `skip`, `table` 중 하나를 쓰는 대상은 `type`을 생략해도 값을 테이블의
타입으로 바꿔요. 바꾸는 규칙은 똑같이 엄격해요. 모든 열을 건너뛰면 오류예요.
어느 대상이든 `int`, `long`, `float`, `double`, `decimal` 열은 값이 바뀌지 않으면
이 가운데 어떤 숫자든 받고, `timestamp` 열은 날짜를 받아요. 그래서 정수만 있는 날의
파일도 `double` 열에 적재돼요. 정확히 담을 수 없는 값이 있으면 게시하기 전에 적재를
멈춰요.

`table`은 테이블을 만들 때만 적용돼요. 설정이 다른 기존 테이블은 그대로 두고
미리 보기와 실행에서 알려 줘요.

- `partition`에는 열, `year(c)`, `month(c)`, `day(c)`, `hour(c)`를 열마다 한 번
  적어요. `float`, `double`, `binary` 열은 값 그대로는 파티션으로 쓸 수 없어요.
  `timestamptz`는 UTC 기준, `timestamp`는 적힌 시각 기준으로 나눠요. 한 번의
  적재가 파티션 500개를 넘게 쓰면 알려 줘요.
- `sort`에는 `열` 또는 `열 desc`를 적어요. 새로 쓰는 모든 파일 안의 행을 이 순서로
  저장해요. NULL은 오름차순이면 처음, 내림차순이면 마지막이에요. NaN은 모든
  숫자보다 크고 -0은 0보다 작아요. 다른 도구가 정렬 순서를 정한 테이블도 정렬해서
  써요. 단, 순서에 변환 함수나 중첩 열이 있으면 정렬하지 않아요.
- `compression`은 `zstd`(기본값), `snappy`, `gzip`, `lz4`, `none` 중 하나예요.

모든 작업은 이 키를 쓰든 안 쓰든 새 테이블과 첫 스냅샷을 한 번의 커밋으로
만들어요. 첫 적재가 실패하면 테이블이 남지 않으니 옵션을 고쳐 다시 실행할 수
있어요. 빈 네임스페이스는 남을 수 있어요. 테이블 생성 준비(`stage-create`)를
지원하지 않는 REST 카탈로그에서는 테이블을 먼저 만들고 적재해요. 이 경우 첫
적재가 실패하면 빈 테이블이 남고, 나중에 추가한 옵션은 그 테이블에 적용되지
않아요. 정렬은 쓸 행을 복사하므로
[메모리 한도](guide.ko.md#메모리-한도)에 포함돼요.

## 기준일자

```yaml
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
transform:
  day:
    from: orders
    sql: SELECT * FROM orders WHERE order_date = $run_date
serve:
  shop.daily:
    from: day
    mode: replace_date
    date_column: order_date
```

`days_ago`는 0~366의 정수이고 꼭 적어야 해요. `timezone`은 IANA 이름이고 생략하면 UTC예요.
실행은 시작할 때 날짜를 정해요. `--date`가 있으면 그 날짜, 없으면 그 시간대의 오늘에서
`days_ago`를 뺀 날짜예요. `run`, `verify`, `apply`에서 `--date YYYY-MM-DD`를 쓸 수 있고,
`run_date`가 없는 작업은 거절해요.

파일 경로에는 `{run_date}`와 `{run_date:%Y%m%d}`를 써요. `$run_date`는 `filter`, `sql`,
`group_by`, `metrics`, 열의 `sql`, 날짜 열의 `values`와 `range` 검사, 데이터베이스 `query`에서 날짜 값이에요. 따옴표와 주석
안의 글자는 바꾸지 않아요. `table`을 지정한 데이터베이스 입력에는 `date_column`을 쓸 수
있어요. [데이터베이스 원본](database.ko.md#기준일자)도 보세요.

`replace_date`는 그날의 행을 한 번의 커밋으로 교체해요. 들어온 행이 없거나, 다른 날짜나
날짜가 없는 행이 있거나, 열이 없거나 날짜·시각 타입이 아니면 거절해요.
[사용 안내](guide.ko.md#기준일자)를 참고하세요.

## 예약 파일

`icebrewer-schedule.yaml`은 작업 파일 옆에 둬요. [예약 실행](schedule.ko.md)을 보세요.

- `timezone`: IANA 이름. `every`가 아닌 시각에는 필요해요.
- `all`: 등록한 모든 작업의 시각.
- `jobs`: 작업 이름마다 시각.
- `maintain`: 테이블 정리의 시각. `keep_days`(1 이상, 안 적으면 30)를 더할 수 있어요.
- `runs_on`: [Airflow](airflow.ko.md)가 실행하면 `airflow`. 이 컴퓨터가 실행하면
  적지 않아요.
- 시각은 `every`(`1m`~`24h`), `daily`(`"HH:MM"`), `weekdays`(`"HH:MM"`), `cron`(다섯 칸)
  중 정확히 하나예요.

컴퓨터가 따로 두는 것은 파일 밖에 있어요. 스위치는 `~/.config/icebrewer/schedule.json`,
상태와 로그는 `.icebrewer/`에 있어요.

## 로컬 SQL과 프로젝트 경로

텍스트 키는 `id = '1'`처럼 비교하세요. 표기가 달라도 같은 값으로 다루려는 경우에만 `CAST(id AS BIGINT)`를 쓰세요. SQL 원문은 그대로 DataFusion에 전달해요. 자동 형식 변환 전후의 실행 계획을 비교해서 비교식, 조인, `IN`, `BETWEEN`, `CASE`, `NULLIF`, 집합 연산에서 텍스트와 숫자 사이의 자동 변환을 검사해요. 직접 쓴 형식 변환은 반올림과 오류까지 DataFusion 규칙을 따라요. 변환에 실패하면 NULL을 받고 싶을 때는 `TRY_CAST`를 쓰세요.

열의 최솟값, 최댓값, 입력 행 수로 정수와 십진수의 `SUM`(그룹, 윈도, `DISTINCT` 포함)과 정수의 덧셈, 뺄셈, 곱셈, 부호 바꾸기의 범위를 어림해요. `CASE`, `COALESCE`, `NULLIF`, `GREATEST`, `LEAST`, `ABS`, `TRY_CAST`를 거친 값도 따라가요. 범위를 넘는 십진수 덧셈, 뺄셈, 곱셈은 DataFusion이 직접 거부해요. 어림한 범위가 너무 넓으면 행을 정확하게 더해 보고, 그럴 수 없으면 실제로는 안전한 쿼리도 멈출 수 있어요. 큰 정수는 `SUM(CAST(amount AS DECIMAL(38,0)))`처럼 더하세요. 큰 십진수는 열의 소수 자릿수 `s`를 그대로 둔 `DECIMAL(38,s)`로 더하고, 그보다 크면 `SUM(CAST(amount AS DOUBLE))`로 근삿값을 구하세요.

십진수를 정수나 다른 십진수로 나누면 나뉘는 수의 소수 자릿수에 넷을 더한 만큼(최대 38)을 남기고, 그 아래는 반올림하지 않고 버려요. `decimal(10,2)` 열의 12.34를 100000으로 나누면 `0.000123`이에요. 정수는 소수 자릿수가 없어서 100을 십진수 1.001로 나누면 `99.9000`이에요. SQL에 `1.001`처럼 소수점을 찍어 쓴 수는 float이라서 결과도 float이에요.

검사가 읽을 수 없는 식은 그대로 실행되며 범위를 넘을 수 있어요. 비트 이동(`<<`)은 넘치는 비트를 버리고, `SUM((SELECT MAX(v) FROM a))`처럼 `SUM()` 안에 직접 쓴 하위 쿼리는 검사하지 않아요. 복잡한 별칭, 배열과 구조체 접근, 복잡한 윈도 함수, 행 확장도 검사를 벗어날 수 있어요. DataFusion 56은 일부 하위 쿼리와 집계 계획을 일부만 보여 줘서 그 안의 자동 변환을 놓칠 수 있어요. 부동소수점 연산과 평균은 근삿값일 수 있고, 부호 있는 정수와 부호 없는 정수를 섞은 계산 일부는 DataFusion이 부동소수점으로 해요. 외부 데이터베이스에서 실행하는 SQL은 검사하지 않아요.

파일 패턴은 프로젝트 폴더 안에서만 적용하고 폴더 이름은 그대로 써요. 네임스페이스와 테이블 이름은 A-Z, a-z 또는 `_`로 시작하고 그 뒤에는 문자, 숫자, `_`를 써요. 각각 UTF-8 255바이트까지 쓸 수 있어요.
