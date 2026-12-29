"""Every provider module loads against the installed packages, and a provider
that does not load says why."""
import ast
import importlib
import logging
import pkgutil
import sys
from pathlib import Path

import pytest

import metadatarr.resolve.providers as providers
from metadatarr.resolve.base import ScraperBackedProvider, all_providers

ROOT = Path(__file__).resolve().parent.parent

MODULES = [m.name for m in pkgutil.iter_modules(providers.__path__) if not m.name.startswith("_")]
#: First-party scrapers that pyproject.toml always installs.
CORE_PACKAGES = {"tutubo", "pymetal", "py_bandcamp", "nuvem_de_som", "pyfanedit", "unblock_requests"}
#: Providers that need no key and no optional package.
CORE_PROVIDERS = ["bandcamp", "metal_archives", "pyfanedit", "soundcloud", "youtube", "youtube_music"]


@pytest.mark.parametrize("module", MODULES)
def test_provider_module_imports(module):
    importlib.import_module(f"{providers.__name__}.{module}")


@pytest.mark.parametrize("name", CORE_PROVIDERS)
def test_core_provider_is_available(name):
    assert all_providers()[name].is_available()


def test_names_imported_from_core_packages_exist():
    """Covers the imports inside functions, which no module import runs."""
    missing = []
    for path in [*ROOT.glob("metadatarr/**/*.py"), *ROOT.glob("examples/**/*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.ImportFrom) and node.module
                    and node.module.split(".")[0] in CORE_PACKAGES):
                continue
            module = importlib.import_module(node.module) if importlib.util.find_spec(node.module) else None
            missing += [f"{path.relative_to(ROOT)}: {node.module}.{a.name}" for a in node.names
                        if module is None or not (hasattr(module, a.name)
                                                  or importlib.util.find_spec(f"{node.module}.{a.name}"))]
    assert missing == []


def _load_with(monkeypatch, tmp_path, source: str) -> None:
    """Run the autoloader over one provider module with ``source``."""
    (tmp_path / "fake_provider.py").write_text(source)
    monkeypatch.setattr(providers, "__path__", [str(tmp_path)])
    monkeypatch.delitem(sys.modules, f"{providers.__name__}.fake_provider", raising=False)
    providers._autoload()


@pytest.mark.parametrize("source, level", [
    ("import package_that_is_not_installed", logging.DEBUG),
    ("from mediavocab import name_that_is_gone", logging.WARNING),
    ("import mediavocab.submodule_that_is_gone", logging.WARNING),
])
def test_autoload_reports_why_a_provider_is_missing(monkeypatch, tmp_path, caplog, source, level):
    caplog.set_level(logging.DEBUG, logger="metadatarr.resolve")

    _load_with(monkeypatch, tmp_path, source)

    [record] = [r for r in caplog.records if "fake_provider" in r.getMessage()]
    assert record.levelno == level


def test_broken_client_package_is_a_warning(caplog):
    class Broken(ScraperBackedProvider):
        name = "broken_client"

        @staticmethod
        def client_factory():
            from mediavocab import name_that_is_gone  # noqa: F401

        def _lookup(self, signals):
            return None

    assert not Broken().is_available()
    assert [(r.levelno, "broken_client" in r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, True)]
