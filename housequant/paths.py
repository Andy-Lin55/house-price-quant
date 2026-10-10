"""Locate data beside the local project for source and installed-package entry points."""
from pathlib import Path
import os
import sys

def default_project_root(module_file,venv_prefix):
    configured=os.environ.get('HOUSEQUANT_HOME')
    if configured:return Path(configured).expanduser().resolve()
    for candidate in (Path(module_file).resolve().parents[1],Path(venv_prefix).resolve().parent):
        if (candidate/'housequant').is_dir() and (candidate/'pyproject.toml').is_file():return candidate
    return Path.home()/'.local/share/housequant'

ROOT=default_project_root(__file__,sys.prefix)
