"""
Run the command-line interface as ``python -m pybls``.

The ``pybls-client`` console script runs the same :func:`pybls.cli.cli`.
"""

from pybls.cli import cli

if __name__ == "__main__":
    cli()
