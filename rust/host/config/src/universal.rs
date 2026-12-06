//! The universal configuration file: the whole configuration, gathered into
//! one JSON document that tools without a YAML parser can read.  See
//! `docs/contributors/universal-configuration-file.md`.
//!
//! `resolved` holds every section of the system configuration, `scoter`
//! included, as its `paths` (file locations), its `programs` (found on the
//! `PATH`), its `runs` commands, its `path-lists`, `value-lists` and `values`.  A
//! program that isn't there is `null`, as is every value referring to it.
//!
//! Each `runs` command is a list of arguments, the first being the program,
//! with quotes already removed and `{x:name}` placeholders left in place.
//! Fill in the placeholders argument by argument; a value with spaces stays
//! one argument.
//!
//! `host-command-checks` holds every section's `host-commands` checks, put
//! together: each check expanded, the program each command name they map
//! runs, the action the name-only checks give each of those commands, and
//! notices about checks that are removed, replaced or overridden.
//!
//! `setup` holds the system setup files' settings as written, so a later run
//! can start from this file (with a project file found since, say) without
//! reading the setup files again.

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};
use serde_json::{Map, Number, Value as Json};
use yaml_serde::Value as Yaml;

use crate::config::compose::{self, ComposeSources};
use crate::config::egress;
use crate::config::host_commands::{self, Combined};
use crate::config::simple_checks::{EGRESS_HOSTS, PROJECT_FILES, SimpleCheck};
use crate::config::system::{self, LoadedFrom, ScalarValue, SectionDefaults, SetupRecord};
use crate::config::{ConfigError, ConfigErrors, FullConfig, child_key, index_key};

/// The universal configuration file's contents.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub struct Universal {
    /// Where the configuration in effect came from.  (The setup files read
    /// are in `setup`.)
    pub active_config_locations: ActiveConfigLocations,
    /// Every section, expanded.
    pub resolved: BTreeMap<String, UniversalSection>,
    /// Every section's `host-commands` checks, put together.
    pub host_command_checks: Combined,
    /// The project configuration file, as written: only a record of the
    /// project's suggestion, which the review is made from.
    pub current_project_setup: Option<Json>,
    /// The project file's `env` blocks worked out against the setup, each on
    /// its own (not merged): `{"env": PLAN, "commands": [{"env": PLAN}]}`,
    /// `${section:key}` expanded and `@NAME@` left.  The review shows them.
    pub current_project_resolved: Option<Json>,
    /// The commands `scoter-host` runs: the project's commands with each
    /// `program` the host file's (empty without one), each with `program`
    /// the absolute executable, or `null`, and `env` the command's whole
    /// environment plan: the project's `env` with the command's added, its
    /// `${section:key}` references expanded.  `@NAME@` is left as written,
    /// as it's the environment of the program running the commands.
    pub host_brokered: Vec<Json>,
    /// The host file `host-brokered` was built from: its `file`, and its
    /// `contents`; `null` without one.
    pub host_file: Option<Json>,
    /// The configuration's settings file (`--settings-file`): its `file`, and
    /// its `contents`; `null` without one.  Its `roles` are already in effect
    /// (a `settings` file in `setup`); `compose.py` applies the rest.
    pub settings_file: Option<Json>,
    /// The egress rules the gateway enforces: the configuration's, with the
    /// setup's gateway; `null` without a host file, so nothing gets out
    /// without a reviewed configuration.
    pub egress: Option<Json>,
    /// The dev container's `dev-env.yaml`.
    pub dev_container: Option<Json>,
    /// What `scoter run` assembles the compose file from: the frame, the
    /// chosen role variants and the features (`compose`); `null` when the
    /// setup chooses no variants.
    pub compose: Option<ComposeSources>,
    /// The system setup as read.
    pub setup: SetupRecord,
    /// A history of the runs' inputs.
    pub loaded_from: LoadedFrom,
}

/// Where the configuration in effect came from: the `scoter` section's
/// `paths` of the same names.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub struct ActiveConfigLocations {
    /// The project configuration file, if any.
    #[serde(default)]
    pub project_config: Option<String>,
    /// Where the project file and the project's containers were read from
    /// (`--config-dir`, or the project files directory).
    #[serde(default)]
    pub config_dir: Option<String>,
    /// The project directory: `--project-dir`, or the project file's.
    #[serde(default)]
    pub project_dir: Option<String>,
    /// The root of the repository holding the project (`--vcs-root`).
    #[serde(default)]
    pub vcs_root: Option<String>,
    /// The project's id (`scoter:project-id`), worked out from its directory.
    #[serde(default)]
    pub project_id: Option<String>,
    /// The project's branch, made safe as a path part (`scoter:project-branch`).
    #[serde(default)]
    pub project_branch: Option<String>,
    /// The project's dev container directory.
    #[serde(default)]
    pub dev_container_path: Option<String>,
    /// The host directories mounted in the dev container: the project's
    /// clone, and the settings directory.
    #[serde(default)]
    pub project_clone_dir: Option<String>,
    #[serde(default)]
    pub dev_container_settings_dir: Option<String>,
    /// The user's setup file found, and the user directory it's in.
    #[serde(default)]
    pub user_setup_file: Option<String>,
    #[serde(default)]
    pub user_dir: Option<String>,
    /// The distribution directory.
    #[serde(default)]
    pub distribution_dir: Option<String>,
    /// The distribution's programs: `${distribution-dir}/bin`, unless
    /// another program changed it.
    #[serde(default)]
    pub distribution_bin_dir: Option<String>,
    /// The directory the tool ran in.
    #[serde(default)]
    pub cwd: Option<String>,
}

/// One section of the system configuration.  A value is `null` when it is,
/// or refers to, a program that isn't there.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub struct UniversalSection {
    /// File locations, by key.
    pub paths: BTreeMap<String, Option<String>>,
    /// Programs found, by key.
    pub programs: BTreeMap<String, Option<String>>,
    /// Commands, by key, as their arguments.
    pub runs: BTreeMap<String, Option<Vec<String>>>,
    /// Lists of file locations, by key.
    pub path_lists: BTreeMap<String, Option<Vec<String>>>,
    /// Lists of plain values, by key.
    pub value_lists: BTreeMap<String, Option<Vec<String>>>,
    /// Plain values, by key.
    pub values: BTreeMap<String, ScalarValue>,
    /// The `project-files` and `egress-hosts` checks, as written, by key.
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub project_files: BTreeMap<String, SimpleCheck>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub egress_hosts: BTreeMap<String, SimpleCheck>,
    /// The variant chosen for each compose role, by role.
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub role_variants: BTreeMap<String, String>,
}

/// The problems with the `project-files` and `egress-hosts` checks' overrides,
/// which no one file can tell: each must name a check of the same group that
/// is set, and that isn't an override itself.
fn simple_check_problems(
    system: &crate::config::system::SystemConfig,
    resolved: &BTreeMap<String, UniversalSection>,
) -> Vec<ConfigError> {
    let mut errors = Vec::new();
    for group in [PROJECT_FILES, EGRESS_HOSTS] {
        let checks: BTreeMap<String, (&str, &str, &SimpleCheck)> = resolved
            .iter()
            .flat_map(|(name, section)| {
                let checks = if group == EGRESS_HOSTS {
                    &section.egress_hosts
                } else {
                    &section.project_files
                };
                checks.iter().map(move |(key, check)| {
                    (
                        format!("{name}:{key}"),
                        (name.as_str(), key.as_str(), check),
                    )
                })
            })
            .collect();
        for (name, key, check) in checks.values() {
            for (i, target) in check.overrides.iter().enumerate() {
                let problem = match checks.get(target) {
                    None => Some(format!("`{target}` isn't one of the `{group}` checks set")),
                    Some((_, _, overridden)) if !overridden.overrides.is_empty() => Some(format!(
                        "`{target}` is an override itself; override the check it overrides"
                    )),
                    Some(_) => None,
                };
                if let Some(message) = problem {
                    errors.push(ConfigError::new(
                        system.check_file(name, group, key),
                        &format!("{name}.{group}.{key}.overrides[{i}]"),
                        message,
                    ));
                }
            }
        }
    }
    errors
}

