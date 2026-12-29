# Search your documents

[Korean](vectors.ko.md)

Icebrewer loads your documents into an Iceberg table, cut into pieces of a few
sentences, each with a vector which stands for its meaning. A search returns the
pieces which fit a question best, and where each one comes from. You can search
from the command line, from Python and from AI tools. The model runs on this
computer and no text is sent anywhere to make or search the table.

## Start in the editor

**Make document search** is on the first screen of `icebrewer ui` while there
is no job, and first under **Documents and search** in the list of transforms
(**•••** in the bar below the graph). Choose a
folder and a table name. The dialog counts the documents by type and the files
it leaves out. Files in subfolders are not read. **Create** adds the steps: one
which reads every document of the folder, Split at 500 characters with one
sentence of overlap and `cite`, Embed, and an upsert by `document_id` which
stops when more than 20% of the documents are gone. One undo takes them back.

The first step has the path `docs/*.{md,markdown,txt,pdf,docx,pptx}`: any of
these endings, in capitals too, without the `~$` files which Word keeps beside
an open document. So a type which goes or comes is only a file which goes or
comes. A run stops when no document is left. Only endings of documents can be
listed this way, and not on S3.

A Split step shows its pieces as cards, with their place and length. Text
repeated from the piece before is dim. Choose one document to see only its
pieces, or see the rows as a table. At most 500 cards are shown.

