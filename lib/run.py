"""Start the package with `python3 -I`: nothing in the checkout or the environment can shadow a module."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cicd_artifacts.__main__ import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
