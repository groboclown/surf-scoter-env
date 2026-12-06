//! The compose sources: the frame, the role variants and the features that
//! `scoter run` assembles the compose file from.  See
//! `docs/system-config-file.md` (the settings) and `docs/security/settings.md`
//! (what each one may change).
//!
//!   * The frame (`${scoter:distribution-dir}/defaults/frame.yaml`) is part
//!     of the installation: the compose structure, the wiring between the
//!     services, and the rules for what each role's variant may change.  It's
//!     never looked for anywhere else.
//!   * A role variant (`ROLE/NAME.yaml`) fills in one role's service, and may
//!     carry settings of its own (`setup:`, read as a setup file's sections:
//!     see `system`).  The setup's `dev-env: role-variants` chooses one for
//!     each role.
//!   * A feature (`features/NAME.yaml`) adds to a role's service.
//!
//! Variants and features are found in the setup's `dev-env: path-lists:
//! compose-search` directories, the first one holding the file winning.  A
//! file there named `NAME.yaml.base` beside `NAME.yaml` is the copy of the
//! file it shadows that it started from: when they differ, the shadowed file
//! changed since (`stale`).
//!
//! Only each file's shape is checked here: which keys it has, and what kind
//! of value each holds.  Their meaning (the merge, and the rules) is
//! `compose.py`'s, which reads them from the universal configuration file.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value as Json;
use yaml_serde::{Mapping, Value};

use super::read::{parse_yaml, read_limited, tag_errors};
use super::system::{self, SystemConfig};
use super::{ConfigError, child_key, index_key};

/// The setup section holding the compose settings.
pub const DEV_ENV_SECTION: &str = "dev-env";
/// The `dev-env` `path-lists` key: where variants and features are found.
pub const COMPOSE_SEARCH: &str = "compose-search";
/// The directory, in each search directory, holding the features.
pub const FEATURES_DIR: &str = "features";
/// The frame, in the distribution directory.
pub const FRAME_DIR: &str = "defaults";
pub const FRAME_FILE: &str = "frame.yaml";
/// The extension of a variant's or feature's file.
pub const FILE_EXTENSION: &str = "yaml";
/// Added to a copy's file name for the file it started from.
pub const BASE_SUFFIX: &str = ".base";
/// The role a feature applies to, unless it says.
pub const DEFAULT_FEATURE_ROLE: &str = "dev";
/// The longest role, variant or feature name.
const MAX_NAME_CHARS: usize = 64;

/// Why `name` can't name a role, a variant or a feature, if it can't: a
/// letter or digit, then letters, digits, `.`, `_` or `-`, at most 64
/// characters, and not ending in `.base`.
pub fn name_problem(name: &str) -> Option<String> {
    let mut chars = name.chars();
    let valid = name.len() <= MAX_NAME_CHARS
        && chars.next().is_some_and(|c| c.is_ascii_alphanumeric())
        && chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
        && !name.ends_with(BASE_SUFFIX);
    (!valid).then(|| {
        format!(
            "`{name}` must be a name: a letter or digit, then letters, digits, `.`, `_` or `-`, at most {MAX_NAME_CHARS} characters"
        )
    })
}

/// The file `name` in `dir`: `dir/NAME.yaml`.
fn file_in(dir: &Path, name: &str) -> PathBuf {
    dir.join(format!("{name}.{FILE_EXTENSION}"))
}

/// Each search directory's `rel/NAME.yaml` that's there, in search order.
pub fn find_all(search: &[PathBuf], rel: &str, name: &str) -> Vec<PathBuf> {
    search
        .iter()
        .map(|dir| file_in(&dir.join(rel), name))
        .filter(|path| path.is_file())
        .collect()
}

/// A variant's file: the first of the search directories' `ROLE/NAME.yaml`.
pub fn find_variant(search: &[PathBuf], role: &str, name: &str) -> Option<PathBuf> {
    find_all(search, role, name).into_iter().next()
}

/// The setup's compose search directories, outside the project: a directory
/// in the project is left out (`system` reports it).
pub fn search_dirs(system: &SystemConfig) -> Vec<PathBuf> {
    system
        .path_list(DEV_ENV_SECTION, COMPOSE_SEARCH)
        .into_iter()
        .filter(|dir| system.project_location(dir).is_none())
        .collect()
}

