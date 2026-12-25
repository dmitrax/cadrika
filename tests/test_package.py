import sys

import cadrika


def test_package_is_installed_on_the_pinned_python():
    assert cadrika.__file__
    assert sys.version_info[:2] == (3, 14)
