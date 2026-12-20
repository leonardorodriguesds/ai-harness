"""Carrega um script de bin/, que não tem extensão .py."""
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

sys.dont_write_bytecode = True
BIN = Path(__file__).resolve().parent.parent / "bin"


def carregar(nome):
    loader = importlib.machinery.SourceFileLoader(nome.replace("-", "_"), str(BIN / nome))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod
