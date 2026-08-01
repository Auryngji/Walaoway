"""Shared test fixtures: the shipped config, with changes where a test needs them."""

import dataclasses
import os

from worker import config

REPO_CONFIG = os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'walaoway.json')

# 29 Sep 2026, 12:00 in Malaysia (04:00 UTC): inside service hours.
NOON_MYT = 1_790_654_400.0


def repo_config():
    return config.load(REPO_CONFIG)


def polling(**changes):
    return dataclasses.replace(repo_config().polling, **changes)
