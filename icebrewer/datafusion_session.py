"""A DataFusion session within the memory limit, and its results as Arrow.

For the DataFusion calculation part, and for the key matching of upsert and
compare, which is a tool of our own.
"""

import threading
from concurrent.futures import Future, wait
from contextvars import copy_context

from . import memory, turns


def session(partitions=None):
    from datafusion import RuntimeEnvBuilder, SessionConfig, SessionContext

    config = SessionConfig()
    if partitions:
        config = config.with_target_partitions(partitions)
    allowed = memory.allowance()
    if allowed is None:
        return SessionContext(config)
    runtime = (
        RuntimeEnvBuilder().with_fair_spill_pool(allowed).with_disk_manager_os()
    )
    return SessionContext(config, runtime)


def assemble(batches, schema):
    """A table of result batches, under the plan's schema as far as they keep it.

    DataFusion declares a column of DISTINCT ON over a count as required and
    then returns it as optional, so a column any batch calls optional is one.
    """
    import pyarrow as pa

    for i, field in enumerate(schema):
        if any(batch.schema.field(i).nullable for batch in batches):
            schema = schema.set(i, field.with_nullable(True))
    return pa.Table.from_batches(
        [pa.RecordBatch.from_arrays(batch.columns, schema=schema) for batch in batches],
        schema=schema,
    )


def aside(work):
    """Calculate on a thread of its own where a signal can stop the process.

    DataFusion does not always hand control back while it calculates, above all
    with few processors, and Python acts on a signal in the main thread only.
    That one waits here instead, and leaves the calculation behind at a Stop.
    """
    main = threading.current_thread() is threading.main_thread()
    # A write under way is finished, and what it calculates with it.
    if not (main and turns.listening) or turns.marked():
        return work()
    done = Future()
    context = copy_context()

    def run():
        try:
            done.set_result(context.run(work))
        except BaseException as exc:
            done.set_exception(exc)

    threading.Thread(target=run, daemon=True).start()
    try:
        while not done.done():
            wait([done], timeout=0.1)
    except (KeyboardInterrupt, SystemExit):
        turns.left.append(done)  # The process ends without waiting for it.
        raise
    return done.result()


def collect(frame):
    return aside(lambda: _collect(frame))


def _collect(frame):
    if memory._active.get() is None:
        return frame.to_arrow_table()
    batches = []
    try:
        for batch in frame.execute_stream():
            batches.append(batch.to_pyarrow())
            if len(batches) % 8 == 0:
                memory.check()
        memory.check()
        return assemble(batches, frame.schema())
    except Exception as exc:
        if (
            "resources exhausted" in str(exc).lower()
            or "resourcesexhausted" in str(exc).lower()
            or isinstance(exc, MemoryError)
        ):
            memory._active.get().exceeded()
        raise
