# 실행 알림

[English](notify.md)

작업 YAML의 최상위에 다음 설정을 넣어 주세요. YAML 1.2를 사용하므로
`on`은 문자열로 읽어요. 경고 없이 성공했을 때도 알림을 받으려면 목록에
`success`를 추가해 주세요.

```yaml
notify:
  on: [failure, warning]
  to: team_slack
```

## Slack 웹훅 만들기

1. [api.slack.com/apps](https://api.slack.com/apps)에서 새 앱 만들기를 시작해 주세요.
   **From scratch** 아래의 **Pick features**를 고르고 **Continue**를 누른 뒤,
   앱 이름을 정하고 워크스페이스를 선택해 주세요.
2. **Incoming Webhooks**를 켜 주세요.
3. **Add New Webhook to Workspace**를 누르고 채널을 고른 뒤 주소를 복사해 주세요.

이 주소는 비밀번호처럼 다뤄 주세요. 주소를 아는 사람은 누구나 그 채널에
메시지를 보낼 수 있어요. 자세한 과정은
[Slack의 수신 웹훅 안내](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/)에
있어요.

주소가 셸 기록에 남지 않도록 아래 한 줄만 먼저 실행한 뒤, 주소를 붙여 넣고
Enter를 눌러 주세요. 붙여 넣은 내용은 화면에 보이지 않아요.

```sh
read -rs ICEBREWER_WEBHOOK_TEAM_SLACK
```

그다음 환경 변수로 내보내고, 테스트 알림을 보낸 뒤 같은 셸에서 편집기를 열어 주세요.

```sh
export ICEBREWER_WEBHOOK_TEAM_SLACK
icebrewer notify test team_slack
icebrewer ui
```

macOS에서는 복사한 주소를 화면에 보이지 않게 바로 쓸 수도 있어요. 아래 명령을
먼저 입력하고 Enter를 누르지 않은 채로 주소를 복사한 뒤 Enter를 눌러 주세요.

```sh
ICEBREWER_WEBHOOK_TEAM_SLACK="$(pbpaste)" icebrewer notify test team_slack
```

이렇게 하면 환경 변수는 이 명령에만 설정돼요.

테스트 알림은 실제 Slack 채널에 도착했어요. 실행 알림은 로컬 대체 서버로 확인했어요.

## 설정과 전송 방식

CLI나 편집기 서버를 실행하는 환경에서 `ICEBREWER_WEBHOOK_TEAM_SLACK`에
웹훅 주소를 비공개로 설정해 주세요. 주소를 YAML이나 명령줄에 적지 마세요.
대상 이름에는 영문자, 숫자, 밑줄만 쓸 수 있고 숫자로 시작할 수 없어요.
이름을 대문자로 바꿔 `ICEBREWER_WEBHOOK_` 뒤에 붙이면 환경 변수 이름이 돼요.
HTTPS를 사용해 주세요. 로컬 테스트용 127.0.0.1과 ::1만 HTTP도 허용해요.
값의 앞뒤 공백과 줄바꿈은 무시해요.

테이블에 [열을 추가한](reference.ko.md#새-열) 실행은 경고예요. 메시지에 테이블과
열 이름이 나와요.

`icebrewer notify test team_slack`으로 테스트 알림을 보내 보세요.
Slack 수신 웹훅(hooks.slack.com, hooks.slack-gov.com)에는 일반 텍스트 블록을,
다른 곳에는 JSON을 보내요. 예를 들어 앞 작업에서 두 행을 적재하고
다음 작업에서 검사를 통과하지 못하면 다음과 같은 알림을 받아요.

`run --all`은 작업들이 지정한 알림 대상마다 한 번씩 보내요. 다른 작업이 멈췄거나 여러 작업이 실패했거나 `run --all`이 실패하면 작업 ID 목록 `failed`, `not_run`도 담아요.

```json
{"root_job":"raw","job":"summary","result":"failure","step":"verify","reason":"Duplicate values in the key id","rows_loaded":2,"tables_changed":true,"duration_seconds":1.23}
```

실행 순서대로 처음 만난 알림 설정을 전체 작업에 적용해요. 시작 작업에
설정하면 어디로 알림이 갈지 알기 쉬워요. 실패, 경고, 성공 순으로 결과 하나를
정하고 `on`에 있을 때만 기록을 저장한 뒤 한 번 알려 드려요. 미리보기에서는
보내지 않아요. 작업 파일에 오류가 있어 실행을 시작하지 못하면 아무것도
보내지 않아요. 작업 ID와 간단한 사유만 쓰고 행 값이나 오류 원문은 보내지 않아요. 사유에는 작업에 적은 파일 경로, 열, 연결 변수, 걸린 검사와 행 수처럼
확인할 곳이 들어가요. 실행 기록에도 같은 문장이 남아서 `logs`로 나중에 볼 수 있어요.
적재 행 수는 모든 테이블에 새로 반영된 입력 행을 합한 값이에요. 재실행으로
건너뛴 행은 빼고, 빈 테이블만 만든 경우에는 데이터가 바뀌지 않은 것으로 봐요.

알림 전송에 실패해도 실행 결과는 그대로이고 로그에 이유가 담긴 경고가 남아요.
`notify test`도 같은 이유를 알려 드려요. 주소는 어느 쪽에도 표시하지 않아요.
실행 기록을 저장한 뒤 전체 10초까지 기다리므로, 서비스가 느리거나 연결되지 않으면
명령이 그만큼 늦게 끝날 수 있어요. 연결하지 못했거나 서비스가 429 또는 5xx 상태로
응답했을 때만 한 번 더 시도해요. 응답이 없을 때는 메시지가 이미 전달됐을 수
있어서 다시 보내지 않아요. 5xx 응답 뒤에 다시 보내면 알림을 두 번 받을 수 있어요.
프로세스가 강제로 종료되면 알림을 보낼 수 없어요.
같은 작업을 다시 실행하거나 이력을 조회하거나 등록한 작업을 `icebrewer list`로 조회하면 게시 기록을 확인해요. 실행 기록이 남은 작업은 게시한 테이블이 있으면 `partial`, 없으면 `failed`로 표시해요. 복구 기록이 없는 실행은 `interrupted`로 표시해요. 새로 시작하면 행이 중복될 수 있으니 게시 여부가 불확실한 추가 적재 테이블을 먼저 확인하세요. 지난 알림을 다시 보내지는 않아요.

행이 있던 테이블을 행 없이 교체하는 적재는 `warning`이에요. 메시지에 테이블
이름, 있던 행 수, 되돌리는 `icebrewer rollback` 명령이 나오고 JSON에는
`emptied`에도 담겨요. 실행이 실패해도 여기에는 담겨요.

새 파일이 없어도 작업은 성공해요. 이 작업이 추가한 행은 0개이며 테이블은
그대로예요. 실행 조건을 충족한 다음 작업은 진행해요. 전체를 다시 계산하는
다음 작업에는 overwrite를 쓰거나, 시작 작업만 실행하려면 `--only`를 쓰세요.
건너뛴 작업의 알림 설정, 행 수, 경고는 반영하지 않아요.
