"""Data Analysis: read-only checks over the program's source files and its own stored state.

Nothing in this package writes to the program's data, and nothing here imports Tkinter.
``engine.run_analysis`` runs every registered check and returns an ``AnalysisReport``;
``gui/tabs/data_analysis_tab.py`` only shows it.
"""
from calculate.analysis.findings import AnalysisReport, Finding, Severity  # noqa: F401
