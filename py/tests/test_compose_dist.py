#SPDX:MIT
"""The distribution's frame, variants and features, read by the generator and assembled.

Each shipped gateway with each engine is compared with its golden file in
`fixtures/compose` (`GATEWAY-ENGINE.json`, rendered with `VALUES`).  After an
intended change to the frame or the variants, write them again with
`SCOTER_UPDATE_FIXTURES=1`, and review the difference.

`legacy-squid-podman.json` is the compose file from before the frame and
variants (`dist-files/defaults/docker-compose.yaml` at 04105c8), with the
`.env` a run wrote filled in from the same values and the old setup's limits.
It's never written again: the default assembly must stay equivalent to it.
"""
import itertools
import json
import os
import unittest
from pathlib import Path

from surf_scoter_lib import compose
from surf_scoter_lib.user_config import UserConfig

from .dist_helper import HAVE_GENERATOR, NEEDS_GENERATOR, DistTest

GATEWAYS = ("squid", "envoy")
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

FIXTURES = Path(__file__).parent / "fixtures" / "compose"
UPDATE_FIXTURES = os.environ.get("SCOTER_UPDATE_FIXTURES") == "1"


def golden(name: str, document: object) -> object:
    """The golden file `name`'s document; written from `document` first with `SCOTER_UPDATE_FIXTURES=1`."""
    path = FIXTURES / name
    if UPDATE_FIXTURES:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def comparable(value: object) -> object:
    """`value` as compose reads it: numbers as their text, and an environment list as a map."""
    if isinstance(value, dict):
        out = {k: comparable(v) for k, v in value.items()}
        env = out.get("environment")
        if isinstance(env, list):
            out["environment"] = dict(str(e).partition("=")[::2] for e in env)
        return out
    if isinstance(value, list):
        return [comparable(v) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value


@unittest.skipUnless(HAVE_GENERATOR, NEEDS_GENERATOR)
class DistComposeTest(DistTest):
    """Each shipped gateway with each engine."""

    # A golden file's whole difference.
    maxDiff = None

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
                    {"squid": [], "envoy": ["/run/envoy"]}[gateway],
                )
                self.assertEqual(rendered["volumes"]["persistent-store"]["name"], "vol")
                self.assertEqual(
                    rendered, golden(f"{gateway}-{engine}.json", rendered),
                    "the assembled compose file changed; if that's intended, run with SCOTER_UPDATE_FIXTURES=1",
                )

    def test_as_before(self) -> None:
        """The default (Squid, Podman) is the compose file from before the variants."""
        rendered = compose.render(compose.assemble(self.config("squid", "podman")).document, VALUES)
        legacy = json.loads((FIXTURES / "legacy-squid-podman.json").read_text(encoding="utf-8"))
        # The intended differences: each gateway variant brings its own
        # tmpfs, so Squid no longer gets the other gateways' (the legacy file
        # still has the since-removed seekrit gateway's); and
        # podman-compose is told not to make a pod, which Podman before 6
        # refuses with `userns_mode`.
        self.assertEqual(
            legacy["services"]["gateway"].pop("tmpfs"),
            ["/run/seekrit:mode=1777,size=65536", "/run/envoy:mode=1777,size=65536"],
        )
        self.assertEqual(rendered.pop("x-podman"), {"in_pod": False})
        self.assertEqual(comparable(rendered), comparable(legacy))

    def test_features(self) -> None:
        config = self.config("squid", "podman")
        for name, path in (("gpu-nvidia", "deploy"), ("gpu-cdi", "devices")):
            with self.subTest(name=name):
                assembly = compose.assemble(config, [name])
                self.assertIn(path, assembly.document["services"]["dev"])
                self.assertEqual([(f.risk, f.level) for f in assembly.findings], [("devices", 8.0)])
