import stale_check


def test_package_imports() -> None:
    assert stale_check.__name__ == "stale_check"
