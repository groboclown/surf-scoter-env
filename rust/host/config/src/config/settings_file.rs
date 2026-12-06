//! The settings file: your own settings for one configuration's dev
//! environment (`settings.yaml`, beside the configuration's `files/` and its
//! host file).
//!
//! ```yaml
//! roles:                      # the variant for a role, in place of `dev-env: role-variants`'
//!   gateway: envoy
//! cpus: 8                     # the `dev` service's values, within the `dev` variant's rules
//! mem-limit: 12g              # `mem_limit` and `memswap_limit`
//! pids-limit: 8192
//! shm-size: 2g
//! read-only-root: true        # `read_only`
//! environment:
//!   JAVA_TOOL_OPTIONS: "-Xmx12g"
//! tmpfs:
//!   - {path: /scratch, size: 1g}
//! features: [gpu-nvidia]      # features (`features/NAME.yaml`) added to the `dev` service
//! accepted-risks: [devices]   # risks this configuration's runs accept
//! declined: [read-only-root, "environment:JAVA_TOOL_OPTIONS"]   # suggestions you refuse
//! # ---- (the marker line) ----
//! suggested:                  # the project's suggestions, which the tools write
//!   cpus: 4
//!   features: {gpu: null}     # each suggested feature, and the feature file chosen for it
//! ```
//!
//! It's yours, never the project's: it's kept with the configuration, never
//! pushed, and changed only through `scoter unlock` and `scoter lock`.  Every
//! key may be left out; an empty file changes nothing.  `suggested` is the
//! project's suggestions (its project file's `container: runtime`), which a
//! pull, a lock and a review write again below a marker line; your own values,
//! above it, win, and `declined` refuses one.
//!
//! The generator reads the file it's given (`--settings-file`), checks each
//! value's shape, and keeps it in the universal configuration file's
//! `settings-file`.  `roles` takes effect as the setup is read (`system`), so
//! the chosen variants' settings, the checks and the run all follow it; the
//! rest is applied, and checked against the variants' rules, as `scoter run`
//! assembles the compose file (`compose.py`).  The project file's
//! `container: runtime` is checked here too (`check_runtime`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde_json::{Map, Value as Json};

use super::compose;
use super::dev_env::container_path_problem;
use super::read;
use super::{ConfigError, child_key, index_key};

/// The largest settings file read.
pub const MAX_FILE_BYTES: u64 = 64 * 1024;
/// The roles a settings file can choose a variant for.
pub const ROLES: [&str; 3] = ["firewall", "gateway", "dev"];
/// The `dev` service's values: yours, or the project's suggestions.
pub const VALUE_KEYS: [&str; 8] = [
    "cpus",
    "mem-limit",
    "pids-limit",
    "shm-size",
    "read-only-root",
    "environment",
    "tmpfs",
    "features",
];
/// The values a suggestion of one item is named by, in `declined`.
pub const SCALAR_KEYS: [&str; 5] = [
    "cpus",
    "mem-limit",
    "pids-limit",
    "shm-size",
    "read-only-root",
];
/// The settings file's keys besides `VALUE_KEYS`.
pub const OWN_KEYS: [&str; 4] = ["roles", "accepted-risks", "declined", "suggested"];
const TMPFS_KEYS: [&str; 2] = ["path", "size"];

/// Whose values are checked: they differ only in `features`, and in text.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Values {
    /// Yours: `features` is a list of feature files.
    Yours,
    /// The settings file's `suggested`: `features` maps each suggested
    /// feature to the feature file chosen for it, or null.
    Suggested,
    /// The project file's `container: runtime`: `features` is a list of the
    /// names features provide, and no text may have a `$`.
    Project,
}

/// The settings file, checked.
#[derive(Debug, Clone, PartialEq)]
pub struct SettingsFile {
    /// The file it came from.
    pub file: PathBuf,
    /// Its contents, as JSON (an empty file is an empty mapping).
    pub contents: Json,
    /// The variant chosen for each role it names.
    pub roles: BTreeMap<String, String>,
}

