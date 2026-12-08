#SPDX:MIT
"""Test assembling the compose file: the rules, the layers, the findings and the policy."""
import copy
import unittest
from collections.abc import Sequence
from typing import Any

from surf_scoter_lib import compose, log
from surf_scoter_lib.compose import ComposeErr, Finding
from surf_scoter_lib.err import ConfigErr
from surf_scoter_lib.user_config import UserConfig

from ..log_capture import capture_log

ENV_RULE = {
    "add": {"environment": {
        "names": "env", "values": "text", "blocked": ["HTTP_PROXY", "SCOTER_*"],
        "risk": {"6.0": ["LD_PRELOAD"]}, "unlisted": 0.0,
    }},
}

FRAME: dict[str, Any] = {
    "version": 1,
    "compose": {
        "services": {
            "firewall": {
                "image": "${run:firewall-image}", "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"],
                "networks": {"isolated": {"aliases": ["gateway"]}, "uplink": {}},
            },
            "gateway": {
                "image": "${run:gateway-image}", "network_mode": "service:firewall",
                "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
            },
            "dev": {
                "image": "${run:dev-image}", "networks": ["isolated"],
                "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
                "environment": ["HTTP_PROXY=http://gateway:3128"],
                "volumes": [{"type": "bind", "source": "${run:project-clone-host}", "target": "/project"}],
            },
        },
        "networks": {"isolated": {"internal": True}, "uplink": {}},
    },
    "options": {"container-engine": {"podman": {"services": {"dev": {"userns_mode": "keep-id"}}}, "docker": {}}},
    "requires": {"firewall": ["healthcheck"]},
    "roles": {
        "firewall": {"healthcheck": {"set": "any"}, "cap_add": {"add": {"enum": ["NET_ADMIN"]}}},
        "gateway": {"mem_limit": {"set": {"range": ["16m", "4g"]}}, "tmpfs": {"add": "text"}},
        "dev": {
            "cpus": {"set": {"range": [0.5, 64]}},
            "mem_limit": {"set": {"range": ["256m", "1t"]}},
            "logging.options.max-size": {"set": {"range": ["1m", "1g"]}},
            "read_only": {"set": {"enum": [True]}},
            "environment": ENV_RULE,
            "volumes": {"add": "any", "risk": {"id": "host-mounts", "level": 5.0}},
            "devices": {"add": "any", "drop": "any", "risk": {"id": "devices", "level": 8.0}},
        },
    },
}

FIREWALL = {"role": "firewall", "frame": 1, "service": {"cap_add": ["NET_ADMIN"], "healthcheck": {"test": ["CMD", "true"]}}}
GATEWAY = {"role": "gateway", "frame": 1, "service": {"mem_limit": "256m", "tmpfs": ["/run/x:mode=1777"]}}
DEV = {
    "role": "dev", "frame": 1,
    "service": {"cpus": 4, "mem_limit": "8g", "logging": {"options": {"max-size": "10m"}}},
    "rules": {
        "cpus": {"set": {"range": [1, 8]}},
        "environment": copy.deepcopy(ENV_RULE),
        "devices": {"add": "any"},
    },
}


def source(name: str, data: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"name": name, "file": f"/dist/{name}.yaml", "data": data, "shadows": None, "base": None,
            "stale": False, **extra}


def config(
    *, frame: dict[str, Any] | None = None, firewall: dict[str, Any] | None = None,
    gateway: dict[str, Any] | None = None, dev: dict[str, Any] | None = None,
    features: dict[str, dict[str, Any]] | None = None, engine: str | None = "podman",
    values: dict[str, Any] | None = None, accepted: list[str] | None = None,
    settings: dict[str, Any] | None = None,
) -> UserConfig:
    return UserConfig({
        **({} if settings is None else {"settings-file": {"file": "/staged/settings.yaml", "contents": settings}}),
        "resolved": {"dev-env": {
            "values": {**({"container-engine": engine} if engine else {}), **(values or {})},
            "value-lists": {"accepted-risks": accepted or []},
        }},
        "compose": {
            "search": ["/home/compose", "/dist"],
            "frame": source("frame", frame or FRAME),
            "variants": {
                "firewall": source("default", firewall or FIREWALL),
                "gateway": source("squid", gateway or GATEWAY),
                "dev": source("default", dev or DEV),
            },
            "features": {name: source(name, data) for name, data in (features or {}).items()},
            "available": {},
        },
    })