/// Read a compose source file: within the size limit, YAML without tags or
/// merge keys (`<<`, which the tools don't apply, so it would only mislead).
pub fn read_source(path: &Path) -> Result<Value, Vec<ConfigError>> {
    let error = |key: &str, message: String| ConfigError::new(Some(path), key, message);
    let text = read_limited(path).map_err(|m| vec![error("", m)])?;
    let value = parse_yaml(&text).map_err(|m| vec![error("", m)])?;
    let mut problems = tag_errors(&value);
    merge_keys(&value, "", &mut problems);
    if problems.is_empty() {
        Ok(value)
    } else {
        Err(problems
            .into_iter()
            .map(|(key, message)| error(&key, message))
            .collect())
    }
}

/// Every `<<` key under `value`.
pub(crate) fn merge_keys(value: &Value, key: &str, problems: &mut Vec<(String, String)>) {
    match value {
        Value::Sequence(items) => {
            for (i, item) in items.iter().enumerate() {
                merge_keys(item, &index_key(key, i), problems);
            }
        }
        Value::Mapping(map) => {
            for (name, item) in map {
                let shown = name
                    .as_str()
                    .map_or_else(|| format!("{name:?}"), str::to_string);
                let at = child_key(key, &shown);
                if name.as_str() == Some("<<") {
                    problems.push((
                        at,
                        "is a YAML merge key, which isn't supported; write the values out"
                            .to_string(),
                    ));
                } else {
                    merge_keys(item, &at, problems);
                }
            }
        }
        _ => {}
    }
}

/// The frame, as written.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
// Only the shape is checked here; `compose.py` reads the rest.
#[allow(dead_code)]
struct FrameDoc {
    version: u64,
    compose: Mapping,
    #[serde(default)]
    options: Option<Mapping>,
    #[serde(default)]
    requires: Option<Mapping>,
    #[serde(default)]
    roles: Option<Mapping>,
}

/// A role variant, as written.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
// Only the shape is checked here; `compose.py` reads the rest.
#[allow(dead_code)]
struct VariantDoc {
    role: String,
    frame: u64,
    #[serde(default)]
    description: Option<String>,
    /// Settings of its own, as a setup file's sections: `system` reads them.
    #[serde(default)]
    setup: Option<Value>,
    #[serde(default)]
    service: Option<Mapping>,
    #[serde(default)]
    drop: Option<Mapping>,
    #[serde(default)]
    rules: Option<Mapping>,
}

/// A feature, as written.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
// Only the shape is checked here; `compose.py` reads the rest.
#[allow(dead_code)]
struct FeatureDoc {
    #[serde(default)]
    applies_to: Option<String>,
    frame: u64,
    #[serde(default)]
    description: Option<String>,
    #[serde(default)]
    provides: Vec<String>,
    #[serde(default)]
    risk_level: Option<f64>,
    #[serde(default)]
    service: Option<Mapping>,
    #[serde(default)]
    drop: Option<Mapping>,
}

/// A variant's own settings (its `setup:`), if it has any: a mapping of
/// setup sections.
pub fn variant_setup(value: &Value) -> Option<&Value> {
    value
        .as_mapping()?
        .get(Value::String("setup".to_string()))
        .filter(|v| !v.is_null())
}

/// One compose source file found, for the universal configuration file.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub struct SourceFile {
    pub name: String,
    pub file: String,
    /// The file it shadows: the next search directory's with the same name.
    pub shadows: Option<String>,
    /// The copy it started from (`NAME.yaml.base`), when there is one.
    pub base: Option<String>,
    /// Its `base` no longer matches the file it shadows (or that file's gone).
    pub stale: bool,
    /// The file's contents.
    pub data: Json,
}

/// A file found on the search path, listed whether or not it's usable.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub struct Listing {
    pub name: String,
    pub file: String,
    pub description: Option<String>,
    pub shadows: Option<String>,
    pub stale: bool,
    /// Why it can't be used, if it can't.
    pub problem: Option<String>,
}

