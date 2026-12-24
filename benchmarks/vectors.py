"""Run locally with python -m benchmarks.vectors after installing the vectors extra."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pyarrow as pa

from icebrewer import engine, pipeline, preview, storage
from icebrewer.retrieval import search
from icebrewer.vectors import DIM, encode, tokens

with TemporaryDirectory() as temp:
    root = Path(temp)
    (root / "docs").mkdir()
    (root / "job.yaml").write_text("""collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 500, overlap: 1}
  vectors: {from: pieces, embed: text}
serve:
  help.documents: {from: vectors, mode: upsert, key: [document_id, piece_id], replace_by: document_id}
""")
    examples = [
        (
            "반품은 배송 완료 후 14일 이내에 신청할 수 있습니다.",
            "물건이 마음에 안 들면 며칠 안에 돌려보내야 하나요?",
        ),
        (
            "환불 금액은 영업일 기준 3일 이내에 계좌에 입금됩니다.",
            "돈은 언제 돌려받나요?",
        ),
        (
            "미국행 국제 배송은 보통 일주일이 걸립니다.",
            "뉴욕까지 택배가 얼마나 걸려요?",
        ),
        (
            "Bicycles may be parked in the racks behind the library.",
            "Where can I leave my bike?",
        ),
        ("The reading room closes at nine every evening.", "How late can I study?"),
        (
            "Children under six get free admission to the museum.",
            "Does a five year old need a ticket?",
        ),
    ]
    for i, (s, q) in enumerate(examples):
        (root / f"docs/{i}.md").write_text(s)
    doc = pipeline.read_pipeline(root / "job.yaml")
    engine.execute(doc, root)
    cat = storage.catalog(root)
    for i, (_, q) in enumerate(examples):
        matches = search(cat, "help.documents", q)
        print(f"Query {i} (expected {i}.md)", [x["path"] for x in matches])
    print(preview.verify(doc, root, root)["steps"]["vectors"]["account"])
    start = time.perf_counter()
    for i in range(32):
        encode([tokens(examples[j % 6][0] + str(16 * i + j), 1) for j in range(16)])
    print("512 passages", time.perf_counter() - start)
    data = cat.load_table("help.documents").scan().to_arrow()
    for n in [10000, 100000]:
        t = cat.create_table("help.bench" + str(n), data.schema)
        rows = data.take(pa.array(np.arange(n) % 6))
        arr = np.random.default_rng(0).normal(size=(n, DIM)).astype("float32")
        vectors = pa.ListArray.from_arrays(
            np.arange(n + 1) * DIM, pa.array(arr.flatten())
        )
        t.append(
            rows.set_column(rows.schema.get_field_index("vector"), "vector", vectors)
        )
        for _ in range(3):
            start = time.perf_counter()
            search(cat, "help.bench" + str(n), "책을 어디서 보나요?")
            print(n, time.perf_counter() - start)