def with_dev(**changes: Any) -> dict[str, Any]:
    dev = copy.deepcopy(DEV)
    dev.update(changes)
    return dev


class KindTest(unittest.TestCase):
    """Value kinds, and which is within which."""

    def test_range(self) -> None:
        sizes = compose.parse_kind({"range": ["1m", "1g"]}, "x")
        self.assertIsNone(sizes.problem("10m"))
        self.assertIsNone(sizes.problem("1g"))
        self.assertIsNotNone(sizes.problem("2g"))
        self.assertIsNotNone(sizes.problem("lots"))
        self.assertIsNotNone(sizes.problem(True))
        numbers = compose.parse_kind({"range": [0.5, 8]}, "x")
        self.assertIsNone(numbers.problem(4))
        self.assertIsNone(numbers.problem("2.5"))
        self.assertIsNotNone(numbers.problem(9))
        self.assertTrue(compose.parse_kind({"range": ["2m", "1g"]}, "x").within(sizes))
        self.assertFalse(compose.parse_kind({"range": ["2m", "2g"]}, "x").within(sizes))
        with self.assertRaises(ComposeErr):
            compose.parse_kind({"range": [8, 1]}, "x")

    def test_enum_text_path_any(self) -> None:
        enum = compose.parse_kind({"enum": ["no", True]}, "x")
        self.assertIsNone(enum.problem(True))
        self.assertIsNotNone(enum.problem("true"))
        self.assertIsNotNone(enum.problem(1))
        text, path, any_kind = (compose.parse_kind(k, "x") for k in ("text", "path", "any"))
        self.assertIsNone(path.problem("/a/b"))
        for bad in ["a", "/a/../b", "/a b", "/", "/a/"]:
            self.assertIsNotNone(path.problem(bad), bad)
        self.assertTrue(path.within(text))
        self.assertTrue(text.within(any_kind))
        self.assertFalse(any_kind.within(text))
        self.assertFalse(text.within(path))
        self.assertTrue(compose.parse_kind({"enum": ["/a"]}, "x").within(path))
        self.assertFalse(compose.parse_kind({"enum": ["a"]}, "x").within(path))

    def test_environment(self) -> None:
        env = compose.parse_kind(ENV_RULE["add"], "x")
        if not isinstance(env, compose.EnvironmentKind):
            self.fail(f"not an environment kind: {env}")
        self.assertEqual(env.level("HTTP_PROXY"), 10.0)
        self.assertEqual(env.level("SCOTER_X"), 10.0)
        self.assertEqual(env.level("LD_PRELOAD"), 6.0)
        self.assertEqual(env.level("JAVA_HOME"), 0.0)
        self.assertIsNotNone(env.entry_problem("1X", "y"))
        self.assertIsNotNone(env.entry_problem("X", None))
        self.assertIsNotNone(env.entry_problem("X", {"a": 1}))
        self.assertIsNone(env.entry_problem("X", 3))

        def narrowed(**spec: Any) -> bool:
            return compose.parse_kind({"environment": {**ENV_RULE["add"]["environment"], **spec}}, "x").within(env)

        self.assertTrue(narrowed(unlisted=2.0))
        self.assertTrue(narrowed(blocked=["HTTP_PROXY", "SCOTER_*", "LD_PRELOAD"]))
        self.assertFalse(narrowed(blocked=["HTTP_PROXY"]))
        self.assertFalse(narrowed(risk={"5.0": ["LD_PRELOAD"]}))
        self.assertTrue(narrowed(risk={"7.0": ["LD_PRELOAD"]}))
        self.assertFalse(narrowed(names="text"))
        with self.assertRaises(ComposeErr):
            narrowed(unlisted=-1)

    def test_bad_kinds(self) -> None:
        for bad in ["number", {"range": [1]}, {"enum": []}, {"environment": {"names": "x"}},
                    {"environment": {"risk": {"11": ["A"]}}}, {"environment": {"other": 1}}]:
            with self.subTest(bad=bad), self.assertRaises(ComposeErr):
                compose.parse_kind(bad, "x")