/// Everything found on the search path.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub struct Available {
    /// By role.
    pub variants: BTreeMap<String, Vec<Listing>>,
    pub features: Vec<Listing>,
}

/// The compose sources, for the universal configuration file's `compose`.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub struct ComposeSources {
    /// The search directories.
    pub search: Vec<String>,
    /// The frame.
    pub frame: SourceFile,
    /// The chosen variant of each role, by role.
    pub variants: BTreeMap<String, SourceFile>,
    /// Every usable feature, by name.
    pub features: BTreeMap<String, SourceFile>,
    /// Everything found.
    pub available: Available,
}

/// `path`'s place among the search directories: (the file it shadows,
/// its `.base`, and whether that's stale).
fn shadowing(path: &Path, others: &[PathBuf]) -> (Option<PathBuf>, Option<PathBuf>, bool) {
    let shadows = others.iter().find(|other| *other != path).cloned();
    let mut base = path.as_os_str().to_os_string();
    base.push(BASE_SUFFIX);
    let base = PathBuf::from(base);
    if !base.is_file() {
        return (shadows, None, false);
    }
    let stale = match &shadows {
        Some(shadowed) => std::fs::read(&base).ok() != std::fs::read(shadowed).ok(),
        None => true,
    };
    (shadows, Some(base), stale)
}

