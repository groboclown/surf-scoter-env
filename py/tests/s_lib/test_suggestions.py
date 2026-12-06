#SPDX:MIT
"""Test the suggestions module: the project's suggestions, as the settings file holds them."""
import unittest
from typing import Any, ClassVar

from surf_scoter_lib import settings_file, suggestions
from surf_scoter_lib.user_config import UserConfig


def feature(*provides: str) -> dict[str, Any]:
    return {"name": "x", "file": "/dist/features/x.yaml", "shadows": None, "base": None, "stale": False,
            "data": {"frame": 1, "provides": list(provides), "service": {}}}


def config(runtime: dict[str, Any] | None, features: dict[str, Any] | None = None, *, compose: bool = True) -> UserConfig:
    container: dict[str, Any] = {"dev-container": "dev"}
    if runtime is not None:
        container["runtime"] = runtime
    return UserConfig({
        "current-project-setup": {"container": container, "commands": []},
        **({"compose": {"features": features or {}, "variants": {}, "frame": feature()}} if compose else {}),
    })


class SuggestionsTest(unittest.TestCase):
    """The project file's `container: runtime`, with each feature mapped."""

    FEATURES: ClassVar[dict[str, Any]] = {"gpu-cdi": feature("gpu"), "gpu-nvidia": feature("gpu", "cuda"), "fpga": feature("fpga")}

    def test_proposed(self) -> None:
        cfg = config(
            {"cpus": 8, "environment": {"A": "b"}, "features": ["gpu", "cuda", "fpga", "tpu"]}, self.FEATURES,
        )
        self.assertEqual(suggestions.providers(cfg, "gpu"), ["gpu-cdi", "gpu-nvidia"])
        self.assertEqual(suggestions.proposed(cfg), {
            "cpus": 8, "environment": {"A": "b"},
            # More than one, or none, is null: the developer chooses.
            "features": {"gpu": None, "cuda": "gpu-nvidia", "fpga": "fpga", "tpu": None},
        })

    def test_none(self) -> None:
        self.assertIsNone(suggestions.proposed(config(None)))
        self.assertIsNone(suggestions.proposed(config({})))
        self.assertIsNone(suggestions.proposed(UserConfig({})))
        # Without compose sources, no feature is provided.
        self.assertEqual(suggestions.proposed(config({"features": ["gpu"]}, compose=False)), {"features": {"gpu": None}})

    def test_merge(self) -> None:
        cfg = config({"cpus": 8}, self.FEATURES)
        merged = suggestions.merge("cpus: 2\n", cfg)
        self.assertEqual(settings_file.suggested_in(merged), {"cpus": 8})
        self.assertTrue((merged or "").startswith("cpus: 2\n"))
        # The suggestions withdrawn: yours alone.
        self.assertEqual(suggestions.merge(merged, config(None)), "cpus: 2\n")
        self.assertIsNone(suggestions.merge(None, config(None)))