class RuleTest(unittest.TestCase):
    """Rule sets, and narrowing."""

    def test_parse(self) -> None:
        rules = compose.parse_rules(FRAME["roles"]["dev"], "dev")
        self.assertEqual(rules["volumes"].risk, "host-mounts")
        self.assertEqual(rules["volumes"].level, 5.0)
        for bad in [{"x": {}}, {"x": {"risk": {"id": "a", "level": 1}}}, {"x": {"set": "any", "other": 1}},
                    {"x..y": {"set": "any"}}, {"x": {"set": "any", "risk": {"id": "", "level": 1}}},
                    {"x": {"set": "any", "risk": {"id": "a", "level": 10.5}}}]:
            with self.subTest(bad=bad), self.assertRaises(ComposeErr):
                compose.parse_rules(bad, "dev")

    def test_narrowing(self) -> None:
        frame = compose.parse_rules(FRAME["roles"]["dev"], "frame")

        def problems(rules: dict[str, Any]) -> list[str]:
            return compose.narrowing_problems(compose.parse_rules(rules, "v"), frame, "v")

        self.assertEqual(problems(DEV["rules"]), [])
        self.assertEqual(len(problems({"cpus": {"set": {"range": [1, 128]}}})), 1)
        self.assertEqual(len(problems({"cpus": {"add": "any"}})), 1)
        self.assertEqual(len(problems({"privileged": {"set": "any"}})), 1)
        self.assertEqual(len(problems({"volumes": {"add": "any", "risk": {"id": "h", "level": 1.0}}})), 1)
        self.assertEqual(problems({"volumes": {"add": "any", "risk": {"id": "h", "level": 7.0}}}), [])


