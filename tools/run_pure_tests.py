"""Мини-запуск чистых тестов без pytest и без Flask-зависимостей (для среды без интернета)."""
import importlib, sys, traceback, types
from pathlib import Path

root = Path(sys.argv[1]).resolve()
pkg = types.ModuleType("app")
pkg.__path__ = [str(root / "app")]
sys.modules["app"] = pkg
sys.path.insert(0, str(root))

failed = passed = 0
for name in sys.argv[2:]:
    mod = importlib.import_module(f"tests.{name}") if (root / "tests" / "__init__.py").exists() else importlib.import_module(name)
    for attr in sorted(dir(mod)):
        if attr.startswith("test_") and callable(getattr(mod, attr)):
            try:
                getattr(mod, attr)()
                passed += 1
                print("PASS", name, attr)
            except Exception:
                failed += 1
                print("FAIL", name, attr)
                traceback.print_exc()
print(f"\nИтого: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
