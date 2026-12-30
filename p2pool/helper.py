"""Backward-compatible alias for p2pool.dash.helper.

The real implementation lives in p2pool.dash.helper; keeping this module as a
thin re-export avoids two diverging copies of the Dash work/submission logic.
"""
from p2pool.dash.helper import *  # noqa: F401,F403