class AssembleTest(unittest.TestCase):
    """Putting the layers together."""

    def test_default(self) -> None:
        """The skeleton, the option chosen, and each role's variant."""
        assembly = compose.assemble(config())
        services = assembly.document["services"]
        self.assertEqual(services["dev"]["userns_mode"], "keep-id")
        self.assertEqual(services["dev"]["cpus"], 4)
        self.assertEqual(services["dev"]["environment"], {"HTTP_PROXY": "http://gateway:3128"})
        self.assertEqual(services["firewall"]["cap_add"], ["NET_ADMIN"])
        self.assertEqual(services["gateway"]["tmpfs"], ["/run/x:mode=1777"])
        self.assertEqual(assembly.findings, [])
        self.assertEqual(assembly.variants, {"firewall": "default", "gateway": "squid", "dev": "default"})
        # Docker: no keep-id.
        docker = compose.assemble(config(engine="docker"))
        self.assertNotIn("userns_mode", docker.document["services"]["dev"])

    def test_option_unset(self) -> None:
        with self.assertRaisesRegex(ComposeErr, "container-engine"):
            compose.assemble(config(engine=None))
        with self.assertRaisesRegex(ComposeErr, "container-engine"):
            compose.assemble(config(engine="lxc"))

    def test_variant_refused(self) -> None:
        """A variant changes only what the frame's role rules allow, as they allow it."""
        for service in [
            {"privileged": True},
            {"cpus": 512},
            {"read_only": False},
            {"environment": {"HTTP_PROXY": "http://elsewhere"}},
            {"logging": {"driver": "syslog"}},
            {"security_opt": ["seccomp=unconfined"]},
            {"cap_drop": []},
        ]:
            with self.subTest(service=service), self.assertRaises(ComposeErr):
                compose.assemble(config(dev=with_dev(service=service)))

    def test_variant_rules_within_frame(self) -> None:
        with self.assertRaisesRegex(ComposeErr, "rules.cpus"):
            compose.assemble(config(dev=with_dev(rules={"cpus": {"set": {"range": [1, 512]}}})))

    def test_requires(self) -> None:
        firewall = {**FIREWALL, "service": {"cap_add": ["NET_ADMIN"]}}
        with self.assertRaisesRegex(ComposeErr, "healthcheck"):
            compose.assemble(config(firewall=firewall))

    def test_variant_findings(self) -> None:
        """A variant using a risky rule: a finding, with the frame's level."""
        dev = with_dev(service={"volumes": [{"type": "bind", "source": "/home/me/.m2", "target": "/m2"}]})
        assembly = compose.assemble(config(dev=dev))
        self.assertEqual(
            [(f.risk, f.level, f.where, f.layer) for f in assembly.findings],
            [("host-mounts", 5.0, "dev: volumes", "variant dev/default")],
        )
        self.assertEqual(len(assembly.document["services"]["dev"]["volumes"]), 2)

    def test_environment_levels(self) -> None:
        """Environment entries, each at its name's level; a blocked one is a 10.0 finding."""
        dev = with_dev(service={"environment": ["JAVA_HOME=/opt/java", "LD_PRELOAD=/x.so"]})
        findings = compose.assemble(config(dev=dev)).findings
        self.assertEqual([(f.level, f.detail) for f in findings], [(6.0, "sets `LD_PRELOAD`")])
        # A blocked name is a 10.0 finding, which no mode or acceptance lets through.
        blocked = compose.assemble(config(dev=with_dev(service={"environment": {"SCOTER_X": "1"}}))).findings
        self.assertEqual([f.level for f in blocked], [10.0])
        # Changing one the frame set needs `set`, which isn't granted.
        with self.assertRaises(ComposeErr):
            compose.assemble(config(dev=with_dev(service={"environment": {"HTTP_PROXY": "x"}})))

    def test_features(self) -> None:
        """A feature changes `dev` within the variant's rules; its own level raises the findings."""
        features = {
            "gpu": {"frame": 1, "risk-level": 8.5, "service": {"devices": ["nvidia.com/gpu=all"]}},
            "env": {"frame": 1, "service": {"environment": {"JAVA_TOOL_OPTIONS": "-Xmx1g"}}},
            "env-risky": {"frame": 1, "risk-level": 3.0, "service": {"environment": {"JAVA_TOOL_OPTIONS": "-Xmx1g"}}},
            "big": {"frame": 1, "service": {"cpus": 16}},
            "mounts": {"frame": 1, "service": {"volumes": ["/x:/y"]}},
            "other": {"frame": 1, "applies-to": "gateway", "service": {}},
        }
        cfg = config(features=features)
        gpu = compose.assemble(cfg, ["gpu"])
        self.assertEqual(gpu.document["services"]["dev"]["devices"], ["nvidia.com/gpu=all"])
        # The frame's level (8.0) raised by the feature's.
        self.assertEqual([(f.risk, f.level, f.layer) for f in gpu.findings], [("devices", 8.5, "feature gpu")])
        self.assertEqual(compose.assemble(cfg, ["env"]).findings, [])
        risky = compose.assemble(cfg, ["env-risky"]).findings
        self.assertEqual([(f.risk, f.level) for f in risky], [("feature:env-risky", 3.0)])
        for name in ["big", "mounts", "other", "missing"]:
            with self.subTest(name=name), self.assertRaises(ComposeErr):
                compose.assemble(cfg, [name])

    def test_drops(self) -> None:
        features = {"no-dev": {"frame": 1, "drop": {"devices": ["/dev/a"]}}}
        dev = with_dev(service={"devices": ["/dev/a", "/dev/b"]}, rules={"devices": {"add": "any", "drop": "any"}})
        assembly = compose.assemble(config(dev=dev, features=features), ["no-dev"])
        self.assertEqual(assembly.document["services"]["dev"]["devices"], ["/dev/b"])
        refused = {"no-env": {"frame": 1, "drop": {"environment": ["HTTP_PROXY"]}}}
        with self.assertRaisesRegex(ComposeErr, "drop"):
            compose.assemble(config(features=refused), ["no-env"])

    def test_stale(self) -> None:
        cfg = config()
        variants = cfg.raw("compose", "variants")
        if not isinstance(variants, dict):
            self.fail("no variants")
        variants["dev"]["stale"] = True
        variants["dev"]["shadows"] = "/dist/dev/default.yaml"
        warnings = compose.assemble(cfg).warnings
        self.assertEqual(len(warnings), 1)
        self.assertIn("/dist/dev/default.yaml", warnings[0])

    def test_no_sources(self) -> None:
        with self.assertRaisesRegex(ComposeErr, "role-variants"):
            compose.assemble(UserConfig({"resolved": {}}))


