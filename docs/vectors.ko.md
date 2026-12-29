# 문서 검색

[English](vectors.md)

Icebrewer는 문서를 몇 문장씩의 조각으로 잘라, 조각마다 뜻을 나타내는 벡터를
붙여 Iceberg 테이블에 적재해요. 검색하면 질문에 가장 잘 맞는 조각과 그 조각의
출처를 돌려줘요. 명령줄, Python, AI 도구에서 검색할 수 있어요. 모델은 이
컴퓨터에서 실행되고, 테이블을 만들거나 검색하려고 글을 어디에도 보내지 않아요.

## 화면에서 시작하기

**문서 검색 만들기**는 작업이 하나도 없을 때 `icebrewer ui`의 첫 화면에 있고,
그래프 아래 막대의 **•••**로 여는 변환 목록에서 **문서 및 검색** 맨 앞에도 있어요. 폴더와 테이블 이름을 고르면
종류별 문서 수와 빼는 파일이 보여요. 하위 폴더의 파일은 읽지 않아요.
**만들기**를 누르면 폴더의 모든 문서를 읽는 단계 하나, 500자로 나누고 한 문장을
겹치며 `cite`를 켠 글 나누기, 벡터로 바꾸기, `document_id`로 바꾸고 문서가 20%
넘게 사라지면 멈추는 키로 갱신 테이블이 만들어져요. 실행 취소 한 번으로 모두
되돌려요.

첫 단계의 경로는 `docs/*.{md,markdown,txt,pdf,docx,pptx}`예요. 이 확장자 가운데
하나면 읽고(대문자도 돼요), Word가 열린 문서 옆에 두는 `~$` 파일은 빼요. 그래서
어떤 종류가 없어지거나 새로 생겨도 파일이 하나 빠지거나 느는 것과 같아요.
문서가 하나도 남지 않으면 실행이 멈춰요. 이렇게 함께 적는 건 문서 확장자만
되고 S3에서는 안 돼요.

글 나누기 단계는 조각을 카드로 보여 주고 위치와 글자 수를 함께 적어요. 앞
조각과 겹치는 글은 흐려요. 문서 하나만 골라 보거나 테이블로 볼 수 있어요.
카드는 500개까지 보여요.

