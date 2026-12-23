from pathlib import Path

import pytest

from cv_stitch.models import load_db, load_rules
from cv_stitch.textutil import Taxonomy

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"


@pytest.fixture(scope="session")
def tax():
    return Taxonomy.load()


@pytest.fixture()
def db():
    return load_db(EX / "resume.yaml")


@pytest.fixture()
def rules():
    return load_rules(EX / "rules.yaml")


@pytest.fixture(scope="session")
def ds_text():
    return (EX / "postings" / "data-scientist-new-grad.txt").read_text()


@pytest.fixture(scope="session")
def hw_text():
    return (EX / "postings" / "hardware-test-rnd.txt").read_text()
