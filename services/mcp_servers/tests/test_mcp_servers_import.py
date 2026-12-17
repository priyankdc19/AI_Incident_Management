import mcp_servers


def test_package_imports() -> None:
    assert mcp_servers.__version__ == "0.1.0"
