"""What a collect step shares with a Python step, apart from running one: a job
without a Python step does not load ``python_step``."""

_OUTPUT = 32_000  # bytes kept from the start and from the end of what is printed


class PythonError(ValueError):
    """``details`` holds what only the screen is shown: the output, the line, the
    values of simple local variables and what the step was given."""

    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


class _Output:
    """The start and the end of what is printed."""

    def __init__(self):
        self.head, self.tail, self.left_out = bytearray(), bytearray(), 0

    def add(self, data):
        if room := _OUTPUT - len(self.head):
            self.head += data[:room]
            data = data[room:]
        self.tail += data
        if (extra := len(self.tail) - _OUTPUT) > 0:
            self.left_out += extra
            del self.tail[:extra]

    def text(self):
        middle = f"\n… {self.left_out} bytes left out …\n" if self.left_out else ""
        return (
            self.head.decode(errors="replace")
            + middle
            + self.tail.decode(errors="replace")
        )
