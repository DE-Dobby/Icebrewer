# 로컬 문서 검색

[English](vectors.md)

`uv tool install "icebrewer[vectors]"`로 설치하세요. 텍스트 PDF도 사용하려면
`icebrewer[vectors,pdf]`를 선택하세요. UTF-8 마크다운이 들어 있는 docs 폴더 옆에
다음 내용을 help.yaml로 저장하세요.

```yaml
collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 500, overlap: 1}
  vectors: {from: pieces, embed: text}
serve:
  help.documents:
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
```

```sh
icebrewer verify help.yaml
icebrewer run help.yaml
icebrewer search help.documents "언제까지 반품할 수 있나요?" --limit 5
```

편집기에서 대상의 **검색해 보기**를 선택하면 적재된 테이블을 검색합니다.
코사인 거리가 작을수록 비슷합니다. 검색마다 **Iceberg의 모든 행을 읽고
DataFusion에서 비교**하므로 전체 테이블이 메모리에 들어가야 합니다.
별도 색인과 답변 생성 기능은 없습니다.

## 데이터와 갱신

* 로컬 .md, .markdown, .txt, .pdf 파일 하나가 한 행입니다. YAML 기준 상대
  경로로 문서 ID를 만듭니다. 폴더 밖의 절대 경로는 그대로 사용합니다.
  디코딩한 본문을 SHA-256으로 해시합니다. PDFium으로 텍스트를 추출하며
  이미지뿐인 PDF는 실패합니다. OCR은 지원하지 않습니다.
* 한국어와 영어 문장 부호, 문단 경계에서 나눕니다. 약어도 경계로 인식할 수
  있습니다. 긴 문장과 겹치는 문장은 목표 글자 수를 넘어도 보존합니다.
  기본 중복 문장 수는 0입니다. 위치는 0부터 시작하며 끝 문자는 제외합니다.
  문서 ID, 동일 본문의 출현 순번, 조각 원문을 해시해 조각 ID를 만듭니다.
* 변경된 문서의 조각 전체를 보내면 upsert가 이전 조각을 제거합니다.
  이름을 바꾸면 새 ID가 생깁니다. 사라진 파일의 행은 자동 삭제하지 않습니다.
  append는 이전 행을 유지하므로 결과가 중복될 수 있습니다.
* 짧은 글은 collect에 `reviews: {table: shop.reviews}`, transform에
  `vectors: {from: reviews, embed: body}`를 넣어 바로 변환할 수 있습니다.
  출력 열 vector, vector_model, vector_revision, vector_dimension,
  vector_column과 원문을 그대로 유지하세요.
* null, 공백, 문자열이 아닌 값, 접두사와 특수 토큰 포함 512토큰 초과 시
  행 번호와 함께 중단합니다. 한 문장이 너무 길면 원본에서 나누세요.
* verify는 조각 예시를 보여 주고 새 텍스트의 토큰만 계산합니다. 아직 계산하지
  않은 벡터를 null로 표시하므로 벡터를 쓰는 검사나 SQL 결과는 실행 시 달라질
  수 있습니다. 같은 모델과 버전으로 처리한 대상의 동일 본문과 입력 중복은
  재사용합니다. 모델이나 차원이 다르면 새 테이블을 사용하세요.

## 모델과 성능

검증할 때 토크나이저(17 MB)가 캐시에 없으면 메모리로만 받아요. 처음 실행할 때 토크나이저와 가중치(470 MB)를
[공식 저장소](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx)에서 받습니다.
버전은 `614241f622f53c4eeff9890bdc4f31cfecc418b3`으로 고정합니다.
SHA-256을 검사하고 `~/.cache/icebrewer/<revision>`에 보관해 이후 오프라인으로
동작합니다. 저장소 코드를 실행하거나 본문을 전송하지 않습니다. 한국어에도
문서에는 `passage: `, 질문에는 `query: `를 붙입니다. 패딩을 제외하고
평균을 구한 뒤 정규화해 float32 값 384개를 저장합니다.

MIT 라이선스의 E5 Small은 FP32 가중치가 약 470 MB입니다. ONNX Runtime,
tokenizers, NumPy 조합을 선택했습니다. PyTorch도 가중치 크기가 비슷하고
가속기를 활용할 수 있으나 별도 프레임워크와 Transformer 구현이 필요합니다.
int8 가중치는 이론상 약 118 MB부터 가능하지만 저장소의 AVX512 VNNI 변형은
x86용입니다. 두 대안의 성능은 측정하지 않았습니다.

M4 Max에서 ONNX Runtime 1.32.0, CPU 스레드 4개, 배치 16으로 모델을
불러온 뒤 짧은 글 512건에 토큰화 포함 0.545초, 약 500자 글 128건에
토큰화 제외 1.70초가 걸렸습니다. `python -m benchmarks.vectors`로 짧은 글,
질문 6개와 전체 검색을 측정할 수 있습니다. 임의 벡터를 넣은 Iceberg에서
질문 변환 포함 상위 5건 검색은 1만 행에서 38/28/28 ms, 10만 행에서
292/186/197 ms였습니다. 한국어 3개, 영어 3개 중 각각 3개와 2개가 정답을
첫 번째로 찾았습니다. “How late can I study?”는 열람실 운영 시간이 3위였습니다.