# The frame's `dev` rules, and a `dev` variant's, for every settings key.
SETTINGS_FRAME = copy.deepcopy(FRAME)
SETTINGS_FRAME["roles"]["dev"].update({
    "memswap_limit": {"set": {"range": ["256m", "1t"]}},
    "pids_limit": {"set": {"range": [64, 100000]}},
    "shm_size": {"set": {"range": ["64m", "64g"]}},
    "tmpfs": {"add": "any"},
})
SETTINGS_DEV = with_dev(rules={
    "cpus": {"set": {"range": [1, 8]}},
    "mem_limit": {"set": {"range": ["1g", "16g"]}},
    "memswap_limit": {"set": {"range": ["1g", "16g"]}},
    "pids_limit": {"set": {"range": [256, 8192]}},
    "shm_size": {"set": {"range": ["64m", "4g"]}},
    "read_only": {"set": {"enum": [True]}},
    "tmpfs": {"add": "any"},
    "environment": {"add": {"environment": {
        "names": "env", "values": "text", "blocked": ["HTTP_PROXY", "SCOTER_*"],
        "risk": {"6.0": ["LD_PRELOAD"]}, "unlisted": 2.0,
    }}},
    "devices": {"add": "any", "risk": {"id": "devices", "level": 8.0}},
})
GPU = {"frame": 1, "risk-level": 8.0, "service": {"devices": ["/dev/nvidia0"]}}


def with_settings(settings: dict[str, Any], **extra: Any) -> UserConfig:
    return config(frame=SETTINGS_FRAME, dev=SETTINGS_DEV, settings=settings, **extra)


class SettingsTest(unittest.TestCase):
    """The settings file's values, applied to `dev` within the `dev` variant's rules."""

    def test_service(self) -> None:
        self.assertEqual(
            compose.settings_service({
                "cpus": 2, "mem-limit": "4g", "pids-limit": 512, "shm-size": "1g", "read-only-root": True,
                "environment": {"A": "b"}, "tmpfs": [{"path": "/scratch", "size": "1g"}, {"path": "/t", "size": 2048.0}],
                "roles": {"gateway": "envoy"}, "features": ["gpu"], "accepted-risks": ["devices"],
            }),
            {
                "cpus": 2, "mem_limit": "4g", "memswap_limit": "4g", "pids_limit": 512, "shm_size": "1g",
                "read_only": True, "environment": {"A": "b"}, "tmpfs": ["/scratch:size=1g", "/t:size=2048"],
            },
        )
        self.assertEqual(compose.settings_service({"read-only-root": False, "environment": {}}), {})

    def test_applied(self) -> None:
        assembly = compose.assemble(with_settings({
            "cpus": 6, "mem-limit": "12g", "shm-size": "2g", "read-only-root": True,
            "tmpfs": [{"path": "/scratch", "size": "1g"}],
        }))
        dev = assembly.document["services"]["dev"]
        self.assertEqual((dev["cpus"], dev["mem_limit"], dev["memswap_limit"]), (6, "12g", "12g"))
        self.assertEqual((dev["shm_size"], dev["read_only"], dev["tmpfs"]), ("2g", True, ["/scratch:size=1g"]))
        self.assertEqual(assembly.findings, [])

    def test_outside_the_rules(self) -> None:
        for settings, expected in [
            ({"cpus": 12}, "cpus"),
            ({"mem-limit": "64g"}, "mem_limit"),
            ({"environment": {"HTTP_PROXY": "http://elsewhere"}}, "HTTP_PROXY"),
        ]:
            with self.subTest(settings=settings), self.assertRaisesRegex(ComposeErr, expected) as raised:
                compose.assemble(with_settings(settings))
            self.assertIn("settings /staged/settings.yaml", str(raised.exception))
        # A variant with no rules for them: nothing may change.
        with self.assertRaisesRegex(ComposeErr, "shm_size"):
            compose.assemble(config(settings={"shm-size": "1g"}))

    def test_findings_and_accepted(self) -> None:
        cfg = with_settings({"environment": {"MAVEN_OPTS": "-X", "LD_PRELOAD": "/x.so"}, "accepted-risks": ["environment"]},
                            accepted=["devices"])
        assembly = compose.assemble(cfg)
        self.assertEqual(
            sorted((f.risk, f.level, f.layer) for f in assembly.findings),
            [("environment", 2.0, "settings /staged/settings.yaml"), ("environment", 6.0, "settings /staged/settings.yaml")],
        )
        self.assertEqual(compose.accepted_risks(cfg), {"devices", "environment"})
        self.assertEqual(compose.accepted_risks(config()), set())

    def test_features(self) -> None:
        """The settings file's features come first; `--feature` adds to them."""
        cfg = with_settings({"features": ["gpu"]}, features={"gpu": GPU, "other": GPU})
        assembly = compose.assemble(cfg)
        self.assertEqual(assembly.features, ["gpu"])
        self.assertEqual(assembly.document["services"]["dev"]["devices"], ["/dev/nvidia0"])
        self.assertEqual([(f.risk, f.level) for f in assembly.findings], [("devices", 8.0)])
        self.assertEqual(compose.assemble(cfg, ["other", "gpu"]).features, ["gpu", "other"])
        with self.assertRaisesRegex(ComposeErr, "No feature `nope`"):
            compose.assemble(with_settings({"features": ["nope"]}))