/// Read the settings file `file`: a regular file (never through a symlink),
/// within the size limit, YAML without tags or merge keys.
pub fn read(file: &Path) -> Result<SettingsFile, Vec<ConfigError>> {
    let error = |key: &str, message: String| ConfigError::new(Some(file), key, message);
    let text = read::read_regular_file_to(file, MAX_FILE_BYTES).map_err(|m| vec![error("", m)])?;
    let value = read::parse_yaml(&text).map_err(|m| vec![error("", m)])?;
    let mut problems = read::tag_errors(&value);
    compose::merge_keys(&value, "", &mut problems);
    if !problems.is_empty() {
        return Err(problems
            .into_iter()
            .map(|(key, message)| error(&key, message))
            .collect());
    }
    let mut errors = Vec::new();
    let contents = crate::universal::yaml_to_json(&value, file, "", &mut errors);
    if !errors.is_empty() {
        return Err(errors);
    }
    parse(contents, file)
}

/// Check settings file `contents` (as JSON), from `file`.
pub fn parse(contents: Json, file: &Path) -> Result<SettingsFile, Vec<ConfigError>> {
    let contents = match contents {
        Json::Null => Json::Object(Map::new()),
        other => other,
    };
    let error = |key: &str, message: String| ConfigError::new(Some(file), key, message);
    let Json::Object(map) = &contents else {
        return Err(vec![error(
            "",
            "must be a mapping of settings (or empty)".to_string(),
        )]);
    };
    let mut problems: Vec<(String, String)> = Vec::new();
    let mut roles = BTreeMap::new();
    for (key, value) in map {
        match key.as_str() {
            "roles" => roles = role_map(value, &mut problems),
            "accepted-risks" => risk_ids(value, &mut problems),
            "declined" => declined(value, &mut problems),
            "suggested" => values(value, "suggested", Values::Suggested, &mut problems),
            _ if !check_value(key, value, key, Values::Yours, &mut problems) => problems.push((
                key.clone(),
                format!(
                    "unknown key; a settings file has {}, {}",
                    VALUE_KEYS.join(", "),
                    OWN_KEYS.join(", ")
                ),
            )),
            _ => {}
        }
    }
    if problems.is_empty() {
        Ok(SettingsFile {
            file: file.to_path_buf(),
            contents,
            roles,
        })
    } else {
        Err(problems
            .into_iter()
            .map(|(key, message)| error(&key, message))
            .collect())
    }
}

/// The problems with a project file's `container: runtime` (as JSON), at
/// `at`: the project's suggestions for the `dev` service, each key one of
/// `VALUE_KEYS`, `features` the names features provide, and no `$` in text.
pub fn check_runtime(value: &Json, at: &str) -> Vec<(String, String)> {
    let mut problems = Vec::new();
    values(value, at, Values::Project, &mut problems);
    problems
}

impl SettingsFile {
    /// As the universal configuration file's `settings-file`.
    pub fn to_universal(&self) -> Json {
        serde_json::json!({
            "file": self.file.display().to_string(),
            "contents": self.contents,
        })
    }
}

/// A mapping of `VALUE_KEYS` values, at `at`.
fn values(value: &Json, at: &str, whose: Values, problems: &mut Vec<(String, String)>) {
    let Json::Object(map) = value else {
        problems.push((
            at.to_string(),
            format!("must be a mapping of {}", VALUE_KEYS.join(", ")),
        ));
        return;
    };
    for (key, value) in map {
        let here = child_key(at, key);
        if !check_value(key, value, &here, whose, problems) {
            problems.push((
                here,
                format!("unknown key; there are {}", VALUE_KEYS.join(", ")),
            ));
        }
    }
}

