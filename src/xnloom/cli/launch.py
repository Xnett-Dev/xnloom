"""The `xnloom` command's entry point. It answers --version, which scripts and the desktop app ask often, without loading the
rest of the command line; everything else goes to xnloom.cli.main."""
import sys


def main(argv: list[str] | None = None) -> int:
    if (sys.argv[1:] if argv is None else argv) == ["--version"]:
        from xnloom import __version__, brand
        print(f"{brand.NAME} {__version__}")
        return 0
    from xnloom.cli.main import main as run
    return run(argv)