GPU_A = {**GPU, "provides": ["gpu"]}


class SuggestionsTest(unittest.TestCase):
    """The project's suggestions (the settings file's `suggested`), each applied on its own."""

    def statuses(self, assembly: compose.Assembly) -> dict[str, tuple[str, str]]:
        return {s.item: (s.status, s.detail) for s in assembly.suggestions}

    def test_applied(self) -> None:
        assembly = compose.assemble(with_settings(
            {"suggested": {
                "cpus": 6, "mem-limit": "12g", "pids-limit": 4096, "shm-size": "2g", "read-only-root": True,
                "environment": {"MAVEN_OPTS": "-X"}, "tmpfs": [{"path": "/scratch", "size": "1g"}],
                "features": {"gpu": "gpu-a"},
            }},
            features={"gpu-a": GPU_A},
        ))
        dev = assembly.document["services"]["dev"]
        self.assertEqual((dev["cpus"], dev["mem_limit"], dev["memswap_limit"], dev["pids_limit"]), (6, "12g", "12g", 4096))
        self.assertEqual((dev["shm_size"], dev["read_only"], dev["tmpfs"]), ("2g", True, ["/scratch:size=1g"]))
        self.assertEqual(dev["environment"]["MAVEN_OPTS"], "-X")
        self.assertEqual(dev["devices"], ["/dev/nvidia0"])
        self.assertEqual({k: v[0] for k, v in self.statuses(assembly).items()}, {
            k: compose.APPLIED for k in (
                "cpus", "mem-limit", "pids-limit", "shm-size", "read-only-root",
                "environment:MAVEN_OPTS", "tmpfs:/scratch", "features:gpu",
            )
        })
        self.assertEqual(assembly.features, ["gpu-a"])
        # Each finding names the suggestion that made it.
        self.assertEqual(
            sorted((f.risk, f.layer) for f in assembly.findings),
            [("devices", "suggested feature gpu-a"), ("environment", "suggested environment:MAVEN_OPTS")],
        )

    def test_yours_win(self) -> None:
        assembly = compose.assemble(with_settings(
            {
                "cpus": 2, "environment": {"A": "mine"}, "tmpfs": [{"path": "/t", "size": "2g"}], "features": ["gpu-a"],
                "suggested": {
                    "cpus": 6, "environment": {"A": "theirs", "B": "b"}, "tmpfs": [{"path": "/t", "size": "1g"}],
                    "features": {"gpu": "gpu-b"},
                },
            },
            features={"gpu-a": GPU_A, "gpu-b": {**GPU_A, "service": {"devices": ["/dev/other"]}}},
        ))
        dev = assembly.document["services"]["dev"]
        self.assertEqual((dev["cpus"], dev["environment"]["A"], dev["tmpfs"]), (2, "mine", ["/t:size=2g"]))
        self.assertEqual(dev["environment"]["B"], "b")
        self.assertEqual(dev["devices"], ["/dev/nvidia0"])
        statuses = self.statuses(assembly)
        for item in ("cpus", "environment:A", "tmpfs:/t", "features:gpu"):
            self.assertEqual(statuses[item][0], compose.YOURS, item)
        self.assertEqual(statuses["environment:B"][0], compose.APPLIED)

    def test_declined_unmapped_and_refused(self) -> None:
        assembly = compose.assemble(with_settings(
            {
                "declined": ["read-only-root", "environment:LD_PRELOAD"],
                "suggested": {
                    "read-only-root": True, "cpus": 12, "mem-limit": "8g",
                    "environment": {"LD_PRELOAD": "/x.so", "HTTP_PROXY": "http://elsewhere"},
                    "features": {"gpu": None, "fpga": "missing"},
                },
            },
        ))
        statuses = self.statuses(assembly)
        self.assertEqual(statuses["read-only-root"][0], compose.DECLINED)
        self.assertEqual(statuses["environment:LD_PRELOAD"][0], compose.DECLINED)
        self.assertEqual(statuses["features:gpu"][0], compose.UNMAPPED)
        self.assertEqual(statuses["cpus"][0], compose.REFUSED)
        self.assertIn("cpus", statuses["cpus"][1])
        self.assertEqual(statuses["environment:HTTP_PROXY"][0], compose.REFUSED)
        self.assertEqual(statuses["features:fpga"], (compose.REFUSED, "no feature `missing` for `dev`"))
        # The rest still apply; a refused one changes nothing.
        self.assertEqual(statuses["mem-limit"][0], compose.APPLIED)
        dev = assembly.document["services"]["dev"]
        self.assertEqual((dev["cpus"], dev["mem_limit"]), (4, "8g"))
        self.assertNotIn("read_only", dev)
        self.assertEqual(dev["environment"], {"HTTP_PROXY": "http://gateway:3128"})
        self.assertEqual(assembly.findings, [])
        self.assertEqual(
            [str(s) for s in assembly.suggestions[:2]],
            ["cpus = `12`: refused (`dev: cpus` must be from 1 to 8 (the `dev` variant's rules))",
             "mem-limit = `8g`: applied"],
        )

    def test_none(self) -> None:
        self.assertEqual(compose.assemble(with_settings({"cpus": 2})).suggestions, [])
        self.assertEqual(compose.assemble(config()).suggestions, [])


