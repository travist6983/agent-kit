from app import products


def test_module_imports():
    assert hasattr(products, "get_product")