/// Check `value`, one of `VALUE_KEYS`' (`key`), at `at`; false when `key`
/// isn't one.
fn check_value(
    key: &str,
    value: &Json,
    at: &str,
    whose: Values,
    problems: &mut Vec<(String, String)>,
) -> bool {
    let mut problem = |message: &str| problems.push((at.to_string(), message.to_string()));
    match key {
        "cpus" => {
            if !value.as_f64().is_some_and(|n| n > 0.0 && n.is_finite()) {
                problem("must be a number above 0");
            }
        }
        "mem-limit" | "shm-size" => {
            if !is_size_value(value) {
                problem(SIZE_PROBLEM);
            }
        }
        "pids-limit" => {
            if !value.as_u64().is_some_and(|n| n > 0) {
                problem("must be a whole number above 0");
            }
        }
        "read-only-root" => {
            if !value.is_boolean() {
                problem("must be `true` or `false`");
            }
        }
        "environment" => environment(value, at, whose == Values::Project, problems),
        "tmpfs" => tmpfs(value, at, problems),
        "features" if whose == Values::Suggested => chosen_features(value, at, problems),
        "features" => {
            let what = if whose == Values::Project {
                "a name a feature provides"
            } else {
                "a feature's name"
            };
            names(value, at, what, problems)
        }
        _ => return false,
    }
    true
}

/// `roles`: each of `ROLES` to a variant's name.
fn role_map(value: &Json, problems: &mut Vec<(String, String)>) -> BTreeMap<String, String> {
    let mut roles = BTreeMap::new();
    let Json::Object(map) = value else {
        problems.push((
            "roles".to_string(),
            format!("must map a role ({}) to its variant", ROLES.join(", ")),
        ));
        return roles;
    };
    for (role, name) in map {
        let at = child_key("roles", role);
        if !ROLES.contains(&role.as_str()) {
            problems.push((
                at,
                format!("isn't a role; the roles are {}", ROLES.join(", ")),
            ));
            continue;
        }
        match name.as_str() {
            Some(name) => match compose::name_problem(name) {
                Some(problem) => problems.push((at, problem)),
                None => {
                    roles.insert(role.clone(), name.to_string());
                }
            },
            None => problems.push((at, "must be a variant's name".to_string())),
        }
    }
    roles
}

const SIZE_PROBLEM: &str = "must be a size, such as `512m` or `2g`";

/// Whether `value` is a size: a whole number of bytes, or a number with a
/// unit (`64m`, `1.5g`, `512kb`), as `compose.py` reads them.
fn is_size_value(value: &Json) -> bool {
    match value {
        Json::Number(n) => n.as_f64().is_some_and(|n| n > 0.0),
        Json::String(s) => is_size(s),
        _ => false,
    }
}

/// A size as text: digits, an optional fraction, and an optional unit, with
/// no spaces, as compose takes it.
fn is_size(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    let unitless = lower.strip_suffix('b').unwrap_or(&lower);
    let number = unitless
        .strip_suffix(['k', 'm', 'g', 't'])
        .unwrap_or(unitless);
    let mut parts = number.splitn(2, '.');
    let whole = parts.next().unwrap_or("");
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    digits(whole)
        && parts.next().is_none_or(digits)
        && number.bytes().any(|b| b != b'0' && b != b'.')
}

/// `environment`: a mapping of variable names to text, without control
/// characters (nor, from a project, a `$`).
fn environment(value: &Json, at: &str, no_dollar: bool, problems: &mut Vec<(String, String)>) {
    let Json::Object(map) = value else {
        problems.push((
            at.to_string(),
            "must map each variable's name to its value".to_string(),
        ));
        return;
    };
    for (name, text) in map {
        let here = child_key(at, name);
        if !is_env_name(name) {
            problems.push((
                here,
                "must be a variable name: letters, digits and `_`, not starting with a digit"
                    .to_string(),
            ));
            continue;
        }
        match text {
            Json::String(s) if s.chars().any(char::is_control) => {
                problems.push((here, "can't have control characters".to_string()))
            }
            Json::String(s) if no_dollar && s.contains('$') => problems.push((
                here,
                "can't have a `$`: a project's suggestion is taken as written".to_string(),
            )),
            Json::String(_) => {}
            _ => problems.push((here, "must be text; quote it".to_string())),
        }
    }
}

