"""
Module entry point enabling ``python -m pybls``.

Running the package as a module delegates to :func:`pybls.core.main`, which
launches the Fire-generated command-line interface, the same as the
``pybls-client`` console script.
"""

from __future__ import annotations

from pybls.core import main

if __name__ == "__main__":
    main()
