"""
This module runs the command-line interface as ``python -m pybls``.

The ``pybls-client`` console script runs the same :func:`pybls.cli.cli`.
"""

from pybls.cli import cli  # For the console script run by ``python -m``

if __name__ == "__main__":
    cli()