/// Gather the universal configuration from a loaded configuration.
pub fn build(config: &FullConfig) -> Result<Universal, ConfigErrors> {
    let mut errors = Vec::new();
    let system = &config.system;

    let mut resolved = BTreeMap::new();
    let mut sections = Vec::new();
    for name in system.sections() {
        match system.section(name, &SectionDefaults::default()) {
            Ok(section) => {
                let found = |map: &BTreeMap<String, Option<std::path::PathBuf>>| {
                    map.iter()
                        .map(|(key, path)| (key.clone(), path.as_deref().map(path_text)))
                        .collect()
                };
                let runs = section
                    .runs
                    .iter()
                    .map(|(key, template)| (key.clone(), template.as_ref().map(|t| t.to_args())))
                    .collect();
                let path_lists = section
                    .path_lists
                    .iter()
                    .map(|(key, list)| {
                        let list = list
                            .as_ref()
                            .map(|l| l.iter().map(|p| path_text(p)).collect());
                        (key.clone(), list)
                    })
                    .collect();
                resolved.insert(
                    name.to_string(),
                    UniversalSection {
                        paths: found(&section.paths),
                        programs: found(&section.programs),
                        runs,
                        path_lists,
                        value_lists: section.value_lists.clone(),
                        values: section.values.clone(),
                        project_files: section.project_files.clone(),
                        egress_hosts: section.egress_hosts.clone(),
                        role_variants: section.role_variants.clone(),
                    },
                );
                sections.push(section);
            }
            Err(e) => errors.push(e),
        }
    }
    let host_command_checks = host_commands::combine(system, &sections)
        .map_err(|e| errors.extend(e))
        .unwrap_or_default();
    errors.extend(simple_check_problems(system, &resolved));

    // Only the configuration's commands with the host file's programs: never
    // a program found on the `PATH`.  Its egress rules go with it.
    let (host_brokered, egress) = match (&config.host_file, &config.project) {
        (Some(host_file), Some(project)) => (
            brokered(project, &mut errors, |rule| {
                host_file.path_of(rule.program_name()).map(path_text)
            }),
            Some(serde_json::json!({
                "gateway": system.get(egress::GATEWAY_SECTION, egress::GATEWAY_NAME),
                "rules": project.egress.iter().map(egress::EgressRule::to_json).collect::<Vec<_>>(),
            })),
        ),
        _ => (Vec::new(), None),
    };

    let current_project_setup = config
        .project
        .as_ref()
        .map(|p| yaml_to_json(&p.raw, &p.path, "", &mut errors));
    let dev_container = config
        .dev_container
        .as_ref()
        .map(|dev| yaml_to_json(&dev.env.raw, &dev.env_file(), "", &mut errors));

    let compose = compose::load(system, &mut errors);

    if !errors.is_empty() {
        return Err(ConfigErrors(errors));
    }
    let location = |key| system.get(system::SCOTER_SECTION, key);
    Ok(Universal {
        active_config_locations: ActiveConfigLocations {
            project_config: location(system::PROJECT_CONFIG),
            config_dir: location(system::CONFIG_DIR),
            project_dir: location(system::PROJECT_DIR),
            vcs_root: location(system::VCS_ROOT),
            project_id: location(system::PROJECT_ID),
            project_branch: location(system::PROJECT_BRANCH),
            dev_container_path: location(system::DEV_CONTAINER_PATH),
            project_clone_dir: location(system::PROJECT_CLONE_DIR),
            dev_container_settings_dir: location(system::DEV_CONTAINER_SETTINGS_DIR),
            user_setup_file: location(system::USER_SETUP_FILE),
            user_dir: location(system::USER_DIR),
            distribution_dir: location(system::DISTRIBUTION_DIR),
            distribution_bin_dir: location(system::DISTRIBUTION_BIN_DIR),
            cwd: location(system::CWD),
        },
        resolved,
        host_command_checks,
        current_project_setup,
        current_project_resolved: config.project.as_ref().map(|project| {
            let plan = |plan: &crate::config::environment::EnvPlan| {
                serde_json::to_value(plan).expect("only text is stored")
            };
            serde_json::json!({
                "env": plan(&project.env_resolved),
                "commands": project
                    .commands
                    .iter()
                    .map(|rule| serde_json::json!({"env": plan(&rule.env_resolved)}))
                    .collect::<Vec<_>>(),
            })
        }),
        host_brokered,
        host_file: config.host_file.as_ref().map(|h| h.to_universal()),
        settings_file: config.settings_file.as_ref().map(|s| s.to_universal()),
        egress,
        dev_container,
        compose,
        setup: system.setup_record().clone(),
        loaded_from: system.loaded_from().clone(),
    })
}

/// The universal configuration as compact JSON, ending with a newline.
/// (Compact, to stay well within `MAX_UNIVERSAL_FILE_BYTES`; a tool such as
/// `jq` lays it out for reading.)
pub fn to_json(universal: &Universal) -> String {
    let mut text = serde_json::to_string(universal).expect("only JSON-ready values are stored");
    text.push('\n');
    text
}