On the table's **Try search** tab, **Use from AI tools** gives the command or
the settings described [below](#connect-an-ai-tool) with the paths of this
computer.

## Make the table

```sh
uv tool install "icebrewer[vectors,pdf]"
```

Without PDF files, `icebrewer[vectors]` is enough. Save this as `help.yaml`
next to a folder `docs` which holds UTF-8 Markdown files, also in subfolders.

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
icebrewer search help.documents "When can I return an order?"
```

The first run downloads the model, about 590 MB (see [The model](#the-model)).
The table is kept in
`.icebrewer` in this folder, so search here too, or give the folder with
`--root`.

Only the files which a pattern matches are read. For text and PDF files too,
replace `collect` and add the step `docs`. Each pattern must match a file, so
leave out the kinds you do not have.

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

* A `.md`, `.markdown`, `.txt`, `.pdf`, `.docx` or `.pptx` file is one document. The table's
  column `path` names it: the path from the folder of `help.yaml`, such as
  `docs/returns.md`. A file outside that folder keeps its full path.
* PDF text is read with PDFium. A PDF which holds only images fails, as there is
  no OCR.
* Split cuts at paragraphs and at the ends of Korean and English sentences.
  `split: 500` is a goal in characters. A sentence stays whole up to 500
  characters, or up to `split` where that is more. A longer one, such as a long
  table or code block, is cut at line ends, else at white space, else within a
  word. No piece is longer than that, except by a very long run of white space.
  `overlap` is how many sentences a piece repeats from the one before it, none
  if you leave it out. It repeats fewer where the piece would be too long. An
  abbreviation can count as the end of a sentence.
* A null, blank or non-text value stops the step with its row number, and so
  does a text of more tokens than the model reads (1,024, or 512 with
  `model: fast`). The message
  names the document by its `path`, else the row. Use `split` of 500 or less, or
  add Split. Text full of symbols such as `㎢`, which count several times, may
  need a smaller `split`.

Rows of a table work as well, without `split` for short texts: `reviews: {table:
shop.reviews}` in `collect` and `vectors: {from: reviews, embed: body}` in
`transform`. Keep the text column and the columns `vector`, `vector_model`,
`vector_revision`, `vector_dimension` and `vector_column`, which `embed` makes.

## Word, PowerPoint and parts of a file

`.docx` and `.pptx` files are documents too and need no extra. Word headings
become Markdown headings, lists keep their marks, tables come row by row, text
boxes follow their paragraph, tracked changes are read as accepted, comments are
left out and footnotes come at the end. PowerPoint slides come in order with the
title first, with tables and grouped shapes; hidden slides are left out, and
speaker notes are read only when asked. Charts and pictures are not read. The
old `.doc` and `.ppt` forms and files with a password are refused.

A file is read whole unless `parts` under the step of collect names it. The
editor writes this when you choose on the screen:

```yaml
collect:
  docs:
    path: docs/*
    parts:
      docs/terms.docx: {blocks: ["Terms > 3. Cancelling"]}
      docs/guide.pdf: {box: [0, 0.1, 1, 0.9]}
      docs/deck.pptx: {slides: {"256": {without: ["4"]}}, notes: true}
      docs/faq.md: {parts: [{heading: "FAQ > Delivery"}]}
```

* **PDF**: `box` is `[left, top, right, bottom]` as shares of the page from its
  top left, on every page. `pages: {"12": [box, ...]}` sets the boxes of one
  page, and `[]` leaves that page out. A line is taken or left as a whole, by
  where its middle is.
* **Word**: `blocks` lists what is read. A heading takes what stands under it.
  A block is named by its headings and its first words, so edits elsewhere keep
  it.
* **PowerPoint**: `slides` lists the slides which are read, by their lasting
  number in the file, and the text boxes left out. `notes: true` adds notes.
* **Markdown and text**: `parts` lists headings, or passages of text with a few
  words `before` and `after` them.

When a chosen part or file is no longer there, the run stops and names it, and
the table stays as it is. With `only_new`, another choice for a loaded file is
a changed file.

## Choose the part to read

In the editor, select the file step. Under **Part to read**, choose a file and
mark what is wanted. A file without a choice is read whole. The text below the
choice is what the program reads.

- PDF: draw a box, which applies to every page, or give one page boxes of its
  own. With the keyboard, **Add a box**, then move it with the arrows, resize it
  with Shift and the arrows, and remove it with Delete.
- Word: choose headings, paragraphs and tables. A heading takes what stands
  under it. The text is shown, not the look of the document.
- PowerPoint: choose slides, leave out text boxes, and say whether the speaker
  notes are read.
- Markdown and text: select text and add it. Markdown can also be chosen by
  heading.

When a chosen part is no longer in its file, the run stops, the table stays as it
is, and the file step names the part with a button to choose again.

## Keep it up to date

Change the files and run the job again. A text which the table already holds
keeps its vector, so only new text takes time. `verify` shows how many texts are
new without making vectors. Its vectors are empty, so a check or SQL which reads
them can differ in the run.

With `replace_by: document_id`, the new pieces of a document take the place of
all its old ones, so give every document whole. A document may come in several
rows with one `document_id`, such as a row for each page or message. They are
read in the order in which they arrive. `mode: append` keeps old pieces, so a
search can return the same text twice.

A table holds vectors of one model. Another model or dimension needs a new
table.

## Search

```sh
icebrewer search help.documents "When can I return an order?" --limit 5
```

In the editor, select the target and **Try search**.

A search orders the pieces twice and joins the two orders:

1. By meaning: how near the vector of the piece is to that of the question.
2. By words: BM25 over the pieces which hold a word of the question.

So a name or a code is found by its letters, and a question in other words than
the document's is found by its meaning. Capital letters and full-width forms do
not matter. In Korean, Japanese, Chinese, Thai and other scripts which attach
endings or write without spaces, every two neighbouring characters count as a
word, so `환불` finds `환불은`. Elsewhere only whole words count: `ship` does not
find `shipping`. On 99 Korean questions over 18 documents of this project, 79 of
which the documents answer, the right document came first / in the first three /
in the first five 47 / 64 / 70 times by meaning alone, and 58 / 68 / 72 times by
both.

Each result says where it comes from, then gives the text. With `--json` it is a
list of objects with `distance` (less is nearer), `text`, `path`, `piece_id` and
`places`, and `heading` and `page` when the table has these columns. The list is in the
joined order, so the distances need not rise. `--snapshot ID` searches an
earlier snapshot, which `icebrewer history help.documents` lists.

`places` says why a piece was found, such as `{"meaning": 1, "words": 2}`: its
place in each of the two orders, among all pieces of the table. `words` is
`null` for a piece which holds no word of the question. The line of the source
shows them as `meaning #1 · words #2`, and the editor shows them on each result.

Search does not write an answer, and it cannot tell that the documents have
none. It always returns the best pieces it has.

From Python, with `icebrewer[vectors]` installed:

```python
import icebrewer

found = icebrewer.search(
    "help.documents", "When can I return an order?", limit=5, root="."
)
for piece in found:
    print(piece["path"], piece["text"])
```

The list is the one of `--json`. `root` is the project folder, the current
folder when left out, and the catalog is chosen as on the command line. A
failure raises `ValueError` with the same sentence. Several threads may search
at once.

## Answers

Search finds pieces. An AI can also write the answer from them, if you connect
one. Without one, nothing changes and no text leaves this computer.

Any address which speaks the OpenAI protocol works:

| AI | Address |
| --- | --- |
| Ollama, on this computer | `http://localhost:11434/v1` |
| LM Studio, on this computer | `http://localhost:1234/v1` |
| OpenAI | `https://api.openai.com/v1` |
| Claude | `https://api.anthropic.com/v1` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` |

Any host and port can be typed, such as a model server of your own on another
computer, with or without a key. `http` is accepted for this computer. For
another computer without `https`, add `"tls": false` to the connection (or set
`ICEBREWER_AI_TLS=off`): the question, the found pieces and the key then travel
unencrypted. OpenAI, Claude and Gemini are never asked that way. A model which
was not in use may need more than a minute for its first answer. A key is kept where the passwords of
other connections are. One AI is chosen per project: the one you added last.

```sh
printf '%s\n\n' '{"kind":"ai","endpoint":"http://localhost:11434/v1","model":"MODEL-NAME"}' |
  icebrewer connections add ai --stdin
icebrewer ask help.documents "When can I return an order?"
```

The second line of the input is the key, empty for an AI without one. Without
saving anything, set `ICEBREWER_AI_URL`, `ICEBREWER_AI_MODEL` and, if needed,
`ICEBREWER_AI_KEY`.

The answer is printed with the numbered sources it names. `--limit` sets how
many pieces the AI gets. `--json` gives `answer`, `found`, `used`, `pieces`,
`read` and `model`. When the pieces do not hold the answer, `found` is false.

The editor shows bold, code and lists of an answer as such, and a link as its
words alone. The command line prints plain text. `--json` keeps the answer as
the AI wrote it.

The AI is asked for temperature 0, so that the same question gives much the same
answer. OpenAI, Claude and Gemini are not, and a server which refuses the field
is asked again without it. The language of a Korean or English question is named
to the AI after the question.

### A small context

Ollama on a computer with little graphics memory reads only 4096 tokens and cuts
off the start of a longer request without a word, the rules first. So a server
other than OpenAI, Claude and Gemini gets the found pieces in order only up to
5,000 characters of their text. The editor and `ask` say how many were read,
`read` in `--json`. To give Ollama more room, set `OLLAMA_CONTEXT_LENGTH`, such
as `OLLAMA_CONTEXT_LENGTH=8192 ollama serve`, which needs more memory. The limit
of 5,000 characters stays, so raise the context when other rules of yours or a
language with many tokens a character leave too little room for the answer.

In the editor, **Try search** has the switch **Answer** / **Text only**. The
first time, **Answer** asks you to choose the AI. The pieces appear first, then
the answer above them; **Stop** ends it. A number in the answer goes to its
source.

The question and the found pieces are sent to the AI. For a service outside this
computer they leave it. An answer can be wrong: check it against its sources.
A small model is wrong more often than a large one: on 99 questions about these
guides, a model of 8 billion parameters said of all 20 without an answer that
there is none, and answered about two thirds of the other 79 rightly. A model of
3 billion answered fewer than half rightly and made up 6 answers, so a model
that small is not worth using here.

## Where a piece comes from

`cite: true` on Split adds two columns. The pieces and their IDs stay the same.

* `heading` is the path of the Markdown headings above the piece, such as
  `Guide > Install > Docker`, taken at its first line which is not itself a
  heading. `#` to `######` and headings underlined with `===` or `---` count,
  but not lines in fenced code or front matter. A level which is left out is
  left out of the path, and a second `#` title replaces the first. Links,
  emphasis and code marks are dropped. It is empty before the first heading and
  for files which are not Markdown.
* `page` is the PDF page or the slide on which the piece starts, from 1. It is
  empty for other files. Split reads the PDF again for it, so it is also empty when the
  file is gone or reads differently, or when a step before Split changed the
  text or the `path` column.

A table which already exists does not get new columns: load into a new table.
To take over its vectors instead of making them again, keep the old table in
`serve` for one run without the new columns, then remove it from the job.

```yaml
serve:
  help.documents:          # the old table, for this run only
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    skip: [heading, page]
  help.cited:              # the new one
    from: vectors
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
    remove_missing: 20%
```

## Documents which are gone

With `remove_missing`, the folder decides what the table holds: after a run, a
document which is no longer in the input is no longer in the table. A renamed
file is a removed document and a new one. Without it, the pieces stay.

The share is a brake. With `20%`, a run which would remove more than a fifth of
the documents stops and changes nothing, so an unmounted drive or a wrong
pattern cannot empty the table. When they are meant to go, raise the share, or
set `remove_missing: true` for one run.
[Upsert](upsert.md#remove-rows-which-are-gone) gives the exact limit. A removed
document **stays in older snapshots** of the table, which Icebrewer does not
remove.

## Documents which cannot be read

One damaged or scanned PDF stops the job. To leave such a document out and load
the others, say so on the step which reads them:

```yaml
collect:
  docs:
    path: docs/*
    unreadable: skip
```

The default is `stop`. `skip` covers one document: a damaged PDF, a PDF without
text or with a password, text which is not UTF-8, an empty document, and a file
you may not read. The job still stops when a folder cannot be listed, a file
changes while it is read, `icebrewer[pdf]` is missing, the memory limit is
reached or no document can be read. `skip` does not work with `only_new` or
`save_raw`.

What the table holds of such a document stays, and `remove_missing` counts it as
present. A load which writes the table anew would lose it, so it stops and says
so before anything is written.

A load with `replace_by` whose rows have a `path` also says which documents went
in. `run` and `verify` print the counts and each document which cannot be read.
With `--json` the step has `documents`: the counts `total`, `new`, `changed`,
`same`, `removed` and `unreadable`, and a `list` of at most 500 with `name`,
`state`, `pieces` and `reason`. For an unreadable document `pieces` is what stays
in the table. `verify` reports what a run would do.

The editor shows the same on the table step, after a run and after a preview:
select a count to see only those documents. The step which reads the files has a
switch for `unreadable: skip`, on for a step you add.

## Measure the search

Whether search is good is a number: how many questions find the right document.
Write them in `questions.csv` next to `help.yaml`, with the columns `question`
and `document`. In Excel, save it as **CSV UTF-8**. A document is named by its
`path`, as a search shows it. Several rows with one question mean that any of
these documents is right.

To try it, run this in an empty folder which holds the first `help.yaml`.

```sh
mkdir docs
echo "You can return an order within 14 days." > docs/returns.md
echo "Delivery takes two working days." > docs/delivery.md
echo "Change your password on the settings page." > docs/password.md
cat > questions.csv <<'END'
question,document
How long can I return an order?,docs/returns.md
When will my parcel arrive?,docs/delivery.md
I forgot my password,docs/password.md
END
icebrewer run help.yaml
icebrewer eval help.documents questions.csv
```

`eval` prints how many questions found their document in first place and how
many within the first 3 (`--top` changes the 3), then each question which did
not, with what it found instead. `--json` gives every question. The exit status
is 0 whatever the numbers are. The places are those of **pieces**, in the order
of `icebrewer search`: when three pieces of one document are first, no other
document is in the first three.

To see what a change did, compare the current snapshot with an earlier one.
`--snapshot ID` measures another one than the current.

```sh
icebrewer eval help.documents questions.csv --against SNAPSHOT_ID
```

It prints both numbers, and the questions which got better or worse.

### Stop a load which makes search worse

Add the list to the table as a check.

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

`min` is how many questions must find their document within the first `top`,
which is 3 if you leave it out. The path of the file is relative to the job
file. The check reads the table as it would be after the load. When it fails,
nothing is published and the message names the first questions which failed.
`icebrewer logs help --json` with a run ID lists up to 100 of them.

`verify` and **Save job** make no vectors, so they only look at the file, the
columns and whether `min` is at most the number of questions. After you correct
the list, `run help --resume` uses the new one and does not make the vectors
again. Start a new run instead if another table of the job was already loaded
with the changed list.

### Begin with ten questions

1. Write ten questions which people really ask, in their words, not in the words
   of the documents. Spread them over different documents.
2. Run `eval`. For each question which failed: is the list wrong, is the text
   missing, or does search not find it?
3. Set `min` one or two under the number found now. With so few questions such a
   difference is chance.
4. Add a question whenever someone does not find an answer, and raise `min` when
   the numbers stay higher.

A document which was renamed or removed counts as not found, and `eval` says
that the table has no such document. Correct `questions.csv`.

### Keep a right answer

When a result in the editor is the right one, **Save as right answer** adds the
question with the document of that piece to the list of questions: the file which
the `search` check of the table names, or else `questions.csv` beside the job
file, which is made if it is missing. The button can take the row out again.

Only that row is added at the end. The rest of the file stays as you wrote it,
with its encoding, line ends, columns and order. Nothing is written, and a
message says why, when the file is open in Excel or read-only, was changed while
saving, is outside the project, is not UTF-8 or has no `question` and `document`
columns.

Under the results the editor names the list and how many questions are in it.
While the table has no `search` check, **Make a search check** adds one with
`top: 3` and, as `min`, the number which is found now. The check shows that
number with a bar, and each question which failed with the document which was
expected and the ones which came instead.

## Connect an AI tool

`icebrewer mcp` is a server for the Model Context Protocol over standard input
and output. The AI tool starts it and asks it for pieces.

It offers one tool, `search_documents`, which takes a question, a limit of up to
50 pieces and, when you name more than one table, the table. It returns each
piece with its text and path, and its heading and page when the table has them,
in the order of the search. It leaves out `piece_id`, which the tool has no use
for, and the distance, which is not the order of the pieces and does not tell
whether one of them answers. It reads only the tables named in its settings and
writes nothing.

**The pieces go to the AI tool, and from there to the model it uses.** Where that
model runs elsewhere, they leave this computer. The server itself sends nothing.

Search once on the command line first, so that the model is already downloaded.
AI tools do not see your shell's `PATH`, so write full paths: `which icebrewer`
shows the one of the program.

Claude Code, for the folder you are in, or with `--scope user` before `docs` for
every folder:

```sh
claude mcp add docs -- /Users/me/.local/bin/icebrewer mcp help.documents --root /Users/me/help
```

Claude Desktop (on a Mac,
`~/Library/Application Support/Claude/claude_desktop_config.json`) and Cursor
(`~/.cursor/mcp.json`) take this. Restart the program after a change.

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

A job which loads the table again is seen by the next question. When a table
cannot be searched at the start, the server says why on standard error and ends.
`--lang ko` gives its sentences in Korean.

With [Icebrewer in Docker](docker.md), the tool starts a container instead.
Search once with the same mounts first, as [shown there](docker.md#cache-credentials-and-connections).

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

Write your own paths, `which docker`, and for `501:20` what `id -u` and `id -g`
print. The project is mounted under the same path as where its job ran, because
the table's files are known by their full paths. `--network none` keeps the
container from sending or downloading anything.

## Time and memory

Nothing is indexed or cached. Every search reads the whole table and counts the
words anew, so a result is never behind the table. Measured on an M4 Max with
pieces of 500 characters, without loading the model, which adds one to two
seconds to a command:

| Pieces | One search | Peak memory of the process |
| ---: | ---: | ---: |
| 10,000 | 0.1 s | 0.4 GB |
| 100,000 | 0.7 s | 1.3 GB |
| 300,000 | 1.6 s | 3.5 GB |
| 1,000,000 (estimated) | 6 s | 12 GB |

The [memory limit](performance.md) applies, and a search which passes it stops
with a message. Making vectors in a run is much
slower than searching them, see the next section.

## The model

Two models make vectors, and the Embed step chooses one:

```yaml
  vectors: {from: pieces, embed: text, model: accurate}
```

| `model` | Model | Downloaded once | 10,000 pieces | Numbers in a vector |
| --- | --- | ---: | ---: | ---: |
| `accurate` (default) | [Snowflake Arctic Embed L 2.0](https://huggingface.co/Snowflake/snowflake-arctic-embed-l-v2.0/tree/ac6544c8a46e00af67e330e85a9028c66b8cfd9a), int8, Apache 2.0 | 590 MB | about 13 min | 512 |
| `fast` | [multilingual E5 small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx), MIT | 490 MB | about 2 min | 384 |

The times are for pieces of 500 characters on an Apple M4 Max (14 cores,
36 GB) with 4 threads, and differ much between computers. On 79 Korean questions about these
documents, the right document was first 60 times with `accurate` and 47 times
with `fast`, by nearness of vectors alone. With documents in English and
questions in Korean it was 58 and 37.

* A table has one model, and a search encodes its question with that one. A step
  without `model` keeps the model of its table, and a new table gets `accurate`.
  A table made by 0.1.0 goes on as before.
* Choosing the other model for a table which exists makes every piece anew. With
  `mode: overwrite` the next run does it and publishes all at once, and `verify`
  or Preview says how many pieces beforehand. A load which adds or updates rows
  cannot mix models: run `icebrewer reembed help.documents --model accurate`,
  which says the number of pieces, and again with `--yes`. The earlier snapshot
  is kept, so `rollback` brings the old vectors back.
* A piece or a question of the accurate model may have 1,024 tokens, twice as
  many as with the fast one. It could read 8,192, but a piece that long takes
  several GB to encode and gives one vector to many subjects.
* A run which makes vectors with the accurate model needs about 2 GB of memory.
* A run which is stopped, or whose load fails, loses no vector which was made.
  They wait in `.icebrewer/vectors`, as hashes of the texts and the vectors
  without the texts themselves, and the next run takes them from there. They are
  removed once the table is published, or after 14 days by a later run in the
  project.

The models run in ONNX on the CPU. Only the model which is needed is downloaded,
to `~/.cache/icebrewer`, its SHA-256 is checked, and from then on it works
without a network. `verify` needs only the 17 MB tokenizer and keeps it in
memory if it is not there. No code of a repository runs. The vectors of the
accurate model differ slightly between any two computers, and between batches on
one computer. The search finds as much, whichever computer made the table and
whichever asks. The fast model gives the same vectors everywhere.
## The model

The model is [multilingual E5 small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx)
(MIT), at revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`, in ONNX on the
CPU. The first run downloads it, about 490 MB, to `~/.cache/icebrewer`, checks
its SHA-256 and works without a network from then on. `verify` needs only the
17 MB tokenizer and keeps it in memory if it is not there. No code of the
repository runs. A vector is 384 float32 values.
