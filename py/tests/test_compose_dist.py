#SPDX:MIT
"""The distribution's frame, variants and features, read by the generator and assembled."""
import itertools
import unittest

from surf_scoter_lib import compose
from surf_scoter_lib.user_config import UserConfig

from .dist_helper import HAVE_GENERATOR, NEEDS_GENERATOR, DistTest

GATEWAYS = ("squid", "seekrit", "envoy")
ENGINES = ("podman", "docker")
VALUES = {
    "firewall-image": "fw", "firewall-name": "h-fr", "gateway-image": "gw", "gateway-name": "h-ng",
    "gateway-config-host": "/r/gateway-config", "gateway-config-container": "/user-space/cfg",
    "gateway-ca-host": "/r/ca", "gateway-ca-cert-host": "/r/ca/cert.pem",
    "dev-image": "dev", "container-name": "h",
    "project-clone-host": "/r/clone", "project-clone-container": "/project",
    "settings-host": "/r/setup", "settings-container": "/setup",
    "persistent-store-container": "/store", "persistent-store-volume": "vol",
    "sshd-port-env": "SSHD_PORT", "sshd-port": "2022", "secret-names": "A B",
}


@unittest.skipUnless(HAVE_GENERATOR, NEEDS_GENERATOR)
class DistComposeTest(DistTest):
    """Each shipped gateway with each engine."""

    def config(self, gateway: str, engine: str) -> UserConfig:
        with (self.home / "setup.yaml").open("a", encoding="utf-8") as out:
            out.write(
                f"dev-env:\n  role-variants:\n    gateway: {gateway}\n"
                f"  values:\n    container-engine: {engine}\n"
            )
        return UserConfig(self.generate("--distribution-dir", str(self.dist)))

    def test_shipped(self) -> None:
        base = (self.home / "setup.yaml").read_text(encoding="utf-8")
        for gateway, engine in itertools.product(GATEWAYS, ENGINES):
            with self.subTest(gateway=gateway, engine=engine):
                (self.home / "setup.yaml").write_text(base, encoding="utf-8")
                config = self.config(gateway, engine)
                # The gateway's settings come from its variant.
                self.assertEqual(config.require_value("dev-env", "network-gateway-name"), gateway)
                assembly = compose.assemble(config)
                self.assertEqual(assembly.findings, [])
                self.assertEqual(assembly.warnings, [])
                rendered = compose.render(assembly.document, VALUES)
                services = rendered["services"]
                dev = services["dev"]
                self.assertEqual(dev["environment"]["SSHD_PORT"], "2022")
                self.assertEqual(dev["environment"]["SCOTER_SECRET_NAMES"], "A B")
                self.assertEqual((dev["cpus"], dev["mem_limit"], dev["pids_limit"]), (4, "8g", 4096))
                self.assertEqual("userns_mode" in dev, engine == "podman")
                self.assertEqual(services["firewall"]["cap_add"], ["NET_ADMIN"])
                self.assertIn("healthcheck", services["firewall"])
                tmpfs = services["gateway"].get("tmpfs", [])
                self.assertEqual(
                    [t.split(":")[0] for t in tmpfs],
                    {"squid": [], "seekrit": ["/run/seekrit"], "envoy": ["/run/envoy"]}[gateway],
                )
                self.assertEqual(rendered["volumes"]["persistent-store"]["name"], "vol")

    def test_features(self) -> None:
        config = self.config("squid", "podman")
        for name, path in (("gpu-nvidia", "deploy"), ("gpu-cdi", "devices")):
            with self.subTest(name=name):
                assembly = compose.assemble(config, [name])
                self.assertIn(path, assembly.document["services"]["dev"])
                self.assertEqual([(f.risk, f.level) for f in assembly.findings], [("devices", 8.0)])
