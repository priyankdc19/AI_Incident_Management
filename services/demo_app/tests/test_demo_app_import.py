import demo_app


def test_package_imports() -> None:
    assert demo_app.__version__ == "0.1.0"
