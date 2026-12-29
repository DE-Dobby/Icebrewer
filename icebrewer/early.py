"""Signals while the rest of a command loads. Import this before anything else."""

import os
import signal
import sys
import threading

# The first process of a container ignores a signal it has no handler for, and
# the other modules take a while to load. Nothing has started until then.
# A program which imports this and has set its own handler keeps it.
if (
    os.getpid() == 1
    and threading.current_thread() is threading.main_thread()
    and signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
):
    signal.signal(signal.SIGTERM, lambda *_: os._exit(128 + signal.SIGTERM))
# Ctrl+C while they load ends the command without a traceback, as SIGTERM does.
if (
    os.path.basename(sys.argv[0]) == "icebrewer"
    and threading.current_thread() is threading.main_thread()
    and signal.getsignal(signal.SIGINT) is signal.default_int_handler
):
    signal.signal(signal.SIGINT, signal.SIG_DFL)
