"""Compatibility entry point for running CACI as a module."""

from caci.cli import main

__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
