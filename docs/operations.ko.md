# 서버에서 실행하기

[English](operations.md) · [가이드](guide.ko.md) · [CLI와 YAML 참조](reference.ko.md)

서버에서 실행하는 방법을 한곳에 모았어요.
[예약 도구에서 부르기](#밤-작업-전체를-명령-하나로),
[git pull로 작업 배포하기](#git-pull로-배포하기),
[Python 코드 허용하기](#서버에서-python-단계-실행),
[SSH로 편집기 열기](#서버의-편집기),
[기록이 남는 곳](#기록이-남는-곳) 순서로 보면 돼요.

## 밤 작업 전체를 명령 하나로

```sh
icebrewer --root /data/shop run --all
```

등록한 작업을 모두 선행 작업부터 같은 실행 ID로 실행해요. 작업이 필요로 하는 것을 `after`에 적어 두면, 실패한 작업이 있어도 그 작업이 필요한 작업만 멈추고 종료 코드는 1이에요.
아침에 실패한 것을 고친 뒤 `icebrewer --root /data/shop run --all --resume`을 실행하세요. 실패한 실행의 출력에도 이 명령이 나와요. 실패했거나 실행하지 않은 작업만 실행해요.
자세한 내용은 [모든 작업 실행하기](guide.ko.md#모든-작업-실행하기)를 보세요.

`run JOB`은 여전히 작업 하나와 그 작업을 기다리는 작업들을 실행해요.

## 환경 파일

데스크톱 세션이 없는 서버에는 잠금이 풀린 비밀 저장소가 없어요.
[연결](connections.ko.md)과 [웹훅](notify.ko.md)은 환경 변수로 주세요. 작업을 돌리는
계정만 읽을 수 있는 파일(`chmod 600`)에 두세요. 예를 들면
`/etc/icebrewer/shop.env`예요.

```sh
ICEBREWER_CONNECTION_SHOP_DB='postgresql://reader:PASSWORD@db.internal:5432/shop'
ICEBREWER_WEBHOOK_TEAM='https://hooks.slack.com/services/...'
```

예약 도구는 짧은 `PATH`로, 다른 폴더에서 시작해요. `icebrewer`는 전체 경로로 적고
(`command -v icebrewer`로 볼 수 있어요) 프로젝트는 `--root`로 알려 주세요.

## cron

`/data/shop/scheduled.sh`:

```sh
#!/bin/sh
set -a
. /etc/icebrewer/shop.env
set +a
date
night=${1:-$(date +%F)}
[ $# -gt 0 ] && shift
exec /home/etl/.local/bin/icebrewer --root /data/shop run --all \
  --run-id "all-$night" "$@"
```

```text
0 3 * * * /bin/sh /data/shop/scheduled.sh >> /data/shop/scheduled.log 2>&1
```

실행 출력에는 날짜와 시각이 없어서 `date` 줄을 넣었어요.

새로 실행하면 실행 ID도 새로 생겨서, 실패한 `append` 작업을 다시 실행하면 이미 적재된
테이블에 한 번 더 들어가요. 그래서 스크립트는 하룻밤에 실행 ID를 하나씩 정해요.
실패하거나 강제로 종료된 밤은 그 밤의 날짜를 주고 다시 실행하세요.

```sh
sh /data/shop/scheduled.sh 2026-12-02
```

이 ID로 이미 적재한 테이블은 건너뛰고 나머지를 그 밤의 기준일자로 적재해요. 성공한 밤을 다시 실행하면 아무것도 적재하지 않아요.
`run --all --resume`은 가장 최근의 밤을 같은 방식으로 이어서 실행하고, 성공한 작업은 그대로 둬요.

- ID 하나는 한 번 받은 데이터에만 써요. 이미 적재한 ID로 새 데이터를 주면 종료 코드
  0으로 건너뛰니, 하루에 두 번째로 받은 데이터는 다른 ID로 실행하세요.
- 다시 실행하면 지금 있는 파일을 읽어요. 매일 같은 파일 이름을 덮어쓴다면 다음 파일이
  오기 전에 다시 실행하거나, [기준일자](guide.ko.md#기준일자)를 써서 파일 이름에 날짜를
  넣으세요.
- ID는 테이블 이력에서 찾아요. [테이블 관리](care.ko.md)는 ID를 남기니, 다른 도구로
  스냅샷을 만료시키지 마세요.

## 입력 파일 넘겨주기

모든 입력 파일은 작업이 읽는 폴더나 파일 이름 패턴 밖에서 쓰고 닫은 다음, 같은
파일시스템 안에서 이름을 바꿔 옮기세요. 아직 쓰는 중인 파일도 쓰기가 잠시 멈추면
완성된 것처럼 보여서 앞부분만 적재될 수 있어요.
[새 파일만 읽기](only-new.ko.md)뿐 아니라 모든 파일에 해당해요.

## launchd (macOS)

아래를 `~/Library/LaunchAgents/com.example.shop.plist`로 저장하고 그 파일을
`launchctl load`로 등록하세요. 위의 스크립트를 쓰니 스크립트 안의 경로도 맞춰 주세요.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.example.shop</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>/Users/etl/shop/scheduled.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/Users/etl/shop/scheduled.log</string>
  <key>StandardErrorPath</key><string>/Users/etl/shop/scheduled.log</string>
</dict>
</plist>
```

## systemd 타이머

cron 절의 스크립트를 그대로 불러서 여기서도 실행 ID가 정해져요.

`/etc/systemd/system/shop.service`:

```ini
[Unit]
Description=Nightly shop load

[Service]
Type=oneshot
User=etl
ExecStart=/bin/sh /data/shop/scheduled.sh
```

`/etc/systemd/system/shop.timer`:

```ini
[Unit]
Description=Nightly shop load

[Timer]
OnCalendar=*-*-* 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

`sudo systemctl enable --now shop.timer`로 켜고, 출력은
`journalctl -u shop.service`로 읽어요. `Persistent=true`는 3시에 기계가 꺼져 있었다면
켜진 뒤 한 번 실행해요. 그 실행은 시작한 날의 날짜를 쓰니 그 사이의 날은 따로
채워 주세요.

## Airflow

[Airflow](airflow.ko.md)는 작업의 DAG 파일을 출력해요. 직접 쓰려면 이렇게 해요.

Airflow가 태스크를 다시 돌려도 같은 날을 적재하도록 실행 날짜를 넘기세요.

```python
from airflow.providers.standard.operators.bash import BashOperator

BashOperator(
    task_id="shop",
    bash_command="icebrewer --root /data/shop run --all --run-id 'all-{{ ds }}' --date '{{ ds }}'",
)
```

`ds`는 Airflow 실행의 논리 날짜예요. 어느 날이 되는지는 타임테이블과 Airflow 버전에
따라 다르니, 첫 출력의 `Run date`가 원하는 날인지 확인해 주세요. 위의 환경 변수는
워커에 설정하세요.

## git pull로 배포하기

프로젝트의 작업 파일과 코드 파일은 평범한 파일이라서 서버가 Git 저장소에서 받아 올 수
있어요. 테이블, 등록한 작업, 실행 기록이 있는 `.icebrewer/`는 서버에 남기고 Git에는
넣지 마세요. 내 컴퓨터에서 Icebrewer가 만든 저장소는 `.gitignore`에 이미 적혀 있고,
`icebrewer changes send`로 올려요([변경 기록](changes.ko.md#github) 참고). 직접 만든
저장소라면 그 줄을 추가하고 평소처럼 push하세요.

입력 데이터와 연결 정보는 함께 오지 않아요. 파일은 [입력 파일 넘겨주기](#입력-파일-넘겨주기)대로
넘기고, [연결](#환경-파일)은 서버에서 설정하세요.

처음 한 번, 작업을 실행하는 계정으로 설정해요.

```sh
git clone git@github.com:name/project.git /data/shop
icebrewer --root /data/shop python on           # Python 단계가 있을 때만
icebrewer --root /data/shop apply /data/shop/shop_sales.yaml
```

`apply`는 작업을 등록해요. `run --all`은 등록한 작업을 실행해요. `apply`는 확인하려고
작업을 계산하니 연결을 먼저 설정하세요. 복제한 곳에서 `apply`는
[커밋을 만들지 않고](changes.ko.md#언제-남기나) `icebrewer-settings.json`을 그대로
두어서 `git pull`이 계속 돼요.

바뀐 내용을 배포할 때는 작업이 돌지 않는 시간에 받고, 바뀐 Python 코드를 허용하고, 바뀐
작업을 다시 적용해요.

```sh
git -C /data/shop pull --ff-only
icebrewer --root /data/shop python on
icebrewer --root /data/shop apply /data/shop/shop_sales.yaml
```

등록한 작업은 새 파일을 적용하기 전까지 등록한 내용대로 실행돼요.
`icebrewer --root /data/shop list`를 보면 파일이 바뀐 작업에 표시가 있어요. 코드 파일은
작업을 실행할 때 읽으니 받아 온 `.py` 파일은 허용하면 바로 적용돼요.

## 서버에서 Python 단계 실행

[Python 코드](python.md)는 실행하는 사람이 허용하기 전까지 꺼져 있고, `git pull`로
가져온 내용이 그곳에서 허용한 적 없는 것이면 다시 허용해야 해요. 그런 파일이 있는 작업은 아무것도 읽거나 쓰기 전에
파일 이름을 알려 주고 실패해요. 버튼을 누를 사람이 없는 서버에서는 두 가지 방법 중
하나를 고르세요.

작업을 실행하는 계정으로, 배포 단계에서 파일을 허용하기:

```sh
git -C /data/shop pull
icebrewer --root /data/shop python on     # 허용한 파일을 모두 출력해요
```

또는 직접 만든 이미지처럼, 배포된 그대로의 프로젝트 코드를 믿기. 작업을 실행하는
프로세스에 변수를 설정하세요. 스크립트나 유닛의 한 줄, 또는 태스크의 `env`예요.

```sh
ICEBREWER_PYTHON=trust icebrewer --root /data/shop run --all
```

그 프로세스에만, `--root`의 프로젝트에만 적용돼요. 명령줄만 읽고 편집기는 읽지
않아요. 저장되지 않고, 프로젝트 안의 어떤 것도 이 변수를 설정할 수 없어요. 실행
기록에는 `환경 설정으로 Python을 허용했어요.`라고 남아요. 설정하지 않으면 꺼져
있어요. 설정하면 프로젝트 파일을 바꿀 수 있는 사람은 그 계정으로 코드를 실행할 수
있어요.

`python on`의 선택은 `~/.config/icebrewer`나 `XDG_CONFIG_HOME` 아래에 저장돼요.
사용자에게 홈이 없거나 홈에 쓸 수 없는 컨테이너에서는 `XDG_CONFIG_HOME`을 계속
남는 폴더로 정하거나 변수를 사용하세요.

## 빠진 날 채우기

`--date`는 하루만 받아요. 오래된 날부터 하나씩 실행하고 처음 실패하면 멈추세요.

```sh
for day in 2026-12-01 2026-12-02 2026-12-03; do
  icebrewer --root /data/shop run --all --run-id "backfill-$day" --date "$day" || break
done
```

명령에 적는 작업에는 날짜를 뒤의 작업만 쓰더라도 `run_date`가 있어야 해요. `--all`에는 필요 없어요. `run_date`가 없는 작업도 날마다 한 번씩 실행돼요.

## 종료 코드

| 코드 | 뜻 |
| --- | --- |
| 0 | 실행한 작업이 모두 성공했어요. |
| 1 | 작업이 실패했거나 멈췄거나 `partial`로 끝났거나, `verify` 검사에 걸렸거나, 명령을 수행하지 못했어요. |
| 2 | 명령줄이 잘못됐어요. |
| 3 | `connections test`가 연결을 확인할 수 없었어요. API는 호출하지 않아요. |
| 4 | 실행을 [보류](guide.ko.md#보류한-실행)했어요. 아무것도 적재하지 않았어요. |
| 130, 143 | Ctrl+C나 `SIGTERM`으로 멈췄어요. |

## 기계가 읽는 출력

`--json`은 영어로 된 JSON 값 하나를 출력해요. 다음 버전에서 항목이 늘 수 있고,
해당하지 않는 항목은 빠져요.

`list --json`은 등록한 작업 목록을 출력해요.

| 항목 | 뜻 |
| --- | --- |
| `id`, `name` | 작업 ID와 표시 이름이에요. |
| `changed` | 파일이 등록한 정의와 달라요. |
| `next` | 이 작업을 기다리는 작업 중 이 작업을 실행하면 함께 실행되는 작업들이에요. |
| `run_date` | 실행 날짜가 있는 작업의 `date`, `days_ago`, `timezone`, 그리고 그 날짜를 앞서 적재한 기록 `previous`(없으면 null)예요. |
| `last` | 가장 최근 실행이에요. 항목은 `logs`와 같고, 없으면 null이에요. |

`logs JOB --json`은 실행을 최신순으로 출력해요. `logs JOB RUN_ID --json`은 그중
하나를 객체로 출력하고 `steps`와 `sources`를 더해요.

| 항목 | 뜻 |
| --- | --- |
| `job`, `run_id`, `started` | `started`는 UTC예요. |
| `status` | `running`, `success`, `partial`, `failed`, `interrupted`, `not_run` 중 하나예요. |
| `blocked_by` | `not_run`이면 실패한 작업의 `job`, `name`이에요. |
| `attempts` | 이어서 실행한 기록이면 앞선 시도의 `started`, `status`, `error`예요. |
| `duration` | 초예요. |
| `run_date` | 실행 날짜가 있는 작업이 적재한 날이에요. |
| `tables_loaded`, `tables_total` | 게시한 대상 수와 작업의 대상 수예요. |
| `memory` | `peak_bytes`, `limit_bytes`, `peak_step`이에요. |
| `resume` | `available`, 안 되면 `reason`이에요. |
| `interrupted` | 실행이 끝나기 전에 프로세스가 멈췄어요. |
| `steps` | 단계 ID별 `status`, `rows`, `duration`, `error`, `checks`예요. 대상에는 `table`, `committed`(적재 뒤 테이블의 행 수), `added`, `updated`, `deleted`가 있어요. |

`run --json`은 `run_id`, `status`, `steps`, `tables_loaded`, `tables_total`,
`memory`, `run_date`를 출력하고, 뒤이어 실행한 작업은 `downstream` 아래에 같은
모양으로 담아요. 실패하면 `error`와 함께 `resume`, `loaded_appends`,
`needs_reconciliation`(다시 시작하기 전에 확인할 테이블)을 출력해요.
`downstream_failed`는 실패한 뒤쪽 작업, `also_failed`는 함께 실패한 다른 작업, `not_run`은 실행하지 않은 작업,
`not_run_commands`는 이어서 실행으로 닿지 않는 작업의 명령이에요.

`run --all --json`은 `run_id`, `status`, `failed`, `not_run`, `not_started`, `jobs`를 출력해요. `jobs`는 작업 ID별 `status`(`success`, `failed`, `partial`, `not_run`, `already_done`, `ran_since`, `skipped`, `not_started`)와 `result`, `error`, `blocked_by`예요. 실패하면 `error`를 더하고 종료 코드는 1이에요.

작업마다 오늘 늘어난 행은 `logs JOB RUN_ID --json`의 `steps.*.added`로 볼 수 있어요.

## 실행할수록 디스크와 시간이 늘어요

테이블이 바뀌는 적재는 스냅샷을 하나 더하고, Icebrewer는 알아서 지우지 않아요.
[테이블 관리](care.ko.md)를 직접 실행하면 지워요. 밤에 cron으로
`icebrewer maintain --all --yes`를 돌릴 수 있어요. Apple M4 Max의 로컬 카탈로그에서 한 행짜리 테이블을 덮어쓰는 작업은 이랬어요.

| 실행 수 | 한 번에 걸린 시간 | `.icebrewer/` 크기 |
| ---: | ---: | ---: |
| 10 | 0.11초 | 8 MB |
| 100 | 0.19초 | 30 MB |
| 300 | 0.38초 | 130 MB |
| 500 | 1.16초 | 299 MB |

5분마다 도는 작업은 하루에 288번 실행돼요. 데이터에 필요한 만큼만 자주 돌리고,
디스크 여유 공간을 살피고, 작업 하나에 무엇을 담을지 정할 때 이 점을 생각해 주세요.

## 서버의 편집기

**이렇게 띄운 편집기는 누구인지 묻지 않고 `127.0.0.1`에서만 접속을 받아요.** 서버
자신을 뜻하는 주소라서 네트워크에서는 들어올 수 없지만, 서버의 모든 계정은 들어올 수
있어요. 들어온 사람은 편집기를 띄운 계정의 권한으로 데이터를 읽고 작업을 실행할 수
있어요. 모든 계정을 믿을 수 있는 서버에서만 이렇게 띄우세요.

여러 사람이 편집기 하나를 함께 쓰려면
[로그인](sign-in.ko.md#서버의-첫-비밀번호)을 켜고 앞에 HTTPS 프록시를 두세요.

내 컴퓨터에서 쓰려면 서버에서 편집기를 띄우고 SSH 터널을 열어요.

```sh
# 서버에서
icebrewer --root /data/shop ui --port 8765
# 내 컴퓨터에서
ssh -N -L 8765:127.0.0.1:8765 etl@server
```

그다음 내 컴퓨터에서 `http://127.0.0.1:8765/`를 여세요. 양쪽의 포트 번호를 같게 하고
`localhost` 말고 `127.0.0.1`이라고 적어야 해요. 다른 주소는 편집기가 거절해요. 다
썼으면 Ctrl+C로 편집기를 끄세요. 로그인을 켜지 않았다면 프록시 뒤에 두거나 포트를 밖에
열지 마세요.

편집기는 프로젝트의 파일을 바꿔요. `git pull`로 배포한다면 편집은 내 컴퓨터에서 하고
서버의 편집기는 확인하고 실행할 때 쓰세요. 서버에서 바뀐 파일이 있으면 다음 `git pull`이
멈출 수 있어요. Icebrewer가 만든 저장소라면 그 편집기에서 저장한 것은 서버가 만든
커밋으로도 기록되고, 그러면 `git pull --ff-only`가 멈춰요.

## 기록이 남는 곳

| 무엇 | 어디 |
| --- | --- |
| 실행의 상태, 행 수, 오류 | 프로젝트 폴더의 `.icebrewer/jobs.db` |
| 실행한 버전의 작업 파일 | `.icebrewer/versions/` |
| `rollback`으로 돌아가는 테이블 스냅샷 | 카탈로그. 로컬 카탈로그는 `.icebrewer/` |
| 작업 파일과 코드 파일의 변경 | 프로젝트 폴더의 Git 저장소. [변경 기록](changes.ko.md) 참고 |
| 예약 실행의 출력 | 예약 도구가 쓰는 곳 |

`.icebrewer/`는 Git에 없으니 따로 백업하세요. 편집기와 모든 작업을 멈춘 뒤 프로젝트 폴더
전체를 복사해요. 업그레이드는 [유지 관리](maintenance.ko.md)를, 옮기는 방법은
[프로젝트를 옮기거나 복사하거나 시험하기](guide.ko.md#프로젝트를-옮기거나-시험용으로-복사하기)를 보세요. 사본은 같은 경로에서만
동작해요.
