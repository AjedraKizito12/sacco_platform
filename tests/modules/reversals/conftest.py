import pytest

pytest.register_assert_rewrite("tests.modules.reversals.scene")

from tests.modules.reversals.scene import books  # noqa: E402, F401