class FrameCheckTest(unittest.TestCase):
    """The hard-coded check on the assembled document."""

    def document(self) -> dict[str, Any]:
        return copy.deepcopy(compose.assemble(config()).document)

    def test_default_passes(self) -> None:
        self.assertEqual(compose.frame_check(self.document()), [])

    def test_breaks(self) -> None:
        def broken(change: Any) -> list[Finding]:
            document = self.document()
            change(document)
            return compose.frame_check(document)

        services = "services"
        for change in [
            lambda d: d["networks"]["isolated"].update(internal=False),
            lambda d: d[services]["dev"].update(networks=["isolated", "uplink"]),
            lambda d: d[services]["gateway"].pop("network_mode"),
            lambda d: d[services]["dev"].update(cap_drop=[]),
            lambda d: d[services]["firewall"].update(security_opt=[]),
            lambda d: d[services]["dev"].update(ports=["22:22"]),
            lambda d: d[services]["dev"].update(privileged=True),
            lambda d: d[services]["dev"].update(pid="host"),
            lambda d: d[services]["dev"].update(network_mode="host"),
            lambda d: d[services]["dev"]["volumes"].append("/var/run/docker.sock:/var/run/docker.sock"),
            lambda d: d[services]["gateway"].update(volumes=[{"source": "/run/user/1000/podman/podman.sock"}]),
        ]:
            findings = broken(change)
            self.assertTrue(findings, change)
            self.assertTrue(all(f.level == compose.FRAME_CHECK_LEVEL and f.layer == "frame" for f in findings))


