# Python steps

[한국어](python.ko.md) · [CLI and YAML reference](reference.md)

A Python step is a transform whose table is made by a function in a file of
your project. It takes one or more tables of earlier steps and returns one. It
is not a source: read files, databases and tables with the source steps. To get
rows from an API or a node, see [collecting with Python](collect.md).

```yaml
transform:
  refund_type:
    python: code/refund_type.py
    from: [refunds, orders]
    settings: {column: memo, other: other}
    time_limit: 600
```

```python
from icebrewer import Column


def run(refunds, orders, column: Column = "memo", other: str = "other"):
    print(refunds.num_rows)
    return refunds
```

The code file is named from the folder of the job. It must be a `.py` file
inside the project, reached without a symbolic link.

## The function

The function is called `run`. Parameters without a default take the input
tables, in the order of `from`; `*tables` takes any number. Parameters with a
default are settings, which the editor shows as fields:

| Type | Field |
| --- | --- |
| `int`, `float` | number |
| `str` | text |
| `bool`, `Literal["a", "b"]` | choice |
| `datetime.date` | date |
| `Column` | a column of an input |

A parameter named `run_date` receives the [run date](reference.md#run-date).
`time_limit` is in seconds, 600 unless said, at most 86400.

## Tables

Each input is a `pyarrow.Table`; `table.to_pandas()` gives a DataFrame where
pandas is installed. A parameter annotated `pandas.DataFrame` receives a
DataFrame which keeps whole numbers and true or false with empty values.
Return a `pyarrow.Table` or a `pandas.DataFrame`. pandas is not installed with
Icebrewer; pandas 2 and 3 both work.

A column which your function does not change comes back from a DataFrame
exactly as it went in, with its type, NaN and every digit. Keep these in mind:

- **Rows are matched by the index.** Sorting and filtering are fine. After
  `reset_index(drop=True)` or `merge()` the rows are numbered anew, so a column
  usually counts as changed.
- **Whole numbers with empty values** stay whole in a parameter annotated
  `pandas.DataFrame`. `table.to_pandas()` makes them decimals: a column you
  leave alone is still returned as whole numbers, a changed one is decimal.
- **NaN and empty.** A plain float column writes both as NaN, so it cannot say
  which you mean. `None` put into it becomes NaN, and the input decides whether
  it comes out as NaN or empty: a column with no other change comes back as it
  went in, and in a changed one both come back empty, which the step says. An
  object column, `Float64` and Arrow types can tell them apart, so an empty
  value your code writes there stays empty, also when nothing else changed. In
  an object column with `None` in it, NaN beside numbers stays NaN; numbers and
  NaN alone are read as a plain float column.

A changed or new column has the type of the values you return; text and
categories keep the form of the input column of the same name. The step says
when a column of that name had another type which it could not keep, such as an
exact decimal or a time zone.

Labels in the index, such as the result of `describe()`, are not columns, so the
DataFrame is refused: call `reset_index()`. Also refused are a column name used
twice, different types of values in one column, and large whole numbers which
have lost digits as decimals.

## Switching it on

The Python code of a project is off until you switch it on, on your computer:

```sh
icebrewer python on        # allows the code files as they are now
icebrewer python status
icebrewer python off
```

The editor does the same after showing the files. Pressing Run, Preview, Run all, Resume or
Load now there while it is off, or after a file changed, first shows the files and the
packages which the code imports, with the command for one which is missing.
Nothing is installed for you. The answer is kept in
`~/.config/icebrewer/python.json`, outside the project and outside Git, so a job
you receive runs no code when you open, preview, verify or trace it. A file
changed by anything but the editor, such as `git pull`, has to be allowed again.
Content which you allowed before, such as an earlier version which you restore,
is not asked about again until you switch the project off.
This covers the code file and every `.py`, `.pyc`, `.so` and `.pyd` in its
folder and below, so keep code in a folder of its own.

**A separate process is no sandbox.** Code which runs may read, change and send
anything your account can, including saved connections. The memory limit and
the time limit guard against mistakes, not against code written to harm. Read
code before you allow it.

On a server an outside scheduler may run the job with nobody there to allow
anything. [Python steps on a server](operations.md#python-steps-on-a-server)
shows the two ways, and `ICEBREWER_PYTHON=trust` carries this risk: whoever can
change the files of the project can then run code as the account which runs it.

## How it runs

Each step runs in a process of its own. Its memory counts towards the limit of
the run. When the step ends, fails, is stopped or runs too long, the process and
what it started are ended, also when Icebrewer itself is killed. A program which
detaches itself on purpose, for example by starting twice over, can outlive it.
So can one which took a session of its own, when the code then ends its own
process at once.

After the function returns, what Python does as it ends is done too, within the
time limit: exit functions run, threads which are not daemons are waited for,
and open files are written out.

What the code prints is shown with the step, the first and last 32 kB of it. It
is not kept in the run history. An error names the line in your file and the
inputs; history keeps the file and line only.

The editor does not run Python by itself while you work: press preview. Lineage
shows the columns of a Python step as unknown. A Python step cannot stand
between a source with `incremental` and its table.

## In the editor

Press **Python** in the step bar, or choose it in the menu of transforms. The
step names its code file; **Enlarge** opens the wide view with the input tables
at the side and the result beside the code. **Show result** (⌘/Ctrl + Enter)
tries the code as it stands on the screen, on the first 1,000 rows or on all of
them, and shows what it printed and the line of an error. **Save file** writes
the code alone. **Save job** (Ctrl/⌘ + S) writes a changed code file as well as
the job, and so does a run before it starts: what runs is what the screen
shows. Where a code file cannot be written, the job is not saved and nothing
runs; where it was changed outside the editor, its new text is shown first.
Preview and a SQL step's result read the file as saved, and say so while the
screen holds more. Opening a job and completion run nothing.

![The wide Python screen: input columns, code and the result beside it](media/code.png)

A failed try says where it stopped and keeps the original message. For an empty
value in text work, a column which is not there and a `run()` which returns
nothing it also offers a change, shown before you press it in; a missing package
is named with the command which installs it. The list of completions describes
the functions used most often. In the wide view **Take one more table** adds an
input; where `run()` has no parameter for it yet, the line is shown as it would
read. **×** beside a table takes it away again, unless the code still uses it.
After a run which failed, **Resume** is offered there too. A SQL step has the same
choice of the first 1,000 rows or all: with the first rows, totals differ from
those of a run, and the result says so. A SQL step starts with all rows, a
Python step with the first 1,000.

## Which Python

The step runs with the Python which runs Icebrewer, or with the `.venv` of the
project:

```sh
icebrewer python status --interpreter venv
```

A `.venv` is not among the files you allow, so choose it only if you trust what
is installed there. It needs `pyarrow`. Icebrewer never installs packages; a
missing one is named with the command which installs it.