fn text(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

/// A `serde` error, as a problem with `path`.
fn shape_error(path: &Path, error: impl std::fmt::Display) -> ConfigError {
    ConfigError::new(Some(path), "", error.to_string())
}

/// The frame, read and checked: its version, its roles, and its contents.
fn load_frame(path: &Path) -> Result<(u64, Vec<String>, Json), Vec<ConfigError>> {
    let value = read_source(path)?;
    let doc: FrameDoc =
        yaml_serde::from_value(value.clone()).map_err(|e| vec![shape_error(path, e)])?;
    let services = doc
        .compose
        .get(Value::String("services".to_string()))
        .and_then(Value::as_mapping)
        .ok_or_else(|| {
            vec![ConfigError::new(
                Some(path),
                "compose.services",
                "must be a mapping of the roles' services",
            )]
        })?;
    let mut roles = Vec::new();
    let mut errors = Vec::new();
    for key in services.keys() {
        match key.as_str() {
            Some(role) => match name_problem(role) {
                Some(problem) => errors.push(ConfigError::new(
                    Some(path),
                    &child_key("compose.services", role),
                    problem,
                )),
                None => roles.push(role.to_string()),
            },
            None => errors.push(ConfigError::new(
                Some(path),
                "compose.services",
                "keys must be names",
            )),
        }
    }
    let data = crate::universal::yaml_to_json(&value, path, "", &mut errors);
    if errors.is_empty() {
        Ok((doc.version, roles, data))
    } else {
        Err(errors)
    }
}

/// A variant's file read and checked against `role` and the frame's
/// `version`: its description and contents.
fn load_variant(
    path: &Path,
    role: &str,
    version: Option<u64>,
) -> Result<(Option<String>, Json), Vec<ConfigError>> {
    let value = read_source(path)?;
    let doc: VariantDoc =
        yaml_serde::from_value(value.clone()).map_err(|e| vec![shape_error(path, e)])?;
    let mut errors = Vec::new();
    if doc.role != role {
        errors.push(ConfigError::new(
            Some(path),
            "role",
            format!("is `{}`, but the file is a `{role}` variant", doc.role),
        ));
    }
    if let Some(version) = version
        && doc.frame != version
    {
        errors.push(ConfigError::new(
            Some(path),
            "frame",
            format!(
                "is for frame version {}, but the installation's frame is version {version}",
                doc.frame
            ),
        ));
    }
    let data = crate::universal::yaml_to_json(&value, path, "", &mut errors);
    if errors.is_empty() {
        Ok((doc.description, data))
    } else {
        Err(errors)
    }
}

/// A feature's file read and checked against the frame's `version` and
/// `roles`: its description and contents.
fn load_feature(
    path: &Path,
    version: Option<u64>,
    roles: &[String],
) -> Result<(Option<String>, Json), Vec<ConfigError>> {
    let value = read_source(path)?;
    let doc: FeatureDoc =
        yaml_serde::from_value(value.clone()).map_err(|e| vec![shape_error(path, e)])?;
    let mut errors = Vec::new();
    let role = doc.applies_to.as_deref().unwrap_or(DEFAULT_FEATURE_ROLE);
    if !roles.iter().any(|r| r == role) {
        errors.push(ConfigError::new(
            Some(path),
            "applies-to",
            format!("`{role}` isn't one of the frame's roles"),
        ));
    }
    if let Some(version) = version
        && doc.frame != version
    {
        errors.push(ConfigError::new(
            Some(path),
            "frame",
            format!(
                "is for frame version {}, but the installation's frame is version {version}",
                doc.frame
            ),
        ));
    }
    for (i, name) in doc.provides.iter().enumerate() {
        if let Some(problem) = name_problem(name) {
            errors.push(ConfigError::new(
                Some(path),
                &index_key("provides", i),
                problem,
            ));
        }
    }
    if let Some(level) = doc.risk_level
        && !(0.0..=10.0).contains(&level)
    {
        errors.push(ConfigError::new(
            Some(path),
            "risk-level",
            "must be from 0.0 (risk-free) to 10.0 (blocked)",
        ));
    }
    let data = crate::universal::yaml_to_json(&value, path, "", &mut errors);
    if errors.is_empty() {
        Ok((doc.description, data))
    } else {
        Err(errors)
    }
}

/// The names of the `.yaml` files in each search directory's `rel`, each
/// once, sorted.
fn names_in(search: &[PathBuf], rel: &str) -> Vec<String> {
    let mut names = std::collections::BTreeSet::new();
    for dir in search {
        let Ok(entries) = std::fs::read_dir(dir.join(rel)) else {
            continue;
        };
        names.extend(entries.filter_map(Result::ok).filter_map(|entry| {
            let path = entry.path();
            let name = path.file_name()?.to_str()?;
            let stem = name.strip_suffix(&format!(".{FILE_EXTENSION}"))?;
            (path.is_file() && name_problem(stem).is_none()).then(|| stem.to_string())
        }));
    }
    names.into_iter().collect()
}

fn message(errors: &[ConfigError]) -> String {
    errors
        .iter()
        .map(ToString::to_string)
        .collect::<Vec<_>>()
        .join("; ")
}

/// The compose sources the setup chooses, and everything else found; `None`
/// when the setup chooses no variants (`dev-env: role-variants`).  Problems
/// with the frame, or with a chosen variant, are errors; any other file's
/// are only listed.
pub fn load(system: &SystemConfig, errors: &mut Vec<ConfigError>) -> Option<ComposeSources> {
    let chosen = system.role_variants(DEV_ENV_SECTION);
    if chosen.is_empty() {
        return None;
    }
    let search = search_dirs(system);
    let Some(distribution) = system.get_path(system::SCOTER_SECTION, system::DISTRIBUTION_DIR)
    else {
        errors.push(ConfigError::new(
            None,
            &child_key(DEV_ENV_SECTION, system::ROLE_VARIANTS),
            "the frame is in the distribution directory, and none is set (`scoter: paths: distribution-dir`)",
        ));
        return None;
    };
    let frame_path = distribution.join(FRAME_DIR).join(FRAME_FILE);
    let (version, roles, frame_data) = match load_frame(&frame_path) {
        Ok(frame) => frame,
        Err(e) => {
            errors.extend(e);
            return None;
        }
    };
    let frame = SourceFile {
        name: "frame".to_string(),
        file: text(&frame_path),
        shadows: None,
        base: None,
        stale: false,
        data: frame_data,
    };

    let mut available = Available::default();
    let mut variants = BTreeMap::new();
    for role in chosen.keys() {
        if !roles.contains(role) {
            errors.push(ConfigError::new(
                system.check_file(DEV_ENV_SECTION, system::ROLE_VARIANTS, role),
                &child_key(&child_key(DEV_ENV_SECTION, system::ROLE_VARIANTS), role),
                format!(
                    "the frame has no `{role}` role; its roles are {}",
                    roles.join(", ")
                ),
            ));
        }
    }
    for role in &roles {
        let listed = available.variants.entry(role.clone()).or_default();
        let mut names = names_in(&search, role);
        let chosen_name = chosen.get(role);
        if let Some(name) = chosen_name
            && !names.contains(name)
        {
            names.push(name.clone());
        }
        for name in names {
            let is_chosen = chosen_name == Some(&name);
            if let Some(problem) = name_problem(&name) {
                if is_chosen {
                    errors.push(ConfigError::new(
                        system.check_file(DEV_ENV_SECTION, system::ROLE_VARIANTS, role),
                        &child_key(&child_key(DEV_ENV_SECTION, system::ROLE_VARIANTS), role),
                        problem,
                    ));
                }
                continue;
            }
            let found = find_all(&search, role, &name);
            let Some(path) = found.first().cloned() else {
                errors.push(ConfigError::new(
                    system.check_file(DEV_ENV_SECTION, system::ROLE_VARIANTS, role),
                    &child_key(&child_key(DEV_ENV_SECTION, system::ROLE_VARIANTS), role),
                    format!(
                        "can't find the `{role}` variant `{name}`: no {role}/{name}.{FILE_EXTENSION} in `{DEV_ENV_SECTION}: path-lists: {COMPOSE_SEARCH}` ({})",
                        search.iter().map(|d| d.display().to_string()).collect::<Vec<_>>().join(", ")
                    ),
                ));
                continue;
            };
            let (shadows, base, stale) = shadowing(&path, &found);
            let loaded = load_variant(&path, role, Some(version));
            let (description, problem) = match &loaded {
                Ok((description, _)) => (description.clone(), None),
                Err(e) => (None, Some(message(e))),
            };
            listed.push(Listing {
                name: name.clone(),
                file: text(&path),
                description,
                shadows: shadows.as_deref().map(text),
                stale,
                problem,
            });
            if is_chosen {
                match loaded {
                    Ok((_, data)) => {
                        variants.insert(
                            role.clone(),
                            SourceFile {
                                name,
                                file: text(&path),
                                shadows: shadows.as_deref().map(text),
                                base: base.as_deref().map(text),
                                stale,
                                data,
                            },
                        );
                    }
                    Err(e) => errors.extend(e),
                }
            }
        }
    }

    let mut features = BTreeMap::new();
    for name in names_in(&search, FEATURES_DIR) {
        let found = find_all(&search, FEATURES_DIR, &name);
        let Some(path) = found.first().cloned() else {
            continue;
        };
        let (shadows, base, stale) = shadowing(&path, &found);
        let loaded = load_feature(&path, Some(version), &roles);
        let (description, problem) = match &loaded {
            Ok((description, _)) => (description.clone(), None),
            Err(e) => (None, Some(message(e))),
        };
        available.features.push(Listing {
            name: name.clone(),
            file: text(&path),
            description,
            shadows: shadows.as_deref().map(text),
            stale,
            problem,
        });
        if let Ok((_, data)) = loaded {
            features.insert(
                name.clone(),
                SourceFile {
                    name,
                    file: text(&path),
                    shadows: shadows.as_deref().map(text),
                    base: base.as_deref().map(text),
                    stale,
                    data,
                },
            );
        }
    }

    Some(ComposeSources {
        search: search.iter().map(|d| text(d)).collect(),
        frame,
        variants,
        features,
        available,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::system::Env;
    use crate::config::testing::TempDir;

    const FRAME: &str = concat!(
        "version: 1\n",
        "compose:\n",
        "  services:\n    firewall: {}\n    gateway: {}\n    dev: {image: \"${run:dev-image}\"}\n",
        "roles:\n  dev:\n    cpus: {set: {range: [1, 8]}}\n",
    );

    /// A distribution directory with the frame and a variant for each role,
    /// searched after the user's `compose`.
    fn dist(dir: &TempDir) -> PathBuf {
        dir.write(
            "dist/setup.yaml",
            concat!(
                "dev-env:\n",
                "  role-variants:\n    firewall: default\n    gateway: squid\n    dev: default\n",
                "  path-lists:\n    compose-search: [\"${scoter:user-dir}/compose\", \"${scoter:distribution-dir}/defaults\"]\n",
            ),
        );
        dir.write("dist/defaults/frame.yaml", FRAME);
        dir.write(
            "dist/defaults/firewall/default.yaml",
            "role: firewall\nframe: 1\n",
        );
        dir.write(
            "dist/defaults/gateway/squid.yaml",
            "role: gateway\nframe: 1\ndescription: Squid\n",
        );
        dir.write(
            "dist/defaults/dev/default.yaml",
            "role: dev\nframe: 1\nservice:\n  cpus: 4\n",
        );
        dir.write("user/setup.yaml", "");
        dir.join("dist")
    }

    fn sources(dir: &TempDir) -> Result<Option<ComposeSources>, Vec<String>> {
        let env = Env {
            scoter_home: Some(dir.join("user")),
            ..Env::default()
        };
        let system = system::load(Some(&dir.join("dist")), None, env)
            .map_err(|e| e.into_iter().map(|e| e.to_string()).collect::<Vec<_>>())?;
        let mut errors = Vec::new();
        let found = super::load(&system, &mut errors);
        if errors.is_empty() {
            Ok(found)
        } else {
            Err(errors
                .into_iter()
                .map(|e| format!("{}: {}", e.key.unwrap_or_default(), e.message))
                .collect())
        }
    }

    #[test]
    fn names() {
        for good in ["a", "gpu-nvidia", "v1.2_x", "9"] {
            assert_eq!(name_problem(good), None, "{good}");
        }
        for bad in ["", "-a", ".a", "a/b", "a b", "x.yaml.base", &"a".repeat(65)] {
            assert!(name_problem(bad).is_some(), "{bad}");
        }
    }

    #[test]
    fn chosen_sources() {
        let dir = TempDir::new();
        dist(&dir);
        dir.write(
            "dist/defaults/features/gpu.yaml",
            "frame: 1\nprovides: [gpu]\nrisk-level: 8.0\nservice:\n  devices: [/dev/x]\n",
        );
        dir.write("dist/defaults/features/broken.yaml", "frame: 2\n");
        let found = sources(&dir).unwrap().unwrap();
        assert_eq!(found.frame.data["version"], 1);
        assert_eq!(
            found.variants.keys().collect::<Vec<_>>(),
            ["dev", "firewall", "gateway"]
        );
        let dev = &found.variants["dev"];
        assert_eq!(dev.name, "default");
        assert_eq!(dev.data["service"]["cpus"], 4);
        assert_eq!(
            (dev.shadows.as_ref(), dev.base.as_ref(), dev.stale),
            (None, None, false)
        );
        // Usable features only; every one is listed.
        assert_eq!(found.features.keys().collect::<Vec<_>>(), ["gpu"]);
        assert_eq!(found.available.features.len(), 2);
        let broken = &found.available.features[0];
        assert_eq!(broken.name, "broken");
        assert!(
            broken
                .problem
                .as_deref()
                .unwrap()
                .contains("frame version 2"),
            "{broken:?}"
        );
        assert_eq!(
            found.available.variants["gateway"][0]
                .description
                .as_deref(),
            Some("Squid")
        );
    }

    #[test]
    fn no_choice_no_sources() {
        let dir = TempDir::new();
        dist(&dir);
        dir.write("dist/setup.yaml", "");
        assert_eq!(sources(&dir), Ok(None));
    }

    #[test]
    fn copies_and_staleness() {
        let dir = TempDir::new();
        dist(&dir);
        let original = "role: dev\nframe: 1\nservice:\n  cpus: 4\n";
        dir.write(
            "user/compose/dev/default.yaml",
            "role: dev\nframe: 1\nservice:\n  cpus: 6\n",
        );
        // A copy with no `.base` is the user's own.
        let found = sources(&dir).unwrap().unwrap();
        let dev = &found.variants["dev"];
        assert_eq!(dev.data["service"]["cpus"], 6);
        // By its path's parts, as Windows writes them with `\`.
        assert!(
            Path::new(dev.shadows.as_deref().unwrap()).ends_with("dist/defaults/dev/default.yaml"),
            "{:?}",
            dev.shadows
        );
        assert_eq!((dev.base.as_ref(), dev.stale), (None, false));
        // Its `.base` matches what it shadows.
        dir.write("user/compose/dev/default.yaml.base", original);
        let dev = sources(&dir).unwrap().unwrap().variants["dev"].clone();
        assert!(dev.base.is_some());
        assert!(!dev.stale);
        // The distribution's changed since.
        dir.write(
            "dist/defaults/dev/default.yaml",
            "role: dev\nframe: 1\nservice:\n  cpus: 2\n",
        );
        let found = sources(&dir).unwrap().unwrap();
        assert!(found.variants["dev"].stale);
        assert!(found.available.variants["dev"][0].stale);
    }

    #[test]
    fn chosen_problems() {
        let dir = TempDir::new();
        dist(&dir);
        dir.write("dist/defaults/gateway/squid.yaml", "role: dev\nframe: 1\n");
        dir.write(
            "dist/defaults/dev/default.yaml",
            "role: dev\nframe: 3\nextra: 1\n",
        );
        dir.write(
            "user/setup.yaml",
            "dev-env:\n  role-variants:\n    firewall: missing\n    other: x\n",
        );
        let errors = sources(&dir).unwrap_err();
        assert_eq!(errors.len(), 4, "{errors:?}");
        assert!(
            errors[0].starts_with("dev-env.role-variants.other: the frame has no `other` role"),
            "{errors:?}"
        );
        // In the frame's order of roles.
        assert!(
            errors[1].starts_with(
                "dev-env.role-variants.firewall: can't find the `firewall` variant `missing`"
            ),
            "{errors:?}"
        );
        assert_eq!(
            errors[2],
            "role: is `dev`, but the file is a `gateway` variant"
        );
        assert!(errors[3].contains("unknown field `extra`"), "{errors:?}");
    }

    #[test]
    fn frame_problems() {
        let dir = TempDir::new();
        dist(&dir);
        dir.write("dist/defaults/frame.yaml", "version: 1\ncompose: {}\n");
        assert_eq!(
            sources(&dir).unwrap_err(),
            ["compose.services: must be a mapping of the roles' services"]
        );
        dir.write(
            "dist/defaults/frame.yaml",
            "version: 1\ncompose:\n  <<: {a: b}\n  services: {}\n",
        );
        assert_eq!(
            sources(&dir).unwrap_err(),
            ["compose.<<: is a YAML merge key, which isn't supported; write the values out"]
        );
        dir.write(
            "dist/defaults/frame.yaml",
            "version: 1\ncompose: {services: {dev: !x {}}}\n",
        );
        let errors = sources(&dir).unwrap_err();
        assert_eq!(errors.len(), 1, "{errors:?}");
    }

    #[test]
    fn features() {
        let dir = TempDir::new();
        dist(&dir);
        dir.write(
            "dist/defaults/features/a.yaml",
            "frame: 1\napplies-to: nowhere\n",
        );
        dir.write(
            "dist/defaults/features/b.yaml",
            "frame: 1\nrisk-level: 11\n",
        );
        dir.write(
            "dist/defaults/features/c.yaml",
            "frame: 1\nprovides: [\"x y\"]\n",
        );
        dir.write(
            "dist/defaults/features/d.yaml",
            "frame: 1\napplies-to: dev\n",
        );
        dir.write(
            "user/compose/features/d.yaml",
            "frame: 1\ndescription: mine\n",
        );
        let found = sources(&dir).unwrap().unwrap();
        assert_eq!(found.features.keys().collect::<Vec<_>>(), ["d"]);
        assert_eq!(found.features["d"].data["description"], "mine");
        let problems: Vec<_> = found
            .available
            .features
            .iter()
            .map(|f| f.problem.clone().unwrap_or_default())
            .collect();
        assert!(
            problems[0].contains("`nowhere` isn't one of the frame's roles"),
            "{problems:?}"
        );
        assert!(problems[1].contains("must be from 0.0"), "{problems:?}");
        assert!(problems[2].contains("must be a name"), "{problems:?}");
        assert_eq!(problems[3], "");
    }
}
