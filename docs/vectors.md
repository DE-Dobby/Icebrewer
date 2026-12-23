# Local document search

[Korean](vectors.ko.md)

Install with `uv tool install "icebrewer[vectors]"`. For text PDFs, use `icebrewer[vectors,pdf]`.
Save this as `help.yaml` next to a folder named `docs` containing UTF-8 Markdown.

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
icebrewer search help.documents "When can I return an order?" --limit 5
```

In the editor select the target and **Try search**. It queries the published
table. Smaller cosine distance means closer. **Every row is read from Iceberg
and compared in DataFusion**. Budget memory for the whole table. There is
no index or answer generation.

## Data and updates

* Local .md, .markdown, .txt and .pdf yield one row per file. The path relative
  to the pipeline identifies the document. An absolute path outside the
  pipeline directory stays absolute. SHA-256 of decoded text is the content
  hash. PDFs use pypdf extraction. Image-only PDFs fail. No OCR is performed.
* Split uses paragraph breaks and sentence punctuation in Korean and English.
  Abbreviations can cause extra breaks. The character target is soft.
  A whole sentence and the requested overlap may exceed it. Overlap defaults
  to zero. Offsets are zero-based with an exclusive end. Piece IDs hash the
  document ID, occurrence number for duplicate text, and exact piece text.
* Supply complete documents on each change. Upsert removes obsolete pieces
  from the same document. A rename changes the ID. Missing files do not
  delete old groups. Append retains prior rows and can duplicate results.
* For an Iceberg source use `reviews: {table: shop.reviews}` in collect and
  `vectors: {from: reviews, embed: body}` in transform. Skip split for short
  text. Reserve vector, vector_model, vector_revision, vector_dimension and
  vector_column for output. Keep these columns and the original text intact.
* Null, blank, non-text or over-512-token inputs stop the step with a row
  number. The limit includes the prefix and special tokens. Shorten the text
  or split earlier. An oversized single sentence needs editing upstream.
* Verify samples pieces and tokenizes new texts without inference. Its
  pending vectors are null placeholders, so vector-dependent checks or SQL
  can differ at run time. Reuse counts include duplicate inputs and exact
  text matches in the current target, even on append. Matching uses the
  model and revision. A different model or dimension requires a new table.

## Local encoder

Verification reads the tokenizer (17 MB) from cache or downloads it into memory only. The first run caches it and adds
470 MB of ONNX weights. Both come from the official
[intfloat/multilingual-e5-small repository](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx)
at revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`.
Files are SHA-256 checked under `~/.cache/icebrewer/<revision>` and work
offline thereafter. No repository code runs. Text stays local. The model
uses `passage: ` for documents and `query: ` for search, including Korean.
Masked pooling and normalization produce 384 float32 values per row.

| E5 Small option (MIT weights) | Approximate weight size | Trade-off |
| --- | --- | --- |
| ONNX FP32, selected | 470 MB | CPU runtime, tokenizers and NumPy. Measured below. |
| PyTorch FP32 | 470 MB | Similar weight count. Requires PyTorch and a transformer stack. Device acceleration possible. Speed unmeasured here. |
| Quantized ONNX | 118 MB theoretical int8 weight floor | Potential CPU savings. The repository's AVX512 VNNI variant targets x86. No Mac timing or accuracy claim. |

On an M4 Max, ONNX Runtime 1.32.0, four CPU threads, batch 16, warm model,
512 short numbered passages took 0.545 s including tokenization. A separate
128-passage inference test with approximately 500 characters per input took
1.70 s excluding tokenization. Run `python -m benchmarks.vectors` for the short
test, six paraphrase queries and local Iceberg scans. Top five including query
encoding and reading synthetic random vectors took 38/28/28 ms at 10,000
rows and 292/186/197 ms at 100,000. The intended passage ranked first on
3/3 Korean and 2/3 English queries. “How late can I study?” ranked reading
room hours third. This small fixture does not estimate general accuracy.
