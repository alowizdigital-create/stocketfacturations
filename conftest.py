"""Réglages communs à toute la suite de tests."""

import pytest


@pytest.fixture(autouse=True)
def _no_network_for_offline_updates(settings):
    """Les tests ne doivent jamais interroger GitHub (mise à jour du logiciel
    hors-ligne, apps.sync.app_update) : désactivé par défaut, réactivé
    explicitement par les tests qui en ont besoin (avec un faux réseau)."""
    settings.OFFLINE_UPDATES_ENABLED = False
    from django.core.cache import cache

    cache.delete("offline_app_manifest")