class RenderTest(unittest.TestCase):
    """Filling in the run's values."""

    def test_render(self) -> None:
        document = {"a": "${run:dev-image}", "b": ["x$y", {"${run:sshd-port-env}": "${run:sshd-port}"}], "c": 3}
        values = {"dev-image": "img$1", "sshd-port-env": "PORT", "sshd-port": "22"}
        self.assertEqual(
            compose.render(document, values),
            {"a": "img$$1", "b": ["x$$y", {"PORT": "22"}], "c": 3},
        )

    def test_refused(self) -> None:
        with self.assertRaisesRegex(ComposeErr, "isn't a value"):
            compose.render({"a": "${run:home}"}, {})
        with self.assertRaisesRegex(ComposeErr, "No value"):
            compose.render({"a": "${run:dev-image}"}, {})
        with self.assertRaisesRegex(ComposeErr, "Not run values"):
            compose.render({}, {"home": "/x"})
        with self.assertRaisesRegex(ComposeErr, "control"):
            compose.render({"a": "${run:dev-image}"}, {"dev-image": "a\nb"})


class PolicyTest(unittest.TestCase):
    """What the policy mode does with the findings."""

    FINDINGS = (Finding("devices", 8.0, "dev: devices", "feature gpu"),)

    def check(self, findings: Sequence[Finding], mode: str, accepted: set[str] | None = None,
              answer: str = "", terminal: bool = True) -> tuple[bool, str, list[str]]:
        asked: list[str] = []

        def ask(prompt: str) -> str:
            asked.append(prompt)
            return answer

        with capture_log(log.LEVEL[0]) as (out, err):
            result = compose.check_policy(findings, mode, accepted or set(), ask=ask, can_ask=lambda: terminal)
        return result, err.getvalue() + out.getvalue(), asked

    def test_modes(self) -> None:
        self.assertEqual(self.check([], compose.MODE_STOP)[0], True)
        ok, out, _ = self.check(self.FINDINGS, compose.MODE_WARN)
        self.assertTrue(ok)
        self.assertIn("devices", out)
        self.assertFalse(self.check(self.FINDINGS, compose.MODE_STOP)[0])
        ok, out, asked = self.check(self.FINDINGS, compose.MODE_PROMPT)
        self.assertFalse(ok)
        self.assertEqual(len(asked), 1)
        self.assertIn("devices", out)
        self.assertTrue(self.check(self.FINDINGS, compose.MODE_PROMPT, answer="y")[0])
        ok, out, asked = self.check(self.FINDINGS, compose.MODE_PROMPT, answer="y", terminal=False)
        self.assertFalse(ok)
        self.assertEqual(asked, [])
        self.assertIn("no terminal", out)

    def test_warn_quiet_at_error_level(self) -> None:
        old = log.set_level(log.ERROR)
        try:
            ok, out, _ = self.check(self.FINDINGS, compose.MODE_WARN)
        finally:
            log.set_level(old)
        self.assertTrue(ok)
        self.assertEqual(out, "")

    def test_accepted_and_blocked(self) -> None:
        self.assertTrue(self.check(self.FINDINGS, compose.MODE_STOP, {"devices"})[0])
        blocked = [Finding("env", 10.0, "dev: environment", "variant dev/default")]
        self.assertFalse(self.check(blocked, compose.MODE_WARN, {"env"})[0])

    def test_mode_setting(self) -> None:
        self.assertEqual(compose.policy_mode(config()), compose.MODE_PROMPT)
        self.assertEqual(compose.policy_mode(config(values={"policy-mode": "warn"})), compose.MODE_WARN)
        self.assertEqual(compose.policy_mode(config(values={"policy-mode": "warn"}), "stop"), compose.MODE_STOP)
        with self.assertRaises(ConfigErr):
            compose.policy_mode(config(values={"policy-mode": "maybe"}))
        self.assertEqual(compose.accepted_risks(config(accepted=["devices"])), {"devices"})


if __name__ == "__main__":
    unittest.main()