테이블의 **검색해 보기** 탭에 있는 **AI 도구에서 쓰기**는
[아래](#ai-도구-연결하기)의 명령이나 설정을 이 컴퓨터의 경로로 보여 줘요.

## 테이블 만들기

```sh
uv tool install "icebrewer[vectors,pdf]"
```

PDF 파일이 없으면 `icebrewer[vectors]`로 충분해요. UTF-8 마크다운 파일이 든
`docs` 폴더(하위 폴더도 괜찮아요) 옆에 다음 내용을 `help.yaml`로 저장하세요.

```yaml
collect:
  docs: docs/**/*.md
transform:
  pieces: {from: docs, split: 500, overlap: 1, cite: true}
  vectors: {from: pieces, embed: text}
serve:
  help.documents:
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: 20%
```

```sh
icebrewer verify help.yaml
icebrewer run help.yaml
icebrewer search help.documents "언제까지 반품할 수 있나요?"
```

처음 실행하면 모델(약 590 MB, [모델](#모델) 참고)을 내려받아요. 테이블은 이 폴더의 `.icebrewer`에
있으니 검색도 여기서 하거나 `--root`로 이 폴더를 알려 주세요.

패턴에 맞는 파일만 읽어요. 텍스트 파일과 PDF도 넣으려면 `collect`를 바꾸고
`docs` 단계를 더하세요. 패턴마다 맞는 파일이 있어야 하니 없는 종류는 빼세요.

```yaml
collect:
  notes: docs/**/*.md
  texts: docs/**/*.txt
  papers: docs/**/*.pdf
transform:
  docs: {union: [notes, texts, papers]}
  pieces: {from: docs, split: 500, overlap: 1, cite: true}
  vectors: {from: pieces, embed: text}
```

* `.md`, `.markdown`, `.txt`, `.pdf`, `.docx`, `.pptx` 파일 하나가 문서 하나예요. 테이블의 `path`
  열이 문서의 이름이에요. `help.yaml`이 있는 폴더에서 본 경로예요(예:
  `docs/returns.md`). 그 폴더 밖의 파일은 전체 경로를 그대로 써요.
* PDF의 글은 PDFium으로 읽어요. 이미지만 있는 PDF는 OCR이 없어서 실패해요.
* Split은 문단과 한국어·영어 문장 끝에서 잘라요. `split: 500`은 목표 글자
  수예요. 문장은 500자까지, `split`이 더 크면 그 길이까지 자르지 않아요. 긴 표나
  코드 블록처럼 더 긴 문장은 줄 끝에서, 안 되면 공백에서, 그것도 안 되면 낱말
  안에서 잘라요. 아주 긴 공백이 아니면 조각은 그보다 길지 않아요. `overlap`은
  앞 조각에서 되풀이하는 문장 수이고, 빼면 0이에요. 조각이 너무 길어지면 덜
  되풀이해요. 약어를 문장 끝으로 볼 수 있어요.
* null, 빈 값, 문자열이 아닌 값은 행 번호와 함께 단계를 멈춰요. 모델이 읽지
  못하는 긴 글(1,024토큰 초과, `model: fast`는 512토큰 초과)도 그래요. 메시지는 `path`로 문서를, 없으면 행을
  알려 줘요. `split`을 500 이하로 지정하거나 Split을 추가하세요. 여러 토큰으로
  세는 `㎢` 같은 기호가 많으면 `split`을 더 작게 해야 할 수 있어요.

테이블의 행도 쓸 수 있어요. 짧은 글은 `split` 없이 `collect`에
`reviews: {table: shop.reviews}`, `transform`에
`vectors: {from: reviews, embed: body}`를 적어요. 글 열과 `embed`가 만드는
`vector`, `vector_model`, `vector_revision`, `vector_dimension`, `vector_column`
열은 그대로 두세요.

## Word, PowerPoint와 파일의 일부 읽기

`.docx`와 `.pptx` 파일도 문서예요. 따로 설치할 것은 없어요. Word의 제목은
마크다운 제목이 되고, 목록 표시는 남고, 표는 행 순서대로 읽어요. 글 상자는 그
문단 뒤에 오고, 변경 내용 추적은 모두 적용한 글을 읽어요. 메모는 빼고 각주는
끝에 붙여요. PowerPoint는 슬라이드 순서대로 제목을 먼저 읽고, 표와 묶인
도형도 읽어요. 숨긴 슬라이드는 빼고 발표자 노트는 요청할 때만 읽어요. 차트와
그림은 읽지 않아요. 예전 `.doc`, `.ppt` 형식과 암호가 걸린 파일은 읽지 않아요.

collect 단계의 `parts`에 적지 않은 파일은 전체를 읽어요. 화면에서 고르면
편집기가 이렇게 적어요.

```yaml
collect:
  docs:
    path: docs/*
    parts:
      docs/terms.docx: {blocks: ["약관 > 3. 해지"]}
      docs/guide.pdf: {box: [0, 0.1, 1, 0.9]}
      docs/deck.pptx: {slides: {"256": {without: ["4"]}}, notes: true}
      docs/faq.md: {parts: [{heading: "자주 묻는 질문 > 배송"}]}
```

* **PDF**: `box`는 쪽의 왼쪽 위에서 잰 비율 `[왼쪽, 위, 오른쪽, 아래]`이고
  모든 쪽에 적용해요. `pages: {"12": [네모, ...]}`는 한 쪽의 네모를 정하고,
  `[]`는 그 쪽을 빼요. 한 줄은 가운데가 어디에 있는지에 따라 통째로 읽거나
  빼요.
* **Word**: `blocks`에 읽을 것을 적어요. 제목을 고르면 그 아래 글도 읽어요.
  블록의 이름은 제목 경로와 첫 글자들이라 다른 곳을 고쳐도 유지돼요.
* **PowerPoint**: `slides`에 읽을 슬라이드를 파일이 가진 고유 번호로 적고, 뺄
  글 상자를 적어요. `notes: true`면 노트도 읽어요.
* **마크다운과 텍스트**: `parts`에 제목이나, 앞(`before`)뒤(`after`) 몇 글자를
  붙인 글 조각을 적어요.

고른 부분이나 파일이 없어지면 실행을 멈추고 이름을 알려 주며, 테이블은 그대로
남아요. `only_new`를 쓰면 적재한 파일의 선택을 바꾼 것은 바뀐 파일로 봐요.

## 읽을 부분 고르기

편집 화면에서 파일 단계를 선택해요. **읽을 부분**에서 파일을 고르고 필요한 곳을
표시해요. 고르지 않은 파일은 전체를 읽어요. 아래에 나오는 글이 프로그램이 실제로
읽는 글이에요.

- PDF: 네모를 그리면 모든 쪽에 적용돼요. 한 쪽에만 따로 그릴 수도 있어요. 키보드로는
  **네모 넣기**를 누른 다음 화살표로 옮기고, Shift와 화살표로 크기를 바꾸고, Delete로
  지워요.
- 워드: 제목, 문단, 표를 골라요. 제목을 고르면 그 아래 글도 함께 골라져요. 문서의
  모양이 아니라 글만 보여 줘요.
- 파워포인트: 슬라이드를 고르고, 필요 없는 글 상자를 빼고, 발표자 노트를 읽을지
  정해요.
- 마크다운과 텍스트: 글을 선택해서 추가해요. 마크다운은 제목으로도 고를 수 있어요.

고른 부분이 파일에서 없어지면 실행이 멈추고 테이블은 그대로 남아요. 파일 단계에서
없어진 부분의 이름과 다시 고르기 버튼을 보여 줘요.

## 최신으로 유지하기

파일을 바꾸고 작업을 다시 실행하세요. 테이블에 이미 있는 글은 벡터를 그대로
쓰므로 새 글만 시간이 걸려요. `verify`는 벡터를 만들지 않고 새 글이 몇 개인지
보여 줘요. 이때 벡터는 비어 있어서, 벡터를 읽는 검사나 SQL은 실행 결과와 다를
수 있어요.

`replace_by: document_id`를 쓰면 문서의 새 조각이 옛 조각 전체를 대신해요.
그러니 문서는 통째로 보내세요. 문서 하나가 같은 `document_id`를 가진 여러 행으로
올 수도 있어요(예: 쪽이나 메시지마다 한 행). 행이 들어온 순서대로 읽어요.
`mode: append`는 옛 조각을 남겨서 같은 글이 두 번 검색될 수 있어요.

테이블 하나에는 한 모델의 벡터만 담아요. 모델이나 차원이 다르면 새 테이블을
쓰세요.

## 검색

```sh
icebrewer search help.documents "언제까지 반품할 수 있나요?" --limit 5
```

편집기에서는 대상을 선택하고 **검색해 보기**를 누르세요.

검색은 조각의 순위를 두 번 매기고 두 순위를 합쳐요.

1. 뜻: 조각의 벡터가 질문의 벡터에 얼마나 가까운가.
2. 낱말: 질문의 낱말이 있는 조각의 BM25 점수.

그래서 이름이나 코드는 글자로 찾고, 문서와 다른 말로 물은 질문은 뜻으로
찾아요. 대소문자와 전각 문자는 구별하지 않아요. 한국어, 일본어, 중국어,
태국어처럼 조사를 붙여 쓰거나 띄어 쓰지 않는 글은 이웃한 두 글자를 모두 낱말로
쳐요. 그래서 `환불`로 `환불은`을 찾아요. 그 밖의 글은 온전한 낱말만 쳐요.
`ship`은 `shipping`을 찾지 않아요. 이 프로젝트의 문서 18개에 한국어 질문 99개를
던졌을 때, 문서에 답이 있는 79개에서 맞는 문서가 1위 / 3위 안 / 5위 안에 든
횟수는 뜻만 볼 때 47 / 64 / 70번, 둘을 합쳤을 때 58 / 68 / 72번이었어요.

결과마다 출처를 먼저 보여 주고 본문을 보여 줘요. `--json`을 붙이면 `distance`
(작을수록 가까워요), `text`, `path`, `piece_id`, `places`를 가진 객체의 목록이
나와요.
테이블에 `heading`, `page` 열이 있으면 함께 나와요. 목록은 합친 순위의
순서라서 거리가 차례대로 커지지 않을 수 있어요. `--snapshot ID`는 이전
스냅샷을 검색해요. 스냅샷 목록은 `icebrewer history help.documents`로 봐요.

`places`는 그 조각을 왜 찾았는지 알려 줘요. `{"meaning": 1, "words": 2}`처럼 두
순위 각각에서 테이블의 모든 조각 중 몇 위였는지예요. 질문의 낱말이 하나도 없는
조각은 `words`가 `null`이에요. 출처 줄에는 `뜻 1위 · 낱말 2위`로 보이고,
편집기에서는 결과마다 보여요.

검색은 답을 쓰지 않고, 문서에 답이 없는지도 가려내지 못해요. 가장 가까운 조각을
언제나 돌려줘요.

`icebrewer[vectors]`를 설치한 Python에서는 이렇게 해요.

```python
import icebrewer

found = icebrewer.search(
    "help.documents", "언제까지 반품할 수 있나요?", limit=5, root="."
)
for piece in found:
    print(piece["path"], piece["text"])
```

`--json`과 같은 목록이에요. `root`는 프로젝트 폴더이고 빼면 현재 폴더예요.
카탈로그는 명령줄과 같은 방식으로 골라요. 실패하면 같은 문장을 담은
`ValueError`가 나요. 여러 스레드에서 동시에 검색해도 돼요.

## 답 받기

검색은 조각을 찾아요. AI를 연결하면 그 조각으로 답까지 써 줘요. 연결하지
않으면 지금과 같고, 글은 이 컴퓨터 밖으로 나가지 않아요.

OpenAI 형식으로 말하는 주소면 돼요.

| AI | 주소 |
| --- | --- |
| Ollama, 이 컴퓨터 | `http://localhost:11434/v1` |
| LM Studio, 이 컴퓨터 | `http://localhost:1234/v1` |
| OpenAI | `https://api.openai.com/v1` |
| Claude | `https://api.anthropic.com/v1` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` |

다른 컴퓨터에 둔 내 모델 서버처럼, 어떤 호스트와 포트든 직접 적을 수 있고
키는 없어도 돼요. 이 컴퓨터의 주소는 `http`를 써도 돼요. `https`가 없는 다른
컴퓨터에는 연결에 `"tls": false`를 넣어요(또는 `ICEBREWER_AI_TLS=off`).
그러면 질문, 찾은 글, 키가 암호화되지 않은 채로 가요. OpenAI, Claude,
Gemini에는 이렇게 묻지 않아요. 쓰지 않던 모델은 첫 답에 1분 넘게 걸릴 수
있어요. 키는 다른 연결의 비밀번호와 같은 곳에
보관해요. 프로젝트마다 AI 하나를 써요. 마지막에 추가한 AI예요.

```sh
printf '%s\n\n' '{"kind":"ai","endpoint":"http://localhost:11434/v1","model":"모델이름"}' |
  icebrewer connections add ai --stdin
icebrewer ask help.documents "언제까지 반품할 수 있나요?"
```

입력의 둘째 줄이 키예요. 키가 없는 AI는 비워요. 저장하지 않고 쓰려면
`ICEBREWER_AI_URL`, `ICEBREWER_AI_MODEL`, 필요하면 `ICEBREWER_AI_KEY`를
설정해요.

답과 함께 답이 가리키는 출처를 번호로 보여 줘요. `--limit`은 AI에 보내는 조각
수예요. `--json`은 `answer`, `found`, `used`, `pieces`, `read`, `model`을 줘요.
조각에 답이 없으면 `found`가 false예요.

편집기는 답의 굵은 글씨, 코드, 목록을 그 모양대로 보여 주고, 링크는 글자만
보여 줘요. 명령줄은 일반 텍스트로 출력해요. `--json`의 답은 AI가 쓴 그대로예요.

같은 질문에 되도록 같은 답이 나오게 AI에 temperature 0을 요청해요. OpenAI,
Claude, Gemini에는 요청하지 않고, 이 항목을 거절하는 서버에는 빼고 다시 물어요.
질문이 한국어나 영어면 어느 언어인지 질문 뒤에 적어 보내요.

### 작은 컨텍스트

그래픽 메모리가 적은 컴퓨터의 Ollama는 4096토큰만 읽고, 더 긴 요청은 아무 말
없이 앞부분을 잘라요. 규칙부터 잘려요. 그래서 OpenAI, Claude, Gemini가 아닌
서버에는 찾은 조각을 순서대로, 글이 5,000자를 넘지 않는 만큼만 보내요. 편집기와
`ask`가 몇 개를 읽었는지 알려 줘요(`--json`의 `read`). Ollama의 공간을 늘리려면
`OLLAMA_CONTEXT_LENGTH=8192 ollama serve`처럼 `OLLAMA_CONTEXT_LENGTH`를
설정하세요. 메모리를 더 써요. 5,000자 한도는 그대로이므로, 글자당 토큰이 많은
언어라서 답을 쓸 공간이 모자라면 컨텍스트를 늘리세요.

편집기의 **검색해 보기**에는 **답까지 보기** / **글만 찾기** 전환이 있어요.
처음 **답까지 보기**를 누르면 AI를 고르게 해요. 조각이 먼저 보이고 그 위에
답이 나와요. **멈추기**로 그만둘 수 있고, 답의 번호를 누르면 출처로 가요.

질문과 찾은 조각이 AI로 가요. 이 컴퓨터 밖의 서비스라면 글이 밖으로 나가요.
답은 틀릴 수 있으니 출처와 맞춰 보세요. 작은 모델일수록 더 자주 틀려요. 이 문서들에 질문 99개를 던졌을 때, 파라미터
80억 개 모델은 답이 없는 20개를 모두 없다고 했고 나머지 79개 중 3분의 2쯤을
맞혔어요. 30억 개 모델은 절반도 못 맞혔고 답 6개를 지어냈어요. 그만큼 작은
모델은 쓸 만하지 않아요.

## 조각이 어디에서 왔는지

Split에 `cite: true`를 쓰면 열 두 개가 더해져요. 조각과 조각 ID는 그대로예요.

* `heading`은 조각 위에 있는 마크다운 제목의 경로예요(예: `Guide > Install >
  Docker`). 조각에서 제목이 아닌 첫 줄을 기준으로 해요. `#`부터 `######`까지의
  제목과 `===`나 `---`로 밑줄 친 제목을 세고, 코드 블록이나 머리말(front matter)
  안의 줄은 세지 않아요. 건너뛴 수준은 경로에서 빠지고, `#` 제목이 또 나오면
  앞의 것을 대신해요. 링크, 강조, 코드 표시는 빼요. 첫 제목 앞이거나 마크다운이
  아닌 파일이면 비어 있어요.
* `page`는 조각이 시작하는 PDF 쪽이나 슬라이드 번호예요(1부터). 다른 파일은 비어 있어요.
  Split이 PDF를 다시 읽으므로, 파일이 없어졌거나 다르게 읽힐 때, 또는 Split 앞
  단계가 글이나 `path` 열을 바꿨을 때도 비어 있어요.

이미 있는 테이블에는 새 열이 생기지 않아요. 새 테이블에 적재하세요. 벡터를 다시
만들지 않고 가져오려면 한 번만 옛 테이블을 새 열 없이 `serve`에 남기고, 그 뒤에
작업에서 지우세요.

```yaml
serve:
  help.documents:          # 옛 테이블, 이번 실행에만
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    skip: [heading, page]
  help.cited:              # 새 테이블
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: 20%
```

## 없어진 문서

`remove_missing`을 쓰면 폴더가 기준이 돼요. 실행이 끝나면 입력에 없는 문서는
테이블에도 없어요. 파일 이름을 바꾸면 한 문서가 지워지고 새 문서가 생겨요. 이
옵션이 없으면 조각은 남아요.

비율은 안전장치예요. `20%`이면 문서의 5분의 1보다 많이 지우게 될 실행은 멈추고
아무것도 바꾸지 않아요. 그래서 드라이브 연결이 끊기거나 패턴이 잘못돼도
테이블이 비지 않아요. 정말 지워야 하면 비율을 높이거나 `remove_missing: true`를
한 번만 쓰세요. 정확한 한도는 [upsert](upsert.ko.md#없어진-행-지우기)에 있어요.
지운 문서는 테이블의 **이전 스냅샷에 남아 있고**, Icebrewer는 스냅샷을 지우지
않아요.

## 읽지 못하는 문서

손상되었거나 스캔한 PDF가 하나만 있어도 작업이 멈춰요. 그런 문서는 빼고 나머지를
넣으려면 문서를 읽는 단계에 이렇게 쓰세요.

```yaml
collect:
  docs:
    path: docs/*
    unreadable: skip
```

기본값은 `stop`이에요. `skip`은 문서 하나의 문제만 넘겨요. 손상된 PDF, 글이 없거나
암호가 걸린 PDF, UTF-8이 아닌 글, 빈 문서, 읽을 권한이 없는 파일이에요. 폴더를
볼 수 없거나, 읽는 동안 파일이 바뀌거나, `icebrewer[pdf]`가 없거나, 메모리 한도에
닿거나, 읽을 수 있는 문서가 하나도 없으면 여전히 멈춰요. `only_new`나 `save_raw`와는
함께 쓸 수 없어요.

테이블에 있던 그 문서의 내용은 그대로 남고, `remove_missing`도 있는 문서로 봐요.
테이블을 새로 쓰는 적재는 그 내용이 사라지므로, 아무것도 쓰기 전에 멈추고 알려 줘요.

`replace_by`를 쓰고 행에 `path`가 있는 적재는 어느 문서가 들어갔는지도 알려 줘요.
`run`과 `verify`는 개수와 못 읽은 문서를 하나씩 보여 줘요. `--json`에서는 단계에
`documents`가 있어요. 개수 `total`, `new`, `changed`, `same`, `removed`,
`unreadable`과, `name`, `state`, `pieces`, `reason`을 담은 `list`(최대 500개)예요.
못 읽은 문서의 `pieces`는 테이블에 남은 조각 수예요. `verify`는 실행하면 어떻게
될지를 알려 줘요.

편집기는 실행하거나 미리 본 뒤에 테이블 단계에서 같은 내용을 보여 줘요. 개수를
누르면 그 문서만 볼 수 있어요. 파일을 읽는 단계에는 `unreadable: skip`을 켜는
스위치가 있고, 새로 추가한 단계에서는 켜져 있어요.

## 검색 재기

검색이 좋은지는 숫자로 알 수 있어요. 질문이 맞는 문서를 몇 번 찾는지예요.
`help.yaml` 옆의 `questions.csv`에 `question`, `document` 두 열로 적으세요.
엑셀에서는 **CSV UTF-8**로 저장하세요. 문서는 검색 결과에 보이는 `path` 그대로
적어요. 같은 질문을 여러 행에 적으면 그중 어느 문서를 찾아도 맞아요.

처음 `help.yaml`만 있는 빈 폴더에서 다음을 실행해 보세요.

```sh
mkdir docs
echo "주문한 상품은 14일 안에 반품할 수 있어요." > docs/returns.md
echo "배송은 영업일 기준 이틀이 걸려요." > docs/delivery.md
echo "비밀번호는 설정 화면에서 바꿔요." > docs/password.md
cat > questions.csv <<'END'
question,document
언제까지 반품할 수 있나요?,docs/returns.md
택배는 언제 오나요?,docs/delivery.md
비밀번호를 잊었어요,docs/password.md
END
icebrewer run help.yaml
icebrewer eval help.documents questions.csv
```

`eval`은 질문 중 몇 개가 문서를 1위로 찾았는지, 몇 개가 3위 안에서 찾았는지
(3은 `--top`으로 바꿔요) 보여 주고, 못 찾은 질문마다 대신 찾은 문서를 적어요.
`--json`에는 모든 질문이 들어 있어요. 숫자가 어떻든 종료 코드는 0이에요.
순위는 **조각**의 순위이고 `icebrewer search`와 순서가 같아요. 한 문서의 조각 세
개가 앞을 차지하면 다른 문서는 3위 안에 없어요.

바꾼 결과를 보려면 현재 스냅샷을 이전 것과 비교하세요. `--snapshot ID`는 현재가
아닌 스냅샷을 재요.

```sh
icebrewer eval help.documents questions.csv --against SNAPSHOT_ID
```

두 숫자와 함께 나아진 질문과 나빠진 질문을 보여 줘요.

### 검색이 나빠지는 적재 막기

질문 목록을 테이블의 검사로 넣으세요.

```yaml
serve:
  help.documents:
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    check:
      search: {questions: questions.csv, top: 3, min: 3}
```

`min`은 `top`위 안에서 문서를 찾아야 하는 질문 수예요. `top`을 빼면 3이에요. 파일
경로는 작업 파일이 있는 폴더 기준이에요. 검사는 적재한 뒤의 모습이 될 테이블을
읽어요. 실패하면 아무것도 게시하지 않고, 메시지에 실패한 질문 몇 개를 적어요.
실행 ID를 붙인 `icebrewer logs help --json`에는 100개까지 있어요.

`verify`와 **작업 저장**은 벡터를 만들지 않아서 파일, 열, `min`이 질문 수
이하인지만 확인해요. 목록을 고친 뒤 `run help --resume`을 하면 새 목록을 쓰고
벡터를 다시 만들지 않아요. 바뀐 목록으로 이미 적재한 다른 테이블이 있으면 새로
실행하세요.

### 질문 열 개로 시작하기

1. 사람들이 실제로 묻는 질문 열 개를 문서의 말이 아니라 그 사람들의 말로
   적으세요. 여러 문서에 걸치게 하세요.
2. `eval`을 실행하고 못 찾은 질문마다 가려 보세요. 목록이 틀렸는지, 글이
   없는지, 검색이 못 찾는지.
3. `min`은 지금 찾은 수보다 하나나 둘 낮게 잡으세요. 질문이 이렇게 적으면 그
   정도 차이는 우연이에요.
4. 누군가 답을 못 찾을 때마다 질문을 더하고, 숫자가 계속 높으면 `min`을
   올리세요.

이름을 바꾸거나 지운 문서는 못 찾은 것으로 치고, `eval`이 테이블에 그런 문서가
없다고 알려 줘요. `questions.csv`를 고치세요.

### 정답 저장하기

편집기의 검색 결과가 정답이면 **정답으로 저장**을 누르세요. 질문과 그 조각의
문서가 질문 목록에 더해져요. 목록은 테이블의 `search` 검사에 적은 파일이고,
검사가 없으면 작업 파일 옆의 `questions.csv`예요. 파일이 없으면 만들어요. 같은
버튼으로 저장한 행을 다시 뺄 수 있어요.

파일 끝에 그 행만 더해요. 인코딩, 줄 끝, 열, 순서는 적은 그대로예요. 파일이
엑셀에서 열려 있거나 읽기 전용일 때, 저장하는 사이에 바뀌었을 때, 프로젝트
밖에 있을 때, UTF-8이 아니거나 `question`, `document` 열이 없을 때는 아무것도
쓰지 않고 이유를 알려 줘요.

편집기는 검색 결과 아래에 목록 이름과 질문 수를 보여 줘요. 테이블에 `search`
검사가 없으면 **검색 검사 만들기**가 `top: 3`, 그리고 지금 찾는 수를 `min`으로
한 검사를 만들어요. 검사에는 찾은 수가 막대와 함께 보이고, 못 찾은 질문마다
찾아야 할 문서와 대신 나온 문서가 보여요.

## AI 도구 연결하기

`icebrewer mcp`는 표준 입출력으로 동작하는 Model Context Protocol 서버예요. AI
도구가 서버를 실행하고 조각을 요청해요.

도구는 `search_documents` 하나예요. 질문과 조각 수(최대 50)를 받고, 테이블을 둘
이상 지정했으면 테이블도 받아요. 조각마다 본문과 파일 경로를 검색 순서대로
돌려주고, 테이블에 제목과 쪽이 있으면 함께 돌려줘요. `piece_id`는 도구에서 쓸
곳이 없어서 빼요. 거리도 빼요. 조각의 순서를 정하는 값이 아니고, 답이 들어
있는지도 알려 주지 않아서요. 설정에 적은 테이블만 읽고 아무것도 쓰지 않아요.

**조각은 AI 도구로 전달되고, 도구가 쓰는 모델로 보내져요.** 그 모델이 다른 곳에서
실행되면 조각이 이 컴퓨터를 벗어나요. 서버 자체는 아무것도 보내지 않아요.

모델을 미리 내려받도록 명령줄에서 검색을 한 번 먼저 하세요. AI 도구는 셸의
`PATH`를 모르니 전체 경로를 적으세요. 프로그램 경로는 `which icebrewer`로
확인해요.

Claude Code에서는 다음과 같이 해요. 지금 있는 폴더에 추가되고, 모든 폴더에서
쓰려면 `docs` 앞에 `--scope user`를 붙여요.

```sh
claude mcp add docs -- /Users/me/.local/bin/icebrewer mcp help.documents --root /Users/me/help
```

Claude Desktop(Mac에서는
`~/Library/Application Support/Claude/claude_desktop_config.json`)과
Cursor(`~/.cursor/mcp.json`)는 아래처럼 적어요. 바꾼 뒤에는 프로그램을 다시
시작하세요.

```json
{
  "mcpServers": {
    "docs": {
      "command": "/Users/me/.local/bin/icebrewer",
      "args": ["mcp", "help.documents", "--root", "/Users/me/help"]
    }
  }
}
```

작업이 테이블을 다시 적재하면 다음 질문부터 반영돼요. 시작할 때 테이블을 검색할
수 없으면 서버가 표준 오류에 이유를 알리고 끝나요. `--lang ko`를 붙이면 서버의
문장이 한국어로 나와요.

[Docker의 Icebrewer](docker.ko.md)를 쓰면 도구가 대신 컨테이너를 실행해요. 같은
마운트로 검색을 [한 번 먼저](docker.ko.md#캐시-자격-증명과-연결) 하세요.

```json
{
  "mcpServers": {
    "docs": {
      "command": "/usr/local/bin/docker",
      "args": [
        "run", "--rm", "-i", "--network", "none", "--memory", "3g",
        "--user", "501:20",
        "-v", "/Users/me/help:/Users/me/help:ro",
        "-v", "/Users/me/.cache/icebrewer:/home/icebrewer/.cache/icebrewer",
        "icebrewer:local", "mcp", "help.documents", "--root", "/Users/me/help"
      ]
    }
  }
}
```

경로와 `which docker`는 자신의 것으로 적고, `501:20`에는 `id -u`와 `id -g`가
보여 주는 수를 적으세요. 테이블의 파일은 전체 경로로 기록되므로, 프로젝트는 작업을
실행한 곳과 같은 경로로 마운트해요. `--network none`이면 컨테이너가 아무것도
보내거나 내려받지 못해요.

## 시간과 메모리

색인과 캐시가 없어요. 검색할 때마다 테이블 전체를 읽고 낱말을 새로 세요. 그래서
결과가 테이블보다 뒤처지지 않아요. 500자 조각으로 M4 Max에서 잰 값이에요. 모델을
불러오는 시간은 뺐고, 명령 한 번에는 1–2초가 더 걸려요.

| 조각 수 | 검색 한 번 | 프로세스의 최대 메모리 |
| ---: | ---: | ---: |
| 10,000 | 0.1초 | 0.4 GB |
| 100,000 | 0.7초 | 1.3 GB |
| 300,000 | 1.6초 | 3.5 GB |
| 1,000,000 (추정) | 6초 | 12 GB |

[메모리 한도](performance.ko.md)가 적용되고, 한도를 넘는 검색은 메시지를 남기고
멈춰요. 실행할 때 벡터를 만드는 일은 검색보다 훨씬 느려요. 다음 절을 보세요.

## 모델

벡터를 만드는 모델은 둘이고, Embed 단계에서 골라요.

```yaml
  vectors: {from: pieces, embed: text, model: accurate}
```

| `model` | 모델 | 처음 한 번 받는 크기 | 조각 1만 개 | 벡터의 값 수 |
| --- | --- | ---: | ---: | ---: |
| `accurate`(기본, 더 잘 찾기) | [Snowflake Arctic Embed L 2.0](https://huggingface.co/Snowflake/snowflake-arctic-embed-l-v2.0/tree/ac6544c8a46e00af67e330e85a9028c66b8cfd9a), int8, Apache 2.0 | 590 MB | 약 13분 | 512 |
| `fast`(빠르게) | [multilingual E5 small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx), MIT | 490 MB | 약 2분 | 384 |

시간은 Apple M4 Max(코어 14개, 36 GB)에서 500자 조각을 스레드 4개로 잰 것이고, 컴퓨터에 따라 많이
달라요. 이 문서들에 대한 한국어 질문 79개를 벡터의 가까움만으로 찾았을 때 맞는
문서가 1등인 것이 `accurate`는 60번, `fast`는 47번이었어요. 문서가 영어이고
질문이 한국어일 때는 58번과 37번이었어요.

* 테이블 하나는 모델 하나를 써요. 검색어도 그 모델로 벡터를 만들어요. `model`이
  없는 단계는 테이블이 쓰던 모델을 그대로 쓰고, 새 테이블은 `accurate`를 써요.
  0.1.0에서 만든 테이블은 전과 똑같이 동작해요.
* 이미 있는 테이블의 모델을 바꾸면 모든 조각을 다시 만들어요. `mode: overwrite`면
  다음 실행에서 만든 뒤 한 번에 게시하고, `verify`나 미리 보기가 조각 수를 먼저
  알려 줘요. 행을 더하거나 고치는 저장은 모델을 섞을 수 없어요.
  `icebrewer reembed help.documents --model accurate`를 실행하면 조각 수를 알려
  주고, `--yes`를 붙이면 다시 만들어요. 이전 스냅샷은 남아서 `rollback`으로
  예전 벡터를 되돌릴 수 있어요.
* `accurate`는 조각과 질문이 1,024토큰까지예요. `fast`의 두 배예요. 모델은
  8,192토큰까지 읽을 수 있지만, 그렇게 긴 조각은 만드는 데 몇 GB가 들고 여러
  주제가 벡터 하나에 섞여요.
* `accurate`로 벡터를 만드는 실행은 메모리가 2 GB쯤 필요해요.
* 실행이 도중에 멈추거나 저장이 실패해도 만든 벡터는 남아요. 글은 두지 않고
  글의 해시와 벡터만 `.icebrewer/vectors`에 두었다가 다음 실행이 가져다 써요.
  테이블을 게시하면 지우고, 남은 것은 14일이 지난 뒤 이 프로젝트의 다음 실행이
  지워요.

모델은 ONNX로 CPU에서 실행해요. 필요한 모델만 `~/.cache/icebrewer`에 내려받아
SHA-256을 검사하고, 그 뒤로는 네트워크 없이 동작해요. `verify`는 17 MB
토크나이저만 필요하고, 없으면 메모리에만 둬요. 저장소의 코드는 실행하지 않아요.
정확한 모델의 벡터는 컴퓨터마다, 또 같은 컴퓨터에서도 묶음에 따라 조금씩
달라요. 그래도 어느 컴퓨터에서 만들고 어느 컴퓨터에서 물어도 찾는 정도는 같아요.
빠른 모델의 벡터는 어디서나 같아요.