fn is_env_name(name: &str) -> bool {
    let mut chars = name.chars();
    chars
        .next()
        .is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
        && chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// `tmpfs`: a list of `{path, size}`, each path a container path.
fn tmpfs(value: &Json, at: &str, problems: &mut Vec<(String, String)>) {
    let Json::Array(items) = value else {
        problems.push((
            at.to_string(),
            "must be a list of `{path, size}`".to_string(),
        ));
        return;
    };
    let mut seen = Vec::new();
    for (i, item) in items.iter().enumerate() {
        let here = index_key(at, i);
        let Json::Object(map) = item else {
            problems.push((here, "must be `{path, size}`".to_string()));
            continue;
        };
        for key in map.keys().filter(|k| !TMPFS_KEYS.contains(&k.as_str())) {
            problems.push((child_key(&here, key), "unknown key".to_string()));
        }
        match map.get("path").and_then(Json::as_str) {
            Some(path) => {
                if let Some(problem) = container_path_problem(path) {
                    problems.push((child_key(&here, "path"), problem));
                } else if seen.contains(&path) {
                    problems.push((child_key(&here, "path"), "is listed twice".to_string()));
                }
                seen.push(path);
            }
            None => problems.push((
                child_key(&here, "path"),
                "must be a container path".to_string(),
            )),
        }
        match map.get("size") {
            Some(size) if is_size_value(size) => {}
            Some(_) => problems.push((child_key(&here, "size"), SIZE_PROBLEM.to_string())),
            None => problems.push((
                child_key(&here, "size"),
                "must be a size, such as `1g`".to_string(),
            )),
        }
    }
}

/// A list of names, each as `compose::name_problem` allows.
fn names(value: &Json, at: &str, what: &str, problems: &mut Vec<(String, String)>) {
    let Json::Array(items) = value else {
        problems.push((at.to_string(), format!("must be a list, each {what}")));
        return;
    };
    for (i, item) in items.iter().enumerate() {
        let here = index_key(at, i);
        match item.as_str() {
            Some(name) => {
                if let Some(problem) = compose::name_problem(name) {
                    problems.push((here, problem));
                }
            }
            None => problems.push((here, format!("must be {what}"))),
        }
    }
}

/// `suggested.features`: each suggested feature's name to the feature file
/// chosen for it, or null when none is.
fn chosen_features(value: &Json, at: &str, problems: &mut Vec<(String, String)>) {
    let Json::Object(map) = value else {
        problems.push((
            at.to_string(),
            "must map each suggested feature to the feature chosen for it, or null".to_string(),
        ));
        return;
    };
    for (name, chosen) in map {
        let here = child_key(at, name);
        if let Some(problem) = compose::name_problem(name) {
            problems.push((here, problem));
            continue;
        }
        match chosen {
            Json::Null => {}
            Json::String(file) => {
                if let Some(problem) = compose::name_problem(file) {
                    problems.push((here, problem));
                }
            }
            _ => problems.push((here, "must be a feature's name, or null".to_string())),
        }
    }
}

/// `declined`: the suggestions you refuse, each by its item: one of
/// `SCALAR_KEYS`, `environment:NAME`, `tmpfs:PATH` or `features:NAME`.
fn declined(value: &Json, problems: &mut Vec<(String, String)>) {
    const KEY: &str = "declined";
    let Json::Array(items) = value else {
        problems.push((KEY.to_string(), "must be a list of suggestions".to_string()));
        return;
    };
    for (i, item) in items.iter().enumerate() {
        let problem = match item.as_str() {
            None => Some("must be a suggestion, such as `cpus` or `environment:NAME`".to_string()),
            Some(item) => item_problem(item),
        };
        if let Some(problem) = problem {
            problems.push((index_key(KEY, i), problem));
        }
    }
}

/// Why `item` doesn't name a suggestion.
fn item_problem(item: &str) -> Option<String> {
    if SCALAR_KEYS.contains(&item) {
        return None;
    }
    let shape = || {
        format!(
            "must name a suggestion: one of {}, or `environment:NAME`, `tmpfs:PATH` or `features:NAME`",
            SCALAR_KEYS.join(", ")
        )
    };
    match item.split_once(':') {
        Some(("environment", name)) if is_env_name(name) => None,
        Some(("tmpfs", path)) => container_path_problem(path),
        Some(("features", name)) => compose::name_problem(name),
        _ => Some(shape()),
    }
}

/// `accepted-risks`: risk ids, as the rules name them (`devices`,
/// `feature:gpu-nvidia`).
fn risk_ids(value: &Json, problems: &mut Vec<(String, String)>) {
    const KEY: &str = "accepted-risks";
    let Json::Array(items) = value else {
        problems.push((KEY.to_string(), "must be a list of risk ids".to_string()));
        return;
    };
    for (i, item) in items.iter().enumerate() {
        let ok = item.as_str().is_some_and(|id| {
            !id.is_empty()
                && id.len() <= 128
                && id.bytes().all(|b| {
                    b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b':' | b'/')
                })
        });
        if !ok {
            problems.push((
                index_key(KEY, i),
                "must be a risk id, as `scoter compose check` names it".to_string(),
            ));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::testing::TempDir;
    use std::fs;

    fn problems(text: &str) -> Vec<String> {
        let dir = TempDir::new();
        let file = dir.path().join("settings.yaml");
        fs::write(&file, text).unwrap();
        match read(&file) {
            Ok(_) => Vec::new(),
            Err(errors) => errors.iter().map(|e| e.to_string()).collect(),
        }
    }

    #[test]
    fn reads_every_key() {
        let dir = TempDir::new();
        let file = dir.path().join("settings.yaml");
        fs::write(
            &file,
            "# mine\nroles: {gateway: envoy, dev: big-iron}\ncpus: 1.5\nmem-limit: 12g\n\
             pids-limit: 8192\nshm-size: 2147483648\nread-only-root: true\n\
             environment: {JAVA_TOOL_OPTIONS: \"-Xmx12g\", _X: ''}\n\
             tmpfs: [{path: /scratch, size: 1g}]\nfeatures: [gpu-nvidia]\n\
             accepted-risks: [devices, 'feature:gpu-nvidia']\n\
             declined: [read-only-root, 'environment:A_B', 'tmpfs:/x', 'features:gpu']\n\
             suggested:\n  cpus: 4\n  environment: {A: '$HOME'}\n  features: {gpu: null, fpga: fpga-x}\n",
        )
        .unwrap();
        let settings = read(&file).unwrap();
        assert_eq!(settings.contents["suggested"]["features"]["fpga"], "fpga-x");
        assert_eq!(settings.roles["gateway"], "envoy");
        assert_eq!(settings.roles["dev"], "big-iron");
        assert_eq!(settings.contents["cpus"], 1.5);
        assert_eq!(settings.contents["tmpfs"][0]["path"], "/scratch");
        assert_eq!(settings.to_universal()["file"], file.display().to_string());
    }

    /// As `settings_file.with_suggested` writes it: the suggestions as one
    /// JSON value, its later lines indented.
    #[test]
    fn reads_written_suggestions() {
        let dir = TempDir::new();
        let file = dir.path().join("settings.yaml");
        fs::write(
            &file,
            "cpus: 8\n\n# ---- The project's suggestions: ... ----\n# a note\n\
             suggested: {\n    \"cpus\": 4,\n    \"environment\": {\n      \"A\": \"x$y \\\"q\\\" \\u00e9\"\n    },\n\
             \x20   \"tmpfs\": [\n      {\n        \"path\": \"/s\",\n        \"size\": \"1g\"\n      }\n    ],\n\
             \x20   \"features\": {\n      \"gpu\": null\n    }\n  }\n",
        )
        .unwrap();
        let settings = read(&file).unwrap();
        assert_eq!(settings.contents["cpus"], 8);
        assert_eq!(settings.contents["suggested"]["cpus"], 4);
        assert_eq!(
            settings.contents["suggested"]["environment"]["A"],
            "x$y \"q\" \u{e9}"
        );
        assert_eq!(settings.contents["suggested"]["tmpfs"][0]["size"], "1g");
        assert!(settings.contents["suggested"]["features"]["gpu"].is_null());
    }

    #[test]
    fn empty_is_nothing() {
        let dir = TempDir::new();
        let file = dir.path().join("settings.yaml");
        fs::write(&file, "# nothing yet\n").unwrap();
        let settings = read(&file).unwrap();
        assert_eq!(settings.contents, serde_json::json!({}));
        assert!(settings.roles.is_empty());
    }

    #[test]
    fn refuses_bad_values() {
        for (text, expected) in [
            ("[1]", "must be a mapping"),
            ("cpu: 4", "unknown key"),
            ("roles: {proxy: squid}", "isn't a role"),
            ("roles: {gateway: ../x}", "roles.gateway"),
            ("roles: [squid]", "must map a role"),
            ("cpus: 0", "above 0"),
            ("cpus: '4'", "must be a number"),
            ("mem-limit: lots", "must be a size"),
            ("mem-limit: 0m", "must be a size"),
            ("shm-size: true", "must be a size"),
            ("pids-limit: 1.5", "whole number"),
            ("read-only-root: yes please", "`true` or `false`"),
            ("environment: {1X: a}", "must be a variable name"),
            ("environment: {X: 1}", "must be text"),
            ("environment: {X: \"a\\nb\"}", "control characters"),
            ("tmpfs: /scratch", "must be a list"),
            ("tmpfs: [{path: scratch, size: 1g}]", "absolute path"),
            ("tmpfs: [{path: '/a:b', size: 1g}]", "ASCII letters"),
            ("tmpfs: [{path: /a}]", "tmpfs[0].size"),
            ("tmpfs: [{path: /a, size: 1g, mode: 1777}]", "tmpfs[0].mode"),
            (
                "tmpfs: [{path: /a, size: 1g}, {path: /a, size: 2g}]",
                "twice",
            ),
            ("features: gpu", "must be a list"),
            ("features: ['a/b']", "features[0]"),
            ("accepted-risks: ['a b']", "risk id"),
            ("declined: [cpu]", "must name a suggestion"),
            ("declined: ['environment:1X']", "must name a suggestion"),
            ("declined: ['tmpfs:scratch']", "absolute path"),
            ("declined: cpus", "must be a list"),
            ("suggested: [cpus]", "must be a mapping"),
            ("suggested: {cpus: 0}", "suggested.cpus"),
            ("suggested: {roles: {gateway: envoy}}", "suggested.roles"),
            ("suggested: {features: [gpu]}", "suggested.features"),
            ("suggested: {features: {gpu: 1}}", "suggested.features.gpu"),
            ("cpus: !big 4", "YAML tags"),
            ("base: &b {cpus: 2}\n<<: *b", "merge key"),
        ] {
            let found = problems(text);
            assert!(
                found.iter().any(|p| p.contains(expected)),
                "{text}: expected {expected}, got {found:?}"
            );
        }
    }

    #[test]
    fn checks_runtime() {
        let good = serde_json::json!({
            "cpus": 8, "mem-limit": "16g", "pids-limit": 8192, "shm-size": "2g",
            "read-only-root": true, "environment": {"JAVA_TOOL_OPTIONS": "-Xmx12g"},
            "tmpfs": [{"path": "/scratch", "size": "1g"}], "features": ["gpu"],
        });
        assert_eq!(check_runtime(&good, "container.runtime"), Vec::new());
        for (value, at, expected) in [
            (
                serde_json::json!([1]),
                "container.runtime",
                "must be a mapping",
            ),
            (
                serde_json::json!({"roles": {}}),
                "container.runtime.roles",
                "unknown key",
            ),
            (
                serde_json::json!({"devices": ["/dev/x"]}),
                "container.runtime.devices",
                "unknown key",
            ),
            (
                serde_json::json!({"environment": {"A": "$HOME"}}),
                "container.runtime.environment.A",
                "`$`",
            ),
            (
                serde_json::json!({"features": {"gpu": null}}),
                "container.runtime.features",
                "a name a feature provides",
            ),
            (
                serde_json::json!({"cpus": -1}),
                "container.runtime.cpus",
                "above 0",
            ),
        ] {
            let found = check_runtime(&value, "container.runtime");
            assert!(
                found.iter().any(|(k, m)| k == at && m.contains(expected)),
                "{value}: expected {at}: {expected}, got {found:?}"
            );
        }
    }

    #[test]
    fn sizes() {
        for good in ["1", "64m", "1.5g", "512kb", "2G", "1t"] {
            assert!(is_size(good), "{good}");
        }
        for bad in [
            "", "m", "0", "0.0g", "1.g", ".5g", "-1m", "1x", "1mm", "2 g", " 1g",
        ] {
            assert!(!is_size(bad), "{bad}");
        }
    }
}
