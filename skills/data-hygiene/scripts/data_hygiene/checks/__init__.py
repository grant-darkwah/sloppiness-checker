"""The checks. Importing this package registers every one of them."""

from . import (  # noqa: F401
    airflow,
    client_documents,
    dbt,
    documents,
    evidence,
    governance,
    limits,
    python_code,
    repository,
    shell,
    sql,
    structure,
)
from .registry import CHECKS, covered_rules, run_checks

__all__ = ["CHECKS", "covered_rules", "run_checks"]