fn path_text(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

/// Convert a YAML value read from `file` (at `key`), recording what JSON
/// can't hold: numbers that aren't finite, and keys that aren't single values.
pub(crate) fn yaml_to_json(
    value: &Yaml,
    file: &Path,
    key: &str,
    errors: &mut Vec<ConfigError>,
) -> Json {
    let mut error = |message: &str| errors.push(ConfigError::new(Some(file), key, message));
    match value {
        Yaml::Null => Json::Null,
        Yaml::Bool(b) => Json::Bool(*b),
        Yaml::Number(n) => {
            if let Some(i) = n.as_i64() {
                Json::from(i)
            } else if let Some(u) = n.as_u64() {
                Json::from(u)
            } else {
                match n.as_f64().and_then(Number::from_f64) {
                    Some(number) => Json::Number(number),
                    None => {
                        error("JSON can't hold this number");
                        Json::Null
                    }
                }
            }
        }
        Yaml::String(s) => Json::String(s.clone()),
        Yaml::Sequence(items) => Json::Array(
            items
                .iter()
                .enumerate()
                .map(|(i, item)| yaml_to_json(item, file, &index_key(key, i), errors))
                .collect(),
        ),
        Yaml::Mapping(map) => {
            let mut object = Map::new();
            for (k, v) in map {
                let name = match k {
                    Yaml::String(s) => s.clone(),
                    Yaml::Number(n) => n.to_string(),
                    Yaml::Bool(b) => b.to_string(),
                    _ => {
                        errors.push(ConfigError::new(
                            Some(file),
                            key,
                            "keys must be single values",
                        ));
                        continue;
                    }
                };
                let converted = yaml_to_json(v, file, &child_key(key, &name), errors);
                object.insert(name, converted);
            }
            Json::Object(object)
        }
        // Tags are refused when the files are read.
        Yaml::Tagged(_) => {
            error("YAML tags aren't supported");
            Json::Null
        }
    }
}

/// `host-brokered`: the project's commands as written, each with `program`
/// what `program_of` gives (`null` for none) and `env` its whole plan.
fn brokered(
    project: &crate::config::project::ProjectConfig,
    errors: &mut Vec<ConfigError>,
    program_of: impl Fn(&crate::config::project::CommandRule) -> Option<String>,
) -> Vec<Json> {
    project
        .commands
        .iter()
        .zip(&project.raw_commands)
        .enumerate()
        .map(|(i, (rule, raw))| {
            let key = index_key("commands", i);
            let mut entry = match yaml_to_json(raw, &project.path, &key, errors) {
                Json::Object(entry) => entry,
                _ => Map::new(),
            };
            entry.insert(
                "program".to_string(),
                program_of(rule).map_or(Json::Null, Json::String),
            );
            let env = serde_json::to_value(&rule.env_plan).expect("only text is stored");
            entry.insert("env".to_string(), env);
            Json::Object(entry)
        })
        .collect()
}

/// For tests that need a `host-brokered` list without accepted settings:
/// the universal configuration, with `host-brokered` made from the
/// project's commands as they'd be accepted (each program found on the
/// `PATH`, each environment its whole plan).
#[cfg(test)]
pub(crate) fn build_brokering_project(config: &FullConfig) -> Result<Universal, ConfigErrors> {
    let mut universal = build(config)?;
    let Some(project) = &config.project else {
        return Ok(universal);
    };
    let mut errors = Vec::new();
    universal.host_brokered = brokered(project, &mut errors, |rule| {
        config
            .system
            .find_program(rule.program_name())
            .map(|p| path_text(&p))
    });
    if errors.is_empty() {
        Ok(universal)
    } else {
        Err(ConfigErrors(errors))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::system::Env;
    use crate::config::testing::TempDir;
    use crate::config::{ConfigErrors, LoadOptions, load_all_with_env};
    #[cfg(unix)]
    use std::path::PathBuf;

    const DEV_ENV: &str = "user: ubuntu\nmounts:\n  project-clone: /workspace\n  persistent-store: /store\n  setup: /setup\nbroker-bin: /usr/local/bin/scoter-container\nsshd-port: 22022\nextra:\n  ratio: 0.5\n  1: one\n";

    #[cfg(unix)]
    fn tool(dir: &TempDir, name: &str) -> PathBuf {
        use std::os::unix::fs::PermissionsExt;
        let path = dir.write(name, "#!/bin/sh\n");
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        path
    }

    impl UniversalSection {
        #[cfg(unix)]
        fn with_programs(self, programs: &[(&str, Option<String>)]) -> Self {
            UniversalSection {
                programs: programs
                    .iter()
                    .map(|(k, v)| (k.to_string(), v.clone()))
                    .collect(),
                ..self
            }
        }
    }

    fn load(dir: &TempDir, project: Option<&str>, setup: &str) -> FullConfig {
        let options = LoadOptions {
            project_dir: project.map(|p| {
                dir.write("proj/.surf-scoter.d/project.yaml", p);
                dir.join("proj")
            }),
            ..LoadOptions::default()
        };
        dir.write("home/setup.yaml", setup);
        let env = Env {
            scoter_home: Some(dir.join("home")),
            path: Some(dir.join("bin").into_os_string()),
            ..Env::default()
        };
        load_all_with_env(&options, env).unwrap()
    }

    #[cfg(unix)]
    #[test]
    fn full_configuration() {
        let dir = TempDir::new();
        let podman = tool(&dir, "bin/podman");
        let aws = tool(&dir, "bin/aws");
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        let config = load(
            &dir,
            Some(concat!(
                "container:\n  dev-container-path: ./env\n",
                "vcs: git\n",
                "env:\n  allow: [LANG]\n  error: ['SECRET_*']\n  set: {CONF: '${ssh:config-file}', HOME: '@HOME@'}\n",
                "commands:\n",
                "  - command: aws\n    args: [s3, ls, {any: {prefix: 's3://b/'}}]\n",
                "    env:\n      allow: ['AWS_*']\n      drop: [AWS_SESSION_TOKEN]\n",
                "      default: {AWS_REGION: us-east-1}\n",
                "  - {command: deploy, program: not-installed-deploy, args: []}\n",
            )),
            concat!(
                "docker:\n  programs:\n    exec: podman\n  runs:\n    build: ${exec} build -t {x:tag} '{x:dir}/a b'\n",
                "hoodoo:\n  programs:\n    exec: podman\n    helper: my-hoodoo\n  runs:\n    go: ${exec}\n    help: ${helper} --help\n",
                "ssh:\n  paths:\n    config-file: ./ssh/config\n",
                "  values:\n    port: 22022\n    ratio: 0.5\n    debug: false\n    unset: null\n    note: '${config-file} {x:keep}'\n",
                "scoter:\n  paths:\n    distribution-dir: /opt/scoter\n    note: ${ssh:config-file}\n",
                "  path-lists:\n    compose: [./compose, /etc/compose]\n",
                "  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n",
            ),
        );
        let universal = build_brokering_project(&config).unwrap();
        let p = |path: &PathBuf| path.display().to_string();
        assert_eq!(
            universal.active_config_locations.project_config,
            Some(p(&dir.join("proj/.surf-scoter.d/project.yaml")))
        );
        assert_eq!(universal.setup.files.len(), 1);
        assert_eq!(
            universal.setup.files[0].file,
            p(&dir.join("home/setup.yaml"))
        );
        // No `./`: the path is canonical.
        assert_eq!(
            universal.active_config_locations.dev_container_path,
            Some(p(&dir.join("proj/.surf-scoter.d/env")))
        );
        let strings =
            |items: &[&str]| -> Vec<String> { items.iter().map(|s| s.to_string()).collect() };
        let section = |paths: &[(&str, Option<String>)], runs: &[(&str, Option<Vec<String>>)]| {
            UniversalSection {
                paths: paths
                    .iter()
                    .map(|(k, v)| (k.to_string(), v.clone()))
                    .collect(),
                programs: BTreeMap::new(),
                runs: runs
                    .iter()
                    .map(|(k, v)| (k.to_string(), v.clone()))
                    .collect(),
                path_lists: BTreeMap::new(),
                value_lists: BTreeMap::new(),
                values: BTreeMap::new(),
                project_files: BTreeMap::new(),
                egress_hosts: BTreeMap::new(),
                role_variants: BTreeMap::new(),
            }
        };
        let ssh_config = p(&dir.join("proj/ssh/config"));
        let podman_text = p(&podman);
        assert_eq!(
            universal.resolved,
            BTreeMap::from([
                (
                    "docker".to_string(),
                    section(
                        &[],
                        // Quotes are removed, and the path with a space is one argument.
                        &[(
                            "build",
                            Some(strings(&[
                                &podman_text,
                                "build",
                                "-t",
                                "{x:tag}",
                                "{x:dir}/a b"
                            ]))
                        )],
                    )
                    .with_programs(&[("exec", Some(podman_text.clone()))]),
                ),
                // `helper` isn't there: it, and the command using it, are null.
                (
                    "hoodoo".to_string(),
                    section(
                        &[],
                        &[("go", Some(strings(&[&podman_text]))), ("help", None),],
                    )
                    .with_programs(&[("exec", Some(podman_text.clone())), ("helper", None)]),
                ),
                (
                    "scoter".to_string(),
                    UniversalSection {
                        path_lists: BTreeMap::from([(
                            "compose".to_string(),
                            // Kept whether or not they're there.
                            Some(vec![
                                p(&dir.join("proj/compose")),
                                "/etc/compose".to_string()
                            ]),
                        )]),
                        values: BTreeMap::from([
                            (
                                "project-file-name".to_string(),
                                ScalarValue::String("project.yaml".to_string()),
                            ),
                            (
                                "project-files-dir".to_string(),
                                ScalarValue::String(".surf-scoter.d".to_string()),
                            ),
                            (
                                "project-id".to_string(),
                                ScalarValue::String(crate::config::system::environment_id(
                                    &dir.join("proj"),
                                )),
                            ),
                        ]),
                        ..section(
                            &[
                                (
                                    "dev-container-path",
                                    Some(p(&dir.join("proj/.surf-scoter.d/env")))
                                ),
                                ("distribution-bin-dir", Some("/opt/scoter/bin".to_string())),
                                ("distribution-dir", Some("/opt/scoter".to_string())),
                                ("note", Some(ssh_config.clone())),
                                ("config-dir", Some(p(&dir.join("proj/.surf-scoter.d")))),
                                (
                                    "project-config",
                                    Some(p(&dir.join("proj/.surf-scoter.d/project.yaml")))
                                ),
                                ("project-dir", Some(p(&dir.join("proj")))),
                                ("user-dir", Some(p(&dir.join("home")))),
                                ("user-setup-file", Some(p(&dir.join("home/setup.yaml")))),
                            ],
                            &[],
                        )
                    },
                ),
                (
                    "ssh".to_string(),
                    UniversalSection {
                        values: BTreeMap::from([
                            ("debug".to_string(), ScalarValue::Bool(false)),
                            // Only text is expanded; `{x:...}` is kept as text.
                            (
                                "note".to_string(),
                                ScalarValue::String(format!("{ssh_config} {{x:keep}}"))
                            ),
                            ("port".to_string(), ScalarValue::Int(22022)),
                            ("ratio".to_string(), ScalarValue::Float(0.5)),
                            ("unset".to_string(), ScalarValue::Null),
                        ]),
                        ..section(&[("config-file", Some(ssh_config.clone()))], &[])
                    },
                ),
            ]),
        );

        let json: Json = serde_json::from_str(&to_json(&universal)).unwrap();
        // The locations are also the `scoter` section's paths; the project's
        // id and branch, its values (text, to build paths from).
        let active = json["active-config-locations"].as_object().unwrap();
        assert_eq!(active.len(), 14);
        for (key, value) in active {
            let group = if key == "project-id" || key == "project-branch" {
                "values"
            } else {
                "paths"
            };
            let path = &json["resolved"]["scoter"][group][key];
            if value.is_null() {
                assert!(path.is_null(), "{key}");
            } else {
                assert_eq!(path, value, "{key}");
            }
        }
        // Programs are their own group, found on the `PATH`, and recorded as written.
        assert_eq!(json["resolved"]["docker"]["programs"]["exec"], podman_text);
        assert_eq!(
            json["resolved"]["docker"]["paths"],
            Json::Object(Map::new())
        );
        assert_eq!(
            json["setup"]["files"][0]["sections"]["docker"]["programs"]["exec"],
            "podman"
        );
        // Values keep their JSON types.
        let values = &json["resolved"]["ssh"]["values"];
        assert_eq!(values["port"], 22022);
        assert_eq!(values["ratio"], 0.5);
        assert_eq!(values["debug"], false);
        assert_eq!(values["unset"], Json::Null);
        assert!(values.as_object().unwrap().contains_key("unset"));
        assert_eq!(
            json["resolved"]["scoter"]["path-lists"]["compose"][1],
            "/etc/compose"
        );
        // The history of the inputs is its own block.
        assert_eq!(
            json["loaded-from"]["project-config"],
            serde_json::json!([p(&dir.join("proj/.surf-scoter.d/project.yaml"))])
        );
        assert_eq!(
            json["setup"].as_object().unwrap().len(),
            1,
            "{}",
            json["setup"]
        );
        // The project file, as written, `vcs` included.
        assert_eq!(json["current-project-setup"]["vcs"], "git");
        // Each `env` block resolved on its own: `${...}` expanded, `@NAME@` left.
        let resolved = &json["current-project-resolved"];
        assert_eq!(resolved["env"]["set"]["CONF"], ssh_config);
        assert_eq!(resolved["env"]["set"]["HOME"], "@HOME@");
        assert_eq!(resolved["commands"][0]["env"]["allow"][0], "AWS_*");
        assert_eq!(
            resolved["commands"][0]["env"]["default"]["AWS_REGION"],
            "us-east-1"
        );
        assert_eq!(resolved["commands"][1]["env"]["allow"], Json::Array(vec![]));
        assert_eq!(
            json["current-project-setup"]["container"]["dev-container-path"],
            "./env"
        );
        assert_eq!(
            json["current-project-setup"]["commands"][1]["program"],
            "not-installed-deploy"
        );
        assert_eq!(json["host-brokered"][0]["command"], "aws");
        assert_eq!(json["host-brokered"][0]["program"], p(&aws));
        assert_eq!(
            json["host-brokered"][0]["args"][2]["any"]["prefix"],
            "s3://b/"
        );
        assert_eq!(json["host-brokered"][1]["program"], Json::Null);
        // Each command's whole environment, expanded: the project's `env`
        // with the command's added.
        assert_eq!(
            json["host-brokered"][0]["env"],
            serde_json::json!({
                "allow": ["LANG", "AWS_*"],
                "drop": ["AWS_SESSION_TOKEN"],
                "error": ["SECRET_*"],
                // `@NAME@` is for the program running the commands.
                "set": {"CONF": ssh_config, "HOME": "@HOME@"},
                "default": {"AWS_REGION": "us-east-1"},
            })
        );
        assert_eq!(
            json["host-brokered"][1]["env"],
            serde_json::json!({
                "allow": ["LANG"],
                "drop": [],
                "error": ["SECRET_*"],
                "set": {"CONF": ssh_config, "HOME": "@HOME@"},
                "default": {},
            })
        );
        // The project file keeps them as written.
        assert_eq!(
            json["current-project-setup"]["env"]["set"]["CONF"],
            "${ssh:config-file}"
        );
        assert_eq!(
            json["dev-container"]["broker-bin"],
            "/usr/local/bin/scoter-container"
        );
        assert_eq!(json["dev-container"]["sshd-port"], 22022);
        assert_eq!(json["dev-container"]["extra"]["ratio"], 0.5);
        assert_eq!(json["dev-container"]["extra"]["1"], "one");
        assert!(to_json(&universal).ends_with("}\n"));
    }

    #[test]
    fn without_project() {
        let dir = TempDir::new();
        let config = load(&dir, None, "ssh:\n  paths:\n    home: /h/.ssh\n");
        let json: Json =
            serde_json::from_str(&to_json(&build_brokering_project(&config).unwrap())).unwrap();
        let active = &json["active-config-locations"];
        assert_eq!(active["project-config"], Json::Null);
        assert!(json.get("project-config").is_none());
        // Kept, though it isn't there.
        assert_eq!(json["resolved"]["ssh"]["paths"]["home"], "/h/.ssh");
        for group in ["programs", "runs", "path-lists", "value-lists", "values"] {
            assert_eq!(json["resolved"]["ssh"][group], Json::Object(Map::new()));
        }
        // Only where the user's setup file was found.
        let home = |p: &str| dir.join(p).display().to_string();
        assert_eq!(
            json["resolved"]["scoter"]["paths"],
            serde_json::json!({
                "user-dir": home("home"),
                "user-setup-file": home("home/setup.yaml"),
            })
        );
        assert_eq!(active["dev-container-path"], Json::Null);
        assert_eq!(json["dev-container"], Json::Null);
        assert_eq!(json["host-brokered"], Json::Array(vec![]));
        assert!(json.get("lookup-paths").is_none());
    }

    #[test]
    fn yaml_conversion_errors() {
        let mut errors = Vec::new();
        let value: Yaml =
            yaml_serde::from_str("a: .nan\nb: [1, .inf]\n? [x]\n: y\nok: 1.5\n").unwrap();
        let json = yaml_to_json(&value, Path::new("/f.yaml"), "", &mut errors);
        let messages: Vec<String> = errors.iter().map(ToString::to_string).collect();
        assert_eq!(
            messages,
            [
                "/f.yaml: a: JSON can't hold this number",
                "/f.yaml: b[1]: JSON can't hold this number",
                "/f.yaml: keys must be single values",
            ]
        );
        assert_eq!(json["ok"], 1.5);
        assert_eq!(json["b"][0], 1);
    }

    // ---- host-commands checks ----

    /// Load the user's and the distribution's setup files, with `bin` as
    /// the `PATH`.
    fn load_setups(dir: &TempDir, user: &str, dist: &str) -> Result<FullConfig, Vec<String>> {
        dir.write("home/setup.yaml", user);
        dir.write("dist/setup.yaml", dist);
        let options = LoadOptions {
            distribution_dir: Some(dir.join("dist")),
            ..LoadOptions::default()
        };
        let env = Env {
            scoter_home: Some(dir.join("home")),
            path: Some(dir.join("bin").into_os_string()),
            ..Env::default()
        };
        load_all_with_env(&options, env).map_err(error_texts)
    }

    fn error_texts(errors: ConfigErrors) -> Vec<String> {
        errors
            .0
            .into_iter()
            .map(|e| format!("{}: {}", e.key.unwrap_or_default(), e.message))
            .collect()
    }

    fn combined(dir: &TempDir, user: &str, dist: &str) -> Result<Combined, Vec<String>> {
        let config = load_setups(dir, user, dist)?;
        build_brokering_project(&config)
            .map(|u| u.host_command_checks)
            .map_err(error_texts)
    }

    fn ids(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    #[cfg(unix)]
    #[test]
    fn host_command_checks_combined() {
        use crate::config::host_commands::{Action, MappedCommand, Verdict};
        let dir = TempDir::new();
        let sh = tool(&dir, "bin/sh");
        let podman = tool(&dir, "bin/podman");
        let python = tool(&dir, "bin/python3.12");
        let mytool = dir.join("bin/mytool");
        std::os::unix::fs::symlink(&sh, &mytool).unwrap();
        let checks = combined(
            &dir,
            concat!(
                "docker:\n  programs:\n    exec: podman\n",
                "  host-commands:\n    docker:\n      action: warn\n      reason: mounts\n",
                "      command-map:\n        docker: ${exec}\n",
                "mine:\n  host-commands:\n    tools:\n      action: allow\n      reason: mine\n",
                "      command-map: {mytool: mytool, py: python3.12}\n",
            ),
            concat!(
                "verification:\n  host-commands:\n",
                "    shells: {action: refuse, reason: shell, commands: [sh, bash]}\n",
                "    interpreters: {action: refuse, reason: interp, name-patterns: ['python*']}\n",
                "    code-options: {action: warn, reason: opts, options: [-c]}\n",
                "    shims: {action: refuse, reason: shim, paths: ['${scoter:distribution-dir}/shims']}\n",
            ),
        )
        .unwrap();
        let p = |path: &PathBuf| Some(path.display().to_string());
        let mapped = |program: Option<String>, checks: &[&str]| MappedCommand {
            program,
            checks: ids(checks),
        };
        assert_eq!(
            checks.command_map,
            BTreeMap::from([
                ("bash".to_string(), mapped(None, &["verification:shells"])),
                ("docker".to_string(), mapped(p(&podman), &["docker:docker"])),
                ("mytool".to_string(), mapped(p(&mytool), &["mine:tools"])),
                ("py".to_string(), mapped(p(&python), &["mine:tools"])),
                ("sh".to_string(), mapped(p(&sh), &["verification:shells"])),
            ])
        );
        let verdict = |action, checks: &[&str]| Verdict {
            action,
            checks: ids(checks),
            overridden: Vec::new(),
        };
        assert_eq!(
            checks.commands,
            BTreeMap::from([
                (
                    "bash".to_string(),
                    verdict(Action::Refuse, &["verification:shells"])
                ),
                (
                    "docker".to_string(),
                    verdict(Action::Warn, &["docker:docker"])
                ),
                // The same file as `sh`.
                (
                    "mytool".to_string(),
                    verdict(Action::Refuse, &["mine:tools", "verification:shells"])
                ),
                // By the base name of its executable.
                (
                    "py".to_string(),
                    verdict(Action::Refuse, &["mine:tools", "verification:interpreters"])
                ),
                // And the other way around.
                (
                    "sh".to_string(),
                    verdict(Action::Refuse, &["mine:tools", "verification:shells"])
                ),
            ])
        );
        let shims = &checks.checks["verification:shims"];
        assert_eq!(shims.paths, [dir.join("dist/shims").display().to_string()]);
        assert_eq!(
            shims.files,
            [dir.join("dist/setup.yaml").display().to_string()]
        );
        assert_eq!(checks.checks["verification:code-options"].options, ["-c"]);
        assert!(checks.notices.is_empty(), "{:?}", checks.notices);
    }

    fn messages(notices: &[host_commands::Notice]) -> Vec<String> {
        notices.iter().map(|n| n.message.clone()).collect()
    }

    #[cfg(unix)]
    #[test]
    fn host_command_overrides() {
        use crate::config::host_commands::{Action, NoticeValue, Overridden};
        let dir = TempDir::new();
        tool(&dir, "bin/sh");
        tool(&dir, "bin/ksh");
        let checks = combined(
            &dir,
            concat!(
                "verification:\n  host-commands:\n    ksh-ok:\n      action: allow\n      reason: mine\n",
                "      commands: [ksh, zsh]\n      overrides: ['verification:shells', 'verification:gone']\n",
            ),
            concat!(
                "verification:\n  host-commands:\n",
                "    shells: {action: refuse, reason: shell, commands: [sh, ksh]}\n",
                "    korn: {action: warn, reason: korn, commands: [ksh]}\n",
            ),
        )
        .unwrap();
        // First the most restrictive of the matching checks (refuse); then
        // the override takes `shells`' place, and `korn` still applies.
        let ksh = &checks.commands["ksh"];
        assert_eq!(ksh.action, Action::Warn);
        assert_eq!(
            ksh.checks,
            ids(&["verification:korn", "verification:ksh-ok"])
        );
        assert_eq!(
            ksh.overridden,
            [Overridden {
                check: "verification:shells".to_string(),
                by: "verification:ksh-ok".to_string()
            }]
        );
        assert_eq!(checks.commands["sh"].action, Action::Refuse);
        assert!(checks.commands["sh"].overridden.is_empty());
        // Nothing to override: an override alone doesn't decide a command.
        assert!(!checks.commands.contains_key("zsh"));
        assert_eq!(
            messages(&checks.notices),
            [
                "`verification:ksh-ok` overrides `verification:shells` for the command `zsh`, which `verification:shells` doesn't match; the override does nothing for it",
                "`verification:ksh-ok` overrides `verification:gone`, which isn't set; the override does nothing",
            ]
        );
        let user = dir.join("home/setup.yaml").display().to_string();
        let dist = dir.join("dist/setup.yaml").display().to_string();
        let notice = &checks.notices[0];
        assert_eq!(notice.id, "override-not-matched");
        assert_eq!(notice.sources, [user.clone(), dist]);
        assert_eq!(
            notice.parameters["name"],
            NoticeValue::Text("zsh".to_string())
        );
        assert_eq!(checks.notices[1].id, "override-target-unset");
        assert_eq!(checks.notices[1].sources, [user]);
    }

    #[cfg(unix)]
    #[test]
    fn host_command_override_errors() {
        let dir = TempDir::new();
        tool(&dir, "bin/ksh");
        tool(&dir, "bin/git");
        let errors = combined(
            &dir,
            concat!(
                "a:\n  host-commands:\n",
                "    one: {action: warn, reason: r, commands: [ksh], overrides: ['h:shells']}\n",
                "    two: {action: allow, reason: r, commands: [ksh], overrides: ['h:shells']}\n",
                "    three: {action: allow, reason: r, commands: [ksh], overrides: ['a:one']}\n",
                "    c: {action: allow, reason: r, commands: [git], options: [-c], overrides: ['h:git']}\n",
                "    e: {action: allow, reason: r, commands: [git], options: [-e], overrides: ['h:git']}\n",
                "    all: {action: allow, reason: r, commands: [git], overrides: ['h:git']}\n",
            ),
            concat!(
                "h:\n  host-commands:\n",
                "    shells: {action: refuse, reason: r, commands: [ksh]}\n",
                "    git: {action: warn, reason: r, commands: [git], options: [-c, -e]}\n",
            ),
        )
        .unwrap_err();
        assert_eq!(
            errors,
            [
                // `a:all` covers every option; `a:c` and `a:e` cover different ones.
                "a.host-commands.c: overrides `h:git` for `git`, as `a:all` does; only one override can say what a check becomes for a command",
                "a.host-commands.e: overrides `h:git` for `git`, as `a:all` does; only one override can say what a check becomes for a command",
                "a.host-commands.three: overrides `a:one`, which is an override itself; an override can only replace checks without `overrides`",
                "a.host-commands.two: overrides `h:shells` for `ksh`, as `a:one` does; only one override can say what a check becomes for a command",
            ]
        );
    }

    #[cfg(unix)]
    #[test]
    fn host_command_errors() {
        let dir = TempDir::new();
        let sh = tool(&dir, "bin/sh");
        let podman = tool(&dir, "bin/podman");
        let errors = combined(
            &dir,
            concat!(
                "verification:\n  host-commands:\n    shells: {action: refuse, reason: r, commands: [sh]}\n",
                "a:\n  host-commands:\n    one: {action: warn, reason: r, command-map: {docker: podman}}\n",
                "c:\n  host-commands:\n    x: {action: warn, reason: r, commands: [sh], overrides: ['c:x']}\n",
            ),
            concat!(
                "b:\n  host-commands:\n    two: {action: warn, reason: r, command-map: {docker: sh}}\n",
                "    relax: {action: allow, reason: r, commands: [sh], overrides: ['verification:shells']}\n",
            ),
        )
        .unwrap_err();
        assert_eq!(
            errors,
            [
                format!(
                    "b.host-commands.two: maps `docker` to {}, but `a:one` maps it to {}; a command runs one program, so change or override one of them",
                    sh.display(),
                    podman.display()
                ),
                format!(
                    "b.host-commands.relax: overrides `verification:shells`, from a higher priority setup file ({}); a check can only override checks from its own file or a lower priority one",
                    dir.join("home/setup.yaml").display()
                ),
                "c.host-commands.x: can't override itself".to_string(),
            ]
        );
    }

    #[cfg(unix)]
    #[test]
    fn host_program_in_project() {
        let dir = TempDir::new();
        let tool_path = tool(&dir, "proj/tool");
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        let config = load(
            &dir,
            Some("container:\n  dev-container-path: ./env\nvcs: git\n"),
            concat!(
                "p:\n  host-commands:\n    c: {action: warn, reason: r, command-map: {tool: ./tool}}\n",
                "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n",
            ),
        );
        assert_eq!(
            error_texts(build_brokering_project(&config).unwrap_err()),
            [format!(
                "p.host-commands.c: `tool` runs {}, which is in the project (`scoter:project-dir`); a host command never runs a program from the project",
                tool_path.display()
            )]
        );
    }

    #[test]
    fn host_command_replacements() {
        let dir = TempDir::new();
        let checks = combined(
            &dir,
            concat!(
                "verification:\n  host-commands:\n",
                "    shells: {action: warn, reason: mine, commands: [sh]}\n",
                "    runners: null\n",
                "    same: {action: refuse, reason: mine, commands: [x, y]}\n",
            ),
            concat!(
                "verification:\n  host-commands:\n",
                "    shells: {action: refuse, reason: shell, commands: [sh, ksh, nu]}\n",
                "    runners: {action: refuse, reason: run, commands: [env]}\n",
                "    same: {action: warn, reason: theirs, commands: [x]}\n",
            ),
        )
        .unwrap();
        let user = dir.join("home/setup.yaml").display().to_string();
        let dist = dir.join("dist/setup.yaml").display().to_string();
        assert_eq!(
            messages(&checks.notices),
            [
                format!(
                    "{user} removes `verification:runners`, so {dist}'s check no longer applies, nor will what it adds later"
                ),
                format!(
                    "{user} replaces `verification:shells` from {dist} without its commands `ksh`, `nu`; what {dist} adds to it later won't apply (`overrides` relaxes a check without replacing it)"
                ),
                format!(
                    "{user} replaces `verification:shells` from {dist} with `warn` in place of `refuse`"
                ),
            ]
        );
        let ids_of: Vec<&str> = checks.notices.iter().map(|n| n.id.as_str()).collect();
        assert_eq!(
            ids_of,
            [
                "check-removed",
                "check-replaced-without",
                "check-replaced-less-restrictive"
            ]
        );
        assert_eq!(
            checks.notices[1].parameters["entries"],
            host_commands::NoticeValue::List(ids(&["ksh", "nu"]))
        );
        assert!(
            checks
                .notices
                .iter()
                .all(|n| n.sources == [user.clone(), dist.clone()])
        );
        // The check in effect is the user's; the distribution's is hidden.
        assert_eq!(
            checks.checks["verification:shells"].files,
            [user.clone(), dist.clone()]
        );
        assert!(!checks.checks.contains_key("verification:runners"));
        assert_eq!(checks.checks["verification:same"].reason, "mine");
    }

    #[cfg(unix)]
    #[test]
    fn host_checks_survive_universal() {
        let dir = TempDir::new();
        tool(&dir, "bin/sh");
        let config = load_setups(
            &dir,
            "a:\n  host-commands:\n    c: {action: warn, reason: r, commands: [sh], overrides: ['b:d']}\n",
            "b:\n  host-commands:\n    d: {action: refuse, reason: r, commands: [sh]}\n    e: null\n",
        )
        .unwrap();
        let first = build_brokering_project(&config).unwrap();
        let file = dir.write("universal.json", &to_json(&first));
        let env = Env {
            path: Some(dir.join("bin").into_os_string()),
            ..Env::default()
        };
        let again = crate::config::load_universal_with_env(&file, env).unwrap();
        assert_eq!(
            build_brokering_project(&again).unwrap().host_command_checks,
            first.host_command_checks
        );
        assert_eq!(first.setup, again.system.setup_record().clone());
    }

    #[test]
    fn project_clone_mount() {
        let dir = TempDir::new();
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "home/setup.yaml",
            "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n",
        );
        let clone = dir.join("clone");
        let load = |project: &str| {
            dir.write("proj/.surf-scoter.d/project.yaml", project);
            let options = LoadOptions {
                project_dir: Some(dir.join("proj")),
                project_clone_dir: Some(clone.clone()),
                ..LoadOptions::default()
            };
            let env = Env {
                scoter_home: Some(dir.join("home")),
                ..Env::default()
            };
            load_all_with_env(&options, env)
        };
        let with_mount = |path: &str| {
            format!(
                "container:\n  dev-container-path: ./env\n  mounts:\n    project-clone: {path}\n"
            )
        };

        // The container's own, without the project's.
        let config = load("container:\n  dev-container-path: ./env\n").unwrap();
        assert_eq!(config.mounts().unwrap().project_clone, "/workspace");

        let config = load(&with_mount("/src/p")).unwrap();
        assert_eq!(config.mounts().unwrap().project_clone, "/src/p");
        assert_eq!(config.mounts().unwrap().setup, "/setup");
        let universal = build(&config).unwrap();
        let json: Json = serde_json::from_str(&to_json(&universal)).unwrap();
        assert_eq!(
            json["current-project-setup"]["container"]["mounts"]["project-clone"],
            "/src/p"
        );
        assert_eq!(
            json["resolved"]["scoter"]["paths"]["project-clone-dir"],
            clone.display().to_string()
        );
        // `scoter-host` works it out again from the file.
        let file = dir.write("universal.json", &to_json(&universal));
        let again = crate::config::load_universal_with_env(&file, Env::default()).unwrap();
        assert_eq!(again.mounts().unwrap().project_clone, "/src/p");

        // It can't land on, or in, another mount.
        for path in ["/setup", "/setup/p", "/store/p"] {
            let message = load(&with_mount(path)).unwrap_err().to_string();
            assert!(
                message.contains("container.mounts.project-clone"),
                "{path}: {message}"
            );
        }
    }

    #[cfg(unix)]
    #[test]
    fn no_accepted_no_host_brokered() {
        let dir = TempDir::new();
        tool(&dir, "bin/aws");
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        let config = load(
            &dir,
            Some(
                "container:\n  dev-container-path: ./env\ncommands:\n  - {command: aws, args: [s3, ls]}\n",
            ),
            "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n",
        );
        let universal = build(&config).unwrap();
        assert!(universal.host_brokered.is_empty());
        // The project is still there, as a record.
        assert_eq!(
            universal.current_project_setup.as_ref().unwrap()["commands"][0]["command"],
            "aws"
        );
    }

    #[test]
    fn setup_limits_secrets_to_tls_ports() {
        let dir = TempDir::new();
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "proj/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\negress:\n  - {host: a.example.com, protocol: https, secrets: [A_TOKEN]}\n  - {host: b.example.com, protocol: https, port: 8443, secrets: [B_TOKEN]}\n  - {host: c.example.com, protocol: https, port: 8443}\n",
        );
        let with_ports = |ports: &str| {
            dir.write(
                "home/setup.yaml",
                &format!(
                    "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n{ports}"
                ),
            );
            let options = LoadOptions {
                project_dir: Some(dir.join("proj")),
                ..LoadOptions::default()
            };
            let env = Env {
                scoter_home: Some(dir.join("home")),
                ..Env::default()
            };
            load_all_with_env(&options, env)
        };
        // Only a rule with secrets is held to the list; one without isn't.
        assert_eq!(
            error_texts(
                with_ports("dev-env:\n  value-lists:\n    network-gateway-tls-ports: ['443']\n")
                    .unwrap_err()
            ),
            [
                "egress[1].port: a rule with `secrets` must be on a port in your setup's `dev-env: value-lists: network-gateway-tls-ports` (443), not 8443"
            ]
        );
        assert!(
            with_ports(
                "dev-env:\n  value-lists:\n    network-gateway-tls-ports: ['443', '8443']\n"
            )
            .is_ok()
        );
        // No list: no port, so every rule with secrets is refused.
        assert_eq!(
            error_texts(with_ports("").unwrap_err()),
            [
                "egress[0].port: a rule with `secrets` must be on a port in your setup's `dev-env: value-lists: network-gateway-tls-ports` (none), not 443",
                "egress[1].port: a rule with `secrets` must be on a port in your setup's `dev-env: value-lists: network-gateway-tls-ports` (none), not 8443",
            ]
        );
    }

    #[test]
    fn setup_refuses_egress_wildcard() {
        let dir = TempDir::new();
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "proj/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\negress:\n  - {host: '*.github.io', protocol: tls}\n  - {host: '*.example.com', protocol: tls}\n",
        );
        dir.write(
            "home/setup.yaml",
            "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\nverification:\n  value-lists:\n    egress-refused-wildcards: [github.io, co.uk]\n",
        );
        let options = LoadOptions {
            project_dir: Some(dir.join("proj")),
            ..LoadOptions::default()
        };
        let env = Env {
            scoter_home: Some(dir.join("home")),
            ..Env::default()
        };
        let errors = error_texts(load_all_with_env(&options, env.clone()).unwrap_err());
        assert_eq!(
            errors,
            [
                "egress[0].host: '*.github.io' would allow every name under `github.io`, where anyone can have one (your setup's `verification: value-lists: egress-refused-wildcards`)"
            ]
        );

        // The Public Suffix List files the setup names: a wildcard on a public
        // suffix is refused, but not on an exception to a wildcard rule.
        dir.write("psl.dat", "// A sample.\nexample.com\n*.ck\n!www.ck\n");
        dir.write(
            "proj/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\negress:\n  - {host: '*.example.com', protocol: tls}\n  - {host: '*.a.ck', protocol: tls}\n  - {host: '*.www.ck', protocol: tls}\n",
        );
        let with_list = |list: &str| {
            dir.write(
                "home/setup.yaml",
                &format!(
                    "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\nverification:\n  path-lists:\n    public-suffix-lists: ['{list}']\n"
                ),
            );
            load_all_with_env(&options, env.clone())
        };
        let psl = dir.join("psl.dat").display().to_string();
        assert_eq!(
            error_texts(with_list(&psl).unwrap_err()),
            [
                "egress[0].host: '*.example.com' would allow every name under `example.com`, where anyone can have one (a public suffix, in your setup's `verification: path-lists: public-suffix-lists`)",
                "egress[1].host: '*.a.ck' would allow every name under `a.ck`, where anyone can have one (a public suffix, in your setup's `verification: path-lists: public-suffix-lists`)",
            ]
        );
        // A file that isn't there is an error, not a list with nothing in it.
        let errors = error_texts(with_list("/no/such/psl.dat").unwrap_err());
        assert!(
            errors[0].contains("https://publicsuffix.org/list/public_suffix_list.dat"),
            "{errors:?}"
        );
    }

    // ---- the host file ----

    /// A project whose configuration (a copy, `copy/`) runs `aws` (as
    /// `aws-cli`) and `ls`, and options with its host file `host` for them.
    #[cfg(unix)]
    fn host_file_project(dir: &TempDir, host: &str) -> (LoadOptions, Env, PathBuf) {
        dir.write(
            "proj/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\n",
        );
        dir.write("copy/env/Dockerfile", "FROM scratch\n");
        dir.write("copy/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "copy/project.yaml",
            "container:\n  dev-container-path: ./env\ncommands:\n  - {command: aws, program: aws-cli, args: [s3, ls]}\n  - {command: aws, program: aws-cli, args: [sts]}\n  - {command: ls, args: []}\n",
        );
        dir.write(
            "home/setup.yaml",
            "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n",
        );
        let file = dir.write("host.json", host);
        let options = LoadOptions {
            project_dir: Some(dir.join("proj")),
            config_dir: Some(dir.join("copy")),
            host_file: Some(file.clone()),
            ..LoadOptions::default()
        };
        let env = Env {
            scoter_home: Some(dir.join("home")),
            ..Env::default()
        };
        (options, env, file)
    }

    #[cfg(unix)]
    fn host_json(entries: &[(&str, &Path)]) -> String {
        let programs: Map<String, Json> = entries
            .iter()
            .map(|(name, path)| {
                (
                    name.to_string(),
                    serde_json::json!({
                        "path": path.display().to_string(),
                        "real": crate::config::canonical(path).unwrap_or(path.to_path_buf()).display().to_string(),
                        "origin": "resolved",
                    }),
                )
            })
            .collect();
        serde_json::json!({"$schema": crate::config::host_file::SCHEMA, "programs": programs})
            .to_string()
    }

    #[cfg(unix)]
    #[test]
    fn host_brokered_from_host_file() {
        let dir = TempDir::new();
        let aws = tool(&dir, "bin/aws");
        let ls = tool(&dir, "bin/ls");
        let host = host_json(&[("aws-cli", &aws), ("ls", &ls)]);
        let (options, env, file) = host_file_project(&dir, &host);
        let config = load_all_with_env(&options, env.clone()).unwrap();
        let universal = build(&config).unwrap();
        let programs: Vec<&Json> = universal
            .host_brokered
            .iter()
            .map(|c| &c["program"])
            .collect();
        let (aws, ls) = (aws.display().to_string(), ls.display().to_string());
        assert_eq!(
            programs,
            [
                &Json::String(aws.clone()),
                &Json::String(aws),
                &Json::String(ls.clone())
            ]
        );
        assert_eq!(universal.host_brokered[1]["args"][0], "sts");
        assert!(universal.host_brokered[0]["env"].is_object());
        let host_file = universal.host_file.as_ref().unwrap();
        assert_eq!(host_file["file"], file.display().to_string());
        assert_eq!(
            host_file["contents"]["programs"]["ls"]["origin"],
            "resolved"
        );
        // The gateway's rules are the configuration's (none here).
        assert_eq!(
            universal.egress.as_ref().unwrap()["rules"],
            Json::Array(vec![])
        );

        // `scoter-host` reads it back, and checks the programs again.
        let suc = dir.write("suc.json", &to_json(&universal));
        let loaded = crate::config::load_universal_with_env(&suc, env).unwrap();
        assert_eq!(loaded.host_file, config.host_file);
        assert_eq!(
            loaded.project.as_ref().unwrap().commands[2]
                .program
                .as_deref(),
            Some(ls.as_str())
        );
        let private = |mode: u32| {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&suc, std::fs::Permissions::from_mode(mode)).unwrap()
        };
        private(0o644);
        let problems = crate::config::host_file::check_for_run(&suc, loaded.host_file.as_ref());
        assert!(
            problems[0].to_string().contains("others can use it"),
            "{problems:?}"
        );
        private(0o600);
        assert!(
            crate::config::host_file::check_for_run(&suc, loaded.host_file.as_ref()).is_empty()
        );
        std::fs::remove_file(dir.join("bin/ls")).unwrap();
        let problems = crate::config::host_file::check_for_run(&suc, loaded.host_file.as_ref());
        assert_eq!(problems.len(), 1);
        assert!(
            problems[0]
                .to_string()
                .contains("isn't an executable file any more")
        );
    }

    /// A project, its configuration's copy (`copy/`) and a distribution
    /// with a frame, the Squid gateway (the default) and Envoy's.
    fn settings_project(dir: &TempDir, settings: &str) -> (LoadOptions, Env, PathBuf) {
        dir.write(
            "proj/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\n",
        );
        dir.write("copy/env/Dockerfile", "FROM scratch\n");
        dir.write("copy/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "copy/project.yaml",
            "container:\n  dev-container-path: ./env\n",
        );
        dir.write(
            "dist/setup.yaml",
            concat!(
                "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n",
                "dev-env:\n  role-variants:\n    gateway: squid\n",
                "  path-lists:\n    compose-search: [\"${scoter:distribution-dir}/defaults\"]\n",
            ),
        );
        dir.write(
            "dist/defaults/frame.yaml",
            "version: 1\ncompose: {services: {gateway: {}}}\nroles: {gateway: {}}\n",
        );
        for name in ["squid", "envoy"] {
            dir.write(
                &format!("dist/defaults/gateway/{name}.yaml"),
                &format!("role: gateway\nframe: 1\nsetup:\n  dev-env:\n    values:\n      network-gateway-name: {name}\n"),
            );
        }
        let file = dir.write("settings.yaml", settings);
        let options = LoadOptions {
            project_dir: Some(dir.join("proj")),
            config_dir: Some(dir.join("copy")),
            distribution_dir: Some(dir.join("dist")),
            no_setup_search: true,
            settings_file: Some(file.clone()),
            ..LoadOptions::default()
        };
        (options, Env::default(), file)
    }

    #[test]
    fn settings_file_in_universal() {
        let dir = TempDir::new();
        let (options, env, file) = settings_project(&dir, "roles: {gateway: envoy}\ncpus: 2\n");
        let config = load_all_with_env(&options, env.clone()).unwrap();
        let universal = build(&config).unwrap();
        let settings = universal.settings_file.as_ref().unwrap();
        assert_eq!(settings["file"], file.display().to_string());
        assert_eq!(settings["contents"]["cpus"], 2);
        // Its roles choose the gateway, whose settings follow.
        let gateway = |u: &Universal| u.compose.as_ref().unwrap().variants["gateway"].name.clone();
        assert_eq!(gateway(&universal), "envoy");
        assert_eq!(
            config
                .system
                .get("dev-env", "network-gateway-name")
                .as_deref(),
            Some("envoy")
        );

        // Carried over when the generator starts from it...
        let suc = dir.write("suc.json", &to_json(&universal));
        let carried = LoadOptions {
            universal: Some(suc.clone()),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let again = build(&load_all_with_env(&carried, env.clone()).unwrap()).unwrap();
        assert_eq!(again.settings_file, universal.settings_file);
        assert_eq!(gateway(&again), "envoy");
        let loaded = crate::config::load_universal_with_env(&suc, env.clone()).unwrap();
        assert_eq!(loaded.settings_file, config.settings_file);

        // ...but not to another configuration, which has none.
        let other = LoadOptions {
            settings_file: None,
            universal: Some(suc),
            ..options.clone()
        };
        let other = build(&load_all_with_env(&other, env.clone()).unwrap()).unwrap();
        assert_eq!(other.settings_file, None);
        assert_eq!(gateway(&other), "squid");

        // A settings file needs its configuration, and must be right.
        let alone = LoadOptions {
            config_dir: None,
            ..options.clone()
        };
        let errors = load_all_with_env(&alone, env.clone())
            .unwrap_err()
            .to_string();
        assert!(errors.contains("--settings-file needs"), "{errors}");
        dir.write("settings.yaml", "roles: {gateway: nope}\n");
        let errors = load_all_with_env(&options, env)
            .and_then(|config| build(&config).map(|_| ()))
            .unwrap_err()
            .to_string();
        assert!(errors.contains("nope"), "{errors}");
    }

    #[cfg(unix)]
    #[test]
    fn host_file_checked() {
        let dir = TempDir::new();
        let aws = tool(&dir, "bin/aws");
        let in_project = tool(&dir, "proj/tools/ls");
        let errors = |host: &str, change: &dyn Fn(&mut LoadOptions)| {
            let (mut options, env, _) = host_file_project(&dir, host);
            change(&mut options);
            error_texts(load_all_with_env(&options, env).unwrap_err())
        };
        let same = |_: &mut LoadOptions| {};

        // A program the commands run is missing; one they don't is listed.
        let found = errors(&host_json(&[("aws-cli", &aws), ("extra", &aws)]), &same);
        assert_eq!(found.len(), 2, "{found:?}");
        assert!(found[0].contains("has no `ls`"), "{found:?}");
        assert!(
            found[1].contains("programs.extra") && found[1].contains("isn't a program"),
            "{found:?}"
        );

        // Never a program from the project.
        let found = errors(&host_json(&[("aws-cli", &aws), ("ls", &in_project)]), &same);
        assert_eq!(found.len(), 1, "{found:?}");
        assert!(
            found[0].contains("is in the project (`scoter:project-dir`)"),
            "{found:?}"
        );

        // A path that's now another file.
        let host = host_json(&[("aws-cli", &aws), ("ls", &aws)]).replacen(
            &format!("\"real\":\"{}\"", aws.display()),
            "\"real\":\"/elsewhere/aws\"",
            1,
        );
        let found = errors(&host, &same);
        assert!(found.iter().any(|e| e.contains("is now")), "{found:?}");

        // It goes with a configuration.
        let fine = host_json(&[("aws-cli", &aws), ("ls", &aws)]);
        let found = errors(&fine, &|o| o.config_dir = None);
        assert!(
            found.iter().any(|e| e.contains("needs the configuration")),
            "{found:?}"
        );
    }

    // ---- project-files and egress-hosts checks ----

    #[test]
    fn simple_checks() {
        let dir = TempDir::new();
        dir.write(
            "dist/setup.yaml",
            concat!(
                "verification:\n",
                "  project-files:\n",
                "    secrets: {action: warn, reason: secrets, patterns: [.env, .aws/]}\n",
                "    keys: {action: refuse, reason: keys, patterns: ['*.pem']}\n",
                "  egress-hosts:\n",
                "    code-hosts: {action: warn, reason: uploads, hosts: [github.com, '*.githubusercontent.com']}\n",
            ),
        );
        let load = |user: &str| {
            dir.write("home/setup.yaml", user);
            let options = LoadOptions {
                distribution_dir: Some(dir.join("dist")),
                ..LoadOptions::default()
            };
            let env = Env {
                scoter_home: Some(dir.join("home")),
                ..Env::default()
            };
            load_all_with_env(&options, env).and_then(|config| build(&config))
        };
        // The user's file replaces one, removes another, and relaxes a third for one host.
        let universal = load(concat!(
            "verification:\n",
            "  project-files:\n",
            "    secrets: {action: refuse, reason: mine, patterns: [.env]}\n",
            "    keys: null\n",
            "  egress-hosts:\n",
            "    our-git: {action: allow, reason: ours, hosts: [github.com], overrides: ['verification:code-hosts']}\n",
        ))
        .unwrap();
        let section = &universal.resolved["verification"];
        assert_eq!(
            section.project_files.keys().collect::<Vec<_>>(),
            ["secrets"]
        );
        assert_eq!(section.project_files["secrets"].patterns, [".env"]);
        assert_eq!(
            section.egress_hosts.keys().collect::<Vec<_>>(),
            ["code-hosts", "our-git"]
        );
        let json: Json = serde_json::from_str(&to_json(&universal)).unwrap();
        assert_eq!(
            json["resolved"]["verification"]["egress-hosts"]["our-git"]["overrides"][0],
            "verification:code-hosts"
        );
        // Other sections have none, and the file says nothing of them.
        assert!(json["resolved"]["scoter"].get("project-files").is_none());
        // Overrides must name a check of the same group that's set, and not an override.
        let errors = error_texts(
            load(concat!(
                "verification:\n",
                "  egress-hosts:\n",
                "    a: {action: allow, reason: r, hosts: [x.example.com], overrides: ['verification:secrets']}\n",
                "    b: {action: allow, reason: r, hosts: [github.com], overrides: ['verification:code-hosts']}\n",
                "    c: {action: allow, reason: r, hosts: [github.com], overrides: ['verification:b']}\n",
            ))
            .unwrap_err(),
        );
        assert_eq!(
            errors,
            [
                "verification.egress-hosts.a.overrides[0]: `verification:secrets` isn't one of the `egress-hosts` checks set",
                "verification.egress-hosts.c.overrides[0]: `verification:b` is an override itself; override the check it overrides",
            ]
        );
        // A reference to one is an error.
        assert!(load("other:\n  values:\n    x: ${verification:code-hosts}\n").is_err());
    }

    // ---- the project's id and branch ----

    #[test]
    fn project_id_and_branch() {
        let dir = TempDir::new();
        dir.write("proj/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("proj/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "proj/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\n",
        );
        dir.write(
            "home/setup.yaml",
            "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\nproject-state:\n  paths:\n    per-branch: /w/${scoter:project-id}/${scoter:project-branch}\n",
        );
        let env = || Env {
            scoter_home: Some(dir.join("home")),
            ..Env::default()
        };
        let options = LoadOptions {
            project_dir: Some(dir.join("proj")),
            project_branch: Some("feature/../x".to_string()),
            ..LoadOptions::default()
        };
        let universal = build(&load_all_with_env(&options, env()).unwrap()).unwrap();
        let id = crate::config::system::environment_id(&dir.join("proj"));
        let active = &universal.active_config_locations;
        assert_eq!(active.project_id.as_deref(), Some(id.as_str()));
        assert_eq!(active.project_branch.as_deref(), Some("feature-..-x"));
        assert_eq!(
            universal.resolved["project-state"].paths["per-branch"],
            Some(format!("/w/{id}/feature-..-x"))
        );
        // Carried over by a later run from the universal file.
        let first = dir.write("first.json", &to_json(&universal));
        let again = LoadOptions {
            universal: Some(first),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let carried = build(&load_all_with_env(&again, env()).unwrap()).unwrap();
        assert_eq!(
            carried.active_config_locations.project_branch.as_deref(),
            Some("feature-..-x")
        );
        assert_eq!(
            carried.active_config_locations.project_id.as_deref(),
            Some(id.as_str())
        );
        // With the same project given again too (a review's runs do); not
        // with another.
        let same = LoadOptions {
            project_dir: Some(dir.join("proj")),
            ..again.clone()
        };
        let carried = build(&load_all_with_env(&same, env()).unwrap()).unwrap();
        assert_eq!(
            carried.active_config_locations.project_branch.as_deref(),
            Some("feature-..-x")
        );
        dir.write("other/.surf-scoter.d/env/Dockerfile", "FROM scratch\n");
        dir.write("other/.surf-scoter.d/env/dev-env.yaml", DEV_ENV);
        dir.write(
            "other/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: ./env\n",
        );
        let other = LoadOptions {
            project_dir: Some(dir.join("other")),
            ..again.clone()
        };
        let carried = build(&load_all_with_env(&other, env()).unwrap()).unwrap();
        assert_eq!(carried.active_config_locations.project_branch, None);
        // The setup can't set them.
        dir.write(
            "home/setup.yaml",
            "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n    project-id: mine\n",
        );
        assert!(load_all_with_env(&options, env()).is_err());
    }
}
