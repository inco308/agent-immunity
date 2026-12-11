"""Configure UTF-8 operator output without changing protocol streams."""
import io
import sys


def configure_cli_output(argv, *, protocol=False):
    # Respect explicit argument lists and streams replaced by an embedding application.
    if argv is not None:
        return
    if sys.stderr is sys.__stderr__ and isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    if protocol:
        # Help after the separator belongs to the upstream command.
        args = sys.argv[1:]
        prefix = args[:args.index("--")] if "--" in args else args
        if not any(option in prefix for option in ("-h", "--help")):
            return
    if sys.stdout is sys.__stdout__ and isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
