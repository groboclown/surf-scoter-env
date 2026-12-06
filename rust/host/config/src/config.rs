//! The Surf Scoter configuration, gathered from all its sources.
//!
//!   * The system setup files (`system`): per-computer settings, such as which
//!     executables to use and how, and the search paths.  See
//!     `docs/system-config-file.md`.
//!   * The project configuration file (`project`): which dev container the
//!     project uses, and the commands its clients may run on the host.  See
//!     `docs/project-configuration-file.md`.
//!   * The dev container's `dev-env.yaml` (`dev_env`): how to run that
//!     container.  See `docs/project-dockerfile.md`.
//!
//! `load_all` reads them all.  It doesn't stop at the first problem: it
//! reports as many as it can find, so they can all be fixed at once.
//!
//! It can also start from a universal configuration file made earlier (see
//! `universal`): its system setup is used as written, without reading the
//! setup files again, and its project file is used unless another is given.
//! That allows building the configuration up in steps.

pub mod command;
pub mod compose;
pub mod dev_env;
pub mod egress;
pub mod environment;
pub mod host_commands;
pub mod host_file;
pub mod pattern;
pub mod project;
pub mod public_suffix;
pub mod read;
pub mod settings_file;
pub mod simple_checks;
pub mod system;

use std::fmt;
use std::path::{Path, PathBuf};

use serde::Deserialize;

use dev_env::DevContainer;
use environment::{EnvPlan, EnvRules};
use host_file::HostFile;
use project::ProjectConfig;
use settings_file::SettingsFile;
use system::{Env, LoadedFrom, SetupBase, SetupInputs, SetupOptions, SetupRecord, SystemConfig};

use crate::universal::ActiveConfigLocations;

/// The `scoter` section's `path-lists` key searched for a `dev-container: NAME`.
pub const DEV_CONTAINERS_SEARCH: &str = "dev-containers-search";

/// Where a container found by name is looked for: the config directory,
/// which holds the project's own containers, then the `dev-containers-search`
/// directories.  The config directory is searched without being listed, as
/// the list can't name anything in the project.
fn containers_search(system: &SystemConfig) -> Vec<PathBuf> {
    let config_dir = system.get_path(system::SCOTER_SECTION, system::CONFIG_DIR);
    config_dir
        .into_iter()
        .chain(system.path_list(system::SCOTER_SECTION, DEV_CONTAINERS_SEARCH))
        .collect()
}

/// The `scoter` section's `value-lists` key listing the domains an egress
/// wildcard (`*.`) can't be on.
pub const EGRESS_REFUSED_WILDCARDS: &str = "egress-refused-wildcards";

/// The `verification` section's `path-lists` key naming the Public Suffix
/// List files: the domains an egress wildcard can't be on, beyond
/// `egress-refused-wildcards`.
pub const PUBLIC_SUFFIX_LISTS: &str = "public-suffix-lists";

/// The domains an egress wildcard (`*.DOMAIN`) can't be on: the setup's
/// `egress-refused-wildcards`, and the public suffixes in the Public Suffix
/// List files it names (`public-suffix-lists`).
#[derive(Debug, Default)]
pub struct RefusedWildcards {
    listed: Vec<String>,
    suffixes: public_suffix::SuffixList,
}

impl RefusedWildcards {
    /// The setup's refused domains; a suffix list that can't be read is an error.
    pub fn load(system: &SystemConfig) -> (Self, Vec<ConfigError>) {
        let mut errors = Vec::new();
        let mut suffixes = public_suffix::SuffixList::default();
        for file in system.path_list(system::VERIFICATION_SECTION, PUBLIC_SUFFIX_LISTS) {
            match read::read_limited_to(&file, read::MAX_UNIVERSAL_FILE_BYTES) {
                Ok(text) => suffixes.add(&text),
                Err(m) => errors.push(ConfigError::new(
                    Some(&file),
                    "",
                    format!(
                        "{m} (it's in your setup's `verification: path-lists: {PUBLIC_SUFFIX_LISTS}`; the list is at https://publicsuffix.org/list/public_suffix_list.dat)"
                    ),
                )),
            }
        }
        let listed = system.value_list(system::VERIFICATION_SECTION, EGRESS_REFUSED_WILDCARDS);
        (RefusedWildcards { listed, suffixes }, errors)
    }

    /// Why a wildcard on `domain` is refused, if it is.
    pub fn reason(&self, domain: &str) -> Option<String> {
        let domain = domain.to_ascii_lowercase();
        if self.listed.iter().any(|d| d.eq_ignore_ascii_case(&domain)) {
            Some(format!(
                "your setup's `verification: value-lists: {EGRESS_REFUSED_WILDCARDS}`"
            ))
        } else if self.suffixes.is_public_suffix(&domain) {
            Some(format!(
                "a public suffix, in your setup's `verification: path-lists: {PUBLIC_SUFFIX_LISTS}`"
            ))
        } else {
            None
        }
    }
}

/// The project's egress rules the setup refuses: wildcards on a domain it
/// refuses them on, and secrets on a port it doesn't let a gateway read TLS on.
fn egress_problems(
    project: &ProjectConfig,
    refused: &RefusedWildcards,
    system: &SystemConfig,
) -> Vec<ConfigError> {
    let mut errors = project.wildcard_problems(&|domain| refused.reason(domain));
    let tls_ports =
        egress::ports_of(&system.value_list(egress::GATEWAY_SECTION, egress::GATEWAY_TLS_PORTS));
    errors.extend(project.secret_port_problems(&tls_ports));
    errors
}

/// The `scoter` section's `values` key naming the project files directory.
pub use system::PROJECT_FILES_DIR;

/// Where to find the configuration.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LoadOptions {
    /// The project directory (`--project-dir`), if any: the directory holding
    /// the project files directory, with the project file in it.
    pub project_dir: Option<PathBuf>,
    /// Where the project file and the project's container directories are read
    /// from (`--config-dir`): a copy of the project's files.  Without it, the
    /// project files directory in the project directory.
    pub config_dir: Option<PathBuf>,
    /// The root of the repository holding the project (`--vcs-root`), as
    /// `scoter` found it from the setup's VCS sections.  It must hold the
    /// project directory.
    pub vcs_root: Option<PathBuf>,
    /// The project's branch (`--project-branch`), as the VCS section's
    /// `current-branch` gave it; `scoter:project-branch` is it made safe as a
    /// path part.
    pub project_branch: Option<String>,
    /// The host directories mounted in the dev container: the project's clone (`--project-clone-dir`)
    /// and the settings directory (`--dev-container-settings-dir`).
    pub project_clone_dir: Option<PathBuf>,
    pub dev_container_settings_dir: Option<PathBuf>,
    /// Where a distribution installed Surf Scoter, if it did.
    pub distribution_dir: Option<PathBuf>,
    /// A universal configuration file to start from.
    pub universal: Option<PathBuf>,
    /// Don't look for the user's setup file or the install directory's.
    pub no_setup_search: bool,
    /// The configuration's host file (`--host-file`): where each of its
    /// commands' programs is.  It goes with `--config-dir`.
    pub host_file: Option<PathBuf>,
    /// The configuration's settings file (`--settings-file`): your own
    /// settings for its dev environment.  It goes with `--config-dir`.
    pub settings_file: Option<PathBuf>,
}

/// What `load_all` uses from a universal configuration file: the setup, and
/// the values that were in effect.
#[derive(Debug, Deserialize)]
#[serde(rename_all = "kebab-case")]
struct UniversalInput {
    #[serde(default)]
    active_config_locations: ActiveConfigLocations,
    setup: SetupRecord,
    #[serde(default)]
    loaded_from: LoadedFrom,
    /// The project file and `dev-env.yaml`, as written; only
    /// `load_universal` uses them.
    #[serde(default)]
    current_project_setup: Option<serde_json::Value>,
    #[serde(default)]
    dev_container: Option<serde_json::Value>,
    /// The commands, as they run.
    #[serde(default)]
    host_brokered: Vec<serde_json::Value>,
    /// The host file `host-brokered` was built from: its file, and its contents.
    #[serde(default)]
    host_file: Option<HostFileInput>,
    /// The settings file the setup's role variants follow: its file, and its contents.
    #[serde(default)]
    settings_file: Option<HostFileInput>,
}

/// A universal configuration file's `host-file` or `settings-file`.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct HostFileInput {
    file: PathBuf,
    contents: serde_json::Value,
}

impl UniversalInput {
    fn inputs(&self) -> SetupInputs {
        let active = &self.active_config_locations;
        SetupInputs {
            user_setup_file: active.user_setup_file.clone(),
            user_dir: active.user_dir.clone(),
            distribution_dir: active.distribution_dir.clone(),
            distribution_bin_dir: active.distribution_bin_dir.clone(),
        }
    }
}

/// Read a universal configuration file made earlier.
fn read_universal(path: &Path) -> Result<UniversalInput, ConfigError> {
    let text = read::read_limited_to(path, read::MAX_UNIVERSAL_FILE_BYTES)
        .map_err(|m| ConfigError::new(Some(path), "", m))?;
    serde_json::from_str(&text).map_err(|e| {
        ConfigError::new(
            Some(path),
            "",
            format!("not a universal configuration file: {e}"),
        )
    })
}

/// The whole configuration.
#[derive(Debug)]
pub struct FullConfig {
    pub system: SystemConfig,
    /// Only when a project file was given.
    pub project: Option<ProjectConfig>,
    /// The project's dev container; present whenever `project` is.
    pub dev_container: Option<DevContainer>,
    /// The configuration's host file, when given.
    pub host_file: Option<HostFile>,
    /// The configuration's settings file, when given (or carried over).
    pub settings_file: Option<SettingsFile>,
}

impl FullConfig {
    /// The dev container's mounts, with the project's `container: mounts:
    /// project-clone` in place of the container's own; `None` without a dev
    /// container.
    pub fn mounts(&self) -> Option<dev_env::Mounts> {
        let dev = self.dev_container.as_ref()?;
        Some(effective_mounts(self.project.as_ref(), &dev.env.mounts))
    }
}

/// `mounts`, with the project's `container: mounts: project-clone` in place
/// of the container's own.
fn effective_mounts(project: Option<&ProjectConfig>, mounts: &dev_env::Mounts) -> dev_env::Mounts {
    let mut mounts = mounts.clone();
    if let Some(clone) = project.and_then(|p| p.project_clone_mount.as_ref()) {
        mounts.project_clone = clone.clone();
    }
    mounts
}

/// The problem with the project's `container: mounts: project-clone`, if it
/// lands on, or in, another of the dev container's mounts.
fn project_mount_problems(
    project: Option<&ProjectConfig>,
    dev: Option<&DevContainer>,
) -> Vec<ConfigError> {
    let (Some(project), Some(dev)) = (project, dev) else {
        return Vec::new();
    };
    if project.project_clone_mount.is_none() {
        return Vec::new();
    }
    let mounts = effective_mounts(Some(project), &dev.env.mounts);
    dev_env::mounts_overlap(&mounts.named())
        .map(|problem| {
            ConfigError::new(
                Some(&project.path),
                "container.mounts.project-clone",
                format!("{problem}, in {}", dev.env_file().display()),
            )
        })
        .into_iter()
        .collect()
}

/// With the project's files read from a copy (`--config-dir`), the values
/// that name the live project files directory: an environment value a
/// command gets, once its `${section:key}` references are expanded.  The run
/// reads only the copy, so a value can't hand the live files to a program
/// on the host instead.
fn live_files_problems(project: &ProjectConfig, system: &SystemConfig) -> Vec<ConfigError> {
    let (Some(project_dir), Some(files_dir)) = (
        system.get_path(system::SCOTER_SECTION, system::PROJECT_DIR),
        system.get(system::SCOTER_SECTION, system::PROJECT_FILES_DIR),
    ) else {
        return Vec::new();
    };
    let live = project_dir.join(&files_dir);
    // Windows reads `/` as `\`, and names regardless of case: a value of
    // `${scoter:project-dir}/.surf-scoter.d` (`C:\proj/.surf-scoter.d`) or
    // `c:\PROJ\.surf-scoter.d` names `C:\proj\.surf-scoter.d` all the same.
    let fold = |text: &str| {
        if cfg!(windows) {
            text.replace('/', "\\").to_lowercase()
        } else {
            text.to_string()
        }
    };
    let mut names = vec![fold(&live.display().to_string())];
    if let Ok(real) = canonical(&live) {
        names.push(fold(&real.display().to_string()));
    }
    let names_live = |value: &str| {
        let value = fold(value);
        names.iter().any(|name| {
            value.match_indices(name.as_str()).any(|(at, _)| {
                let after = &value[at + name.len()..];
                after.is_empty() || after.starts_with(['/', std::path::MAIN_SEPARATOR, ':', ' '])
            })
        })
    };
    let mut errors = Vec::new();
    let mut check = |plan: &environment::EnvPlan, key: &str| {
        for (kind, values) in [("set", &plan.set), ("default", &plan.default)] {
            for (name, value) in values {
                if names_live(value) {
                    errors.push(ConfigError::new(
                        Some(&project.path),
                        &child_key(&child_key(key, kind), name),
                        format!(
                            "names the project's live files ({}); a run reads only your configuration, so nothing may point a program at them",
                            live.display()
                        ),
                    ));
                }
            }
        }
    };
    check(&project.env_resolved, "env");
    for (i, rule) in project.commands.iter().enumerate() {
        check(
            &rule.env_resolved,
            &child_key(&index_key("commands", i), "env"),
        );
    }
    errors
}

/// Read the whole configuration, using the process environment to find the
/// user's setup file and executables.
pub fn load_all(options: &LoadOptions) -> Result<FullConfig, ConfigErrors> {
    load_all_with_env(options, Env::from_process())
}

/// Read the whole configuration from a universal configuration file alone,
/// using the process environment to find executables.
pub fn load_universal(path: &Path) -> Result<FullConfig, ConfigErrors> {
    load_universal_with_env(path, Env::from_process())
}

/// `load_universal`, with the environment given.
///
/// No other file is read: the setup comes from the file's `setup` record,
/// the project file and the dev container's `dev-env.yaml` from its
/// `project` and `dev-container` contents, and the locations (including
/// `cwd`) from its `active-config-locations`.
///
/// The project's commands are its `host-brokered` list, as written there:
/// each one's `program` (`null` making it unavailable) and its `env`, which
/// is already the whole plan, with only `@NAME@` left to expand (see
/// `expand_host_environments`).  The `project` contents are only a record of
/// what the list was made from.  So the configuration is the
/// one the file was made with, however the files change since; and the file
/// alone recreates it, say for debugging.
pub fn load_universal_with_env(path: &Path, mut env: Env) -> Result<FullConfig, ConfigErrors> {
    let path = absolute(path);
    let universal = read_universal(&path).map_err(|e| ConfigErrors(vec![e]))?;
    let active = &universal.active_config_locations;
    let mut errors = Vec::new();
    let mismatch = |key: &str, location: &str| {
        ConfigError::new(
            Some(&path),
            key,
            format!("goes with `active-config-locations.{location}`, which doesn't match it"),
        )
    };
    // JSON is YAML, so the contents are read as the files would be.
    let as_yaml = |contents: &serde_json::Value| read::parse_yaml(&contents.to_string());

    let project = match (&universal.current_project_setup, &active.project_config) {
        (Some(contents), Some(file)) => project::parse(&contents.to_string(), Path::new(file))
            .map_err(|e| errors.extend(e))
            .ok(),
        (None, None) => None,
        _ => {
            errors.push(mismatch("current-project-setup", "project-config"));
            None
        }
    };
    let dev_container = match (&universal.dev_container, &active.dev_container_path) {
        (Some(contents), Some(dir)) => {
            let dir = PathBuf::from(dir);
            let file = dir.join(dev_env::DEV_ENV_FILE);
            as_yaml(contents)
                .map_err(|m| vec![ConfigError::new(Some(&path), "dev-container", m)])
                .and_then(|value| dev_env::parse(value, &file))
                .map(|env| DevContainer { dir, env })
                .map_err(|e| errors.extend(e))
                .ok()
        }
        (None, None) => None,
        _ => {
            errors.push(mismatch("dev-container", "dev-container-path"));
            None
        }
    };
    if universal.current_project_setup.is_some() && universal.dev_container.is_none() {
        errors.push(ConfigError::new(
            Some(&path),
            "dev-container",
            "is missing; a project always has a dev container",
        ));
    }

    // As recorded, not wherever this program runs.
    env.cwd = active.cwd.as_ref().map(PathBuf::from);
    fn path_of(location: &Option<String>) -> Option<&Path> {
        location.as_deref().map(Path::new)
    }
    let inputs = universal.inputs();
    let setup = SetupOptions {
        project_dir: path_of(&active.project_dir),
        project_config: path_of(&active.project_config),
        config_dir: path_of(&active.config_dir),
        vcs_root: path_of(&active.vcs_root),
        project_branch: active.project_branch.as_deref(),
        project_clone_dir: path_of(&active.project_clone_dir),
        dev_container_settings_dir: path_of(&active.dev_container_settings_dir),
        dev_container: universal.dev_container.is_some(),
        no_search: true,
        base: Some(SetupBase {
            record: &universal.setup,
            loaded_from: &universal.loaded_from,
            origin: &path,
            inputs: &inputs,
        }),
        ..SetupOptions::default()
    };
    let mut system = system::load_with(&setup, env)
        .map_err(|e| errors.extend(e))
        .ok();
    if let (Some(system), Some(dev)) = (&mut system, &dev_container) {
        system.set_dev_container_path(&dev.dir);
    }
    let mut project = project;
    match (
        &mut project,
        brokered_commands(&universal.host_brokered, &path),
    ) {
        (Some(project), Ok((commands, raw))) => {
            project.commands = commands;
            project.raw_commands = raw;
        }
        // Commands without any project; a project that's wrong is reported above.
        (None, Ok((commands, _)))
            if !commands.is_empty()
                && universal.current_project_setup.is_none()
                && active.project_config.is_none() =>
        {
            errors.push(mismatch("host-brokered", "project-config"))
        }
        (None, Ok(_)) => {}
        (_, Err(e)) => errors.extend(e),
    }
    let refused = system.as_ref().map(|system| {
        let (refused, problems) = RefusedWildcards::load(system);
        errors.extend(problems);
        refused
    });
    if let (Some(refused), Some(project), Some(system)) = (&refused, &project, &system) {
        errors.extend(egress_problems(project, refused, system));
    }
    let host_file = universal.host_file.and_then(|input| {
        host_file::parse(input.contents, &input.file)
            .map_err(|e| errors.extend(e))
            .ok()
    });
    let settings_file = universal.settings_file.and_then(|input| {
        settings_file::parse(input.contents, &input.file)
            .map_err(|e| errors.extend(e))
            .ok()
    });
    errors.extend(project_mount_problems(
        project.as_ref(),
        dev_container.as_ref(),
    ));
    match system {
        Some(system) if errors.is_empty() => Ok(FullConfig {
            system,
            project,
            dev_container,
            host_file,
            settings_file,
        }),
        _ => Err(ConfigErrors(errors)),
    }
}

/// `load_all`, with the environment given.
pub fn load_all_with_env(options: &LoadOptions, env: Env) -> Result<FullConfig, ConfigErrors> {
    let mut errors = Vec::new();
    let universal_path = options.universal.as_deref().map(absolute);
    let universal = universal_path
        .as_deref()
        .and_then(|path| read_universal(path).map_err(|e| errors.push(e)).ok());
    let universal_inputs = universal.as_ref().map(UniversalInput::inputs);
    // Given, or carried over from the universal file.
    let project_dir = match &options.project_dir {
        // Without the directory, there's no project to read.
        Some(dir) if !tidy_dir(dir).is_dir() => {
            errors.push(ConfigError::new(
                Some(&tidy_dir(dir)),
                "",
                "the --project-dir directory doesn't exist",
            ));
            None
        }
        Some(dir) => Some(tidy_dir(dir)),
        None => universal
            .as_ref()
            .and_then(|u| u.active_config_locations.project_dir.as_ref())
            .map(PathBuf::from),
    };
    // Given, or else carried over.  They needn't exist yet.
    let carried = |given: &Option<PathBuf>,
                   active: fn(&ActiveConfigLocations) -> &Option<String>| {
        given.as_deref().map(absolute).or_else(|| {
            universal
                .as_ref()
                .and_then(|u| active(&u.active_config_locations).as_ref())
                .map(PathBuf::from)
        })
    };
    let project_clone_dir = carried(&options.project_clone_dir, |a| &a.project_clone_dir);
    // Given, or carried over with the project it was for.
    let config_dir = match &options.config_dir {
        // Kept, so the project files directory is never read in its place.
        Some(dir) if !tidy_dir(dir).is_dir() => {
            errors.push(ConfigError::new(
                Some(&tidy_dir(dir)),
                "",
                "the --config-dir directory doesn't exist",
            ));
            Some(tidy_dir(dir))
        }
        Some(dir) => Some(tidy_dir(dir)),
        None if options.project_dir.is_some() => None,
        None => universal
            .as_ref()
            .and_then(|u| u.active_config_locations.config_dir.as_ref())
            .map(PathBuf::from),
    };
    if config_dir.is_some() && project_dir.is_none() {
        errors.push(ConfigError::new(
            None,
            "",
            "--config-dir needs a project directory (--project-dir) to go with it",
        ));
    }
    // Given, or carried over with the project it was found for.
    let vcs_root = match &options.vcs_root {
        Some(root) => Some(tidy_dir(root)),
        None if options.project_dir.is_some() => None,
        None => universal
            .as_ref()
            .and_then(|u| u.active_config_locations.vcs_root.as_ref())
            .map(PathBuf::from),
    };
    if let Some(root) = &vcs_root {
        if !root.is_dir() {
            errors.push(ConfigError::new(
                Some(root),
                "",
                "the --vcs-root directory doesn't exist",
            ));
        } else if let Some(project) = project_dir.as_deref()
            && !project.starts_with(root)
        {
            errors.push(ConfigError::new(
                Some(root),
                "",
                format!(
                    "the --vcs-root directory doesn't hold the project directory {}",
                    project.display()
                ),
            ));
        }
    }
    let dev_container_settings_dir = carried(&options.dev_container_settings_dir, |a| {
        &a.dev_container_settings_dir
    });
    // Given, or carried over while the project is the one it was found for.
    let same_project = |u: &UniversalInput| {
        let canonical = |p: &Path| crate::config::canonical(p).unwrap_or_else(|_| p.to_path_buf());
        match (&options.project_dir, &u.active_config_locations.project_dir) {
            (None, _) => true,
            (Some(given), Some(was)) => canonical(&tidy_dir(given)) == canonical(Path::new(was)),
            (Some(_), None) => false,
        }
    };
    let project_branch = match &options.project_branch {
        Some(branch) => Some(branch.clone()),
        None => universal
            .as_ref()
            .filter(|u| same_project(u))
            .and_then(|u| u.active_config_locations.project_branch.clone()),
    };
    // The settings file goes with the configuration: given, or carried over
    // with it.  Read before the setup, as its `roles` choose variants.
    if options.settings_file.is_some() && config_dir.is_none() {
        errors.push(ConfigError::new(
            None,
            "",
            "--settings-file needs the configuration it's for (--config-dir) to go with it",
        ));
    }
    let carry_settings = options.config_dir.is_none() && options.project_dir.is_none();
    let settings_file = match &options.settings_file {
        Some(file) => settings_file::read(&absolute(file))
            .map_err(|e| errors.extend(e))
            .ok(),
        None if carry_settings => universal
            .as_ref()
            .and_then(|u| u.settings_file.as_ref())
            .and_then(|input| {
                settings_file::parse(input.contents.clone(), &input.file)
                    .map_err(|e| errors.extend(e))
                    .ok()
            }),
        None => None,
    };
    let setup = SetupOptions {
        distribution_dir: options.distribution_dir.as_deref(),
        project_dir: project_dir.as_deref(),
        project_branch: project_branch.as_deref(),
        // Worked out from the config directory, or else the project
        // directory, with the setup.
        project_config: None,
        config_dir: config_dir.as_deref(),
        find_project_config: true,
        vcs_root: vcs_root.as_deref(),
        project_clone_dir: project_clone_dir.as_deref(),
        dev_container_settings_dir: dev_container_settings_dir.as_deref(),
        // A project always has one.
        dev_container: project_dir.is_some(),
        no_search: options.no_setup_search,
        // Only a project given this time is recorded.
        record_project: options.project_dir.is_some(),
        replace_settings: true,
        settings: settings_file.as_ref(),
        base: universal
            .as_ref()
            .zip(universal_path.as_deref())
            .zip(universal_inputs.as_ref())
            .map(|((u, origin), inputs)| SetupBase {
                record: &u.setup,
                loaded_from: &u.loaded_from,
                origin,
                inputs,
            }),
    };
    // Without the universal file it was asked to start from, the result
    // would be misleading.
    let mut system = if options.universal.is_some() && universal.is_none() {
        None
    } else {
        system::load_with(&setup, env)
            .map_err(|e| errors.extend(e))
            .ok()
    };
    // The project file, where the setup says it is in the project directory.
    let project_path = system
        .as_ref()
        .and_then(|system| system.get_path(system::SCOTER_SECTION, system::PROJECT_CONFIG));
    let (mut project, container) = match project_path.as_deref() {
        Some(path) => {
            let (project, container) = project::load_checked(path);
            (project.map_err(|e| errors.extend(e)).ok(), container)
        }
        None => (None, None),
    };
    let lookup = match (&container, &system) {
        (Some(_), Some(system)) => Some(containers_search(system)),
        _ => None,
    };
    let dev_container = match (&container, project_path.as_deref(), lookup) {
        (Some(container), Some(path), Some(lookup)) => dev_env::find(container, path, &lookup)
            .map_err(|e| errors.extend(e))
            .ok(),
        _ => None,
    };
    if let (Some(system), Some(dev)) = (&mut system, &dev_container) {
        system.set_dev_container_path(&dev.dir);
    }
    // After the dev container and the project directory, as `env` values
    // can refer to them.
    let refused = system.as_ref().map(|system| {
        let (refused, problems) = RefusedWildcards::load(system);
        errors.extend(problems);
        refused
    });
    if let (Some(system), Some(project)) = (&system, &mut project) {
        errors.extend(plan_environments(project, system));
        if config_dir.is_some() {
            errors.extend(live_files_problems(project, system));
        }
    }
    if let (Some(refused), Some(project), Some(system)) = (&refused, &project, &system) {
        errors.extend(egress_problems(project, refused, system));
    }
    // Checked against the configuration's commands and this computer.
    if options.host_file.is_some() && config_dir.is_none() {
        errors.push(ConfigError::new(
            None,
            "",
            "--host-file needs the configuration it's for (--config-dir) to go with it",
        ));
    }
    let host_file = options.host_file.as_deref().and_then(|file| {
        let read = host_file::read(&absolute(file))
            .map_err(|e| errors.extend(e))
            .ok()?;
        if let Some(system) = &system {
            let problems = read.check(system, project.as_ref());
            if !problems.is_empty() {
                errors.extend(problems);
                return None;
            }
        }
        Some(read)
    });
    errors.extend(project_mount_problems(
        project.as_ref(),
        dev_container.as_ref(),
    ));
    match system {
        Some(system) if errors.is_empty() => Ok(FullConfig {
            system,
            project,
            dev_container,
            host_file,
            settings_file,
        }),
        _ => Err(ConfigErrors(errors)),
    }
}

/// The commands of a universal configuration file's `host-brokered` list
/// (from `file`), and each entry as written.
fn brokered_commands(
    entries: &[serde_json::Value],
    file: &Path,
) -> Result<project::ParsedCommands, Vec<ConfigError>> {
    const KEY: &str = "host-brokered";
    let error = |key: &str, message: String| ConfigError::new(Some(file), key, message);
    let list = serde_json::Value::Array(entries.to_vec());
    let value = read::parse_yaml(&list.to_string()).map_err(|m| vec![error(KEY, m)])?;
    let (mut commands, raw) = project::parse_command_list(value, KEY).map_err(|problems| {
        problems
            .into_iter()
            .map(|(key, message)| error(&key, message))
            .collect::<Vec<_>>()
    })?;
    let mut errors = Vec::new();
    for (i, (rule, entry)) in commands.iter_mut().zip(entries).enumerate() {
        match entry.get("program") {
            Some(serde_json::Value::Null) => rule.unavailable = true,
            // `scoter-host` runs it as it is, never looking it up.
            Some(serde_json::Value::String(program)) if Path::new(program).is_absolute() => {}
            _ => errors.push(error(
                &index_key(KEY, i),
                "needs `program`: the absolute path of the program found, or null".to_string(),
            )),
        }
        rule.env_plan = EnvPlan::as_written(&rule.env);
    }
    if errors.is_empty() {
        Ok((commands, raw))
    } else {
        Err(errors)
    }
}

/// Expand the `@NAME@` references in each command's `env_plan`, with the
/// environment `system` was loaded with: for the program that runs the
/// commands, once the configuration is loaded.
pub fn expand_host_environments(
    project: &mut ProjectConfig,
    system: &SystemConfig,
) -> Result<(), ConfigErrors> {
    let mut errors = Vec::new();
    for (i, rule) in project.commands.iter_mut().enumerate() {
        let key = child_key(&index_key("commands", i), "env");
        match rule.env_plan.expand_host(system, &key) {
            Ok(plan) => rule.env_plan = plan,
            Err(problems) => errors.extend(
                problems
                    .into_iter()
                    .map(|(key, message)| ConfigError::new(Some(&project.path), &key, message)),
            ),
        }
    }
    if errors.is_empty() {
        Ok(())
    } else {
        Err(ConfigErrors(errors))
    }
}

/// Work out each command's `env_plan`: the project's `env` with the
/// command's added, its `${section:key}` references expanded against
/// `system`.
fn plan_environments(project: &mut ProjectConfig, system: &SystemConfig) -> Vec<ConfigError> {
    let mut errors = Vec::new();
    let mut resolve = |rules: &EnvRules, key: &str| {
        EnvPlan::resolve(rules, system, key)
            .map_err(|problems| {
                errors.extend(
                    problems
                        .into_iter()
                        .map(|(key, message)| ConfigError::new(Some(&project.path), &key, message)),
                )
            })
            .unwrap_or_default()
    };
    let common = resolve(&project.env, "env");
    let own: Vec<EnvPlan> = project
        .commands
        .iter()
        .enumerate()
        .map(|(i, rule)| resolve(&rule.env, &child_key(&index_key("commands", i), "env")))
        .collect();
    for (rule, own) in project.commands.iter_mut().zip(own) {
        rule.env_plan = common.merged(&own);
        rule.env_resolved = own;
    }
    project.env_resolved = common;
    errors
}

/// A directory made absolute and canonical, so `-d ../other` reads as the
/// directory it is; as given (made absolute) if it can't be resolved.
fn tidy_dir(dir: &Path) -> PathBuf {
    canonical(dir).unwrap_or_else(|_| absolute(dir))
}

/// `path` made absolute (without resolving symlinks).
pub(crate) fn absolute(path: &Path) -> PathBuf {
    std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf())
}

/// `path` made absolute with every symlink resolved, as
/// `Path::canonicalize`, but in the plain form where Windows allows it.
///
/// On Windows, `canonicalize` gives a verbatim path (`\\?\C:\dir`), in which
/// `/` isn't a separator and `..` isn't resolved: a setting such as
/// `${scoter:project-dir}/containers` expanded from one names nothing.  So a
/// verbatim path that means the same as a plain one (`C:\dir`) is given as
/// that; any other (too long, a reserved name such as `NUL`, a name ending
/// in `.` or a space, a network share) is left verbatim.
pub fn canonical(path: &Path) -> std::io::Result<PathBuf> {
    let path = path.canonicalize()?;
    #[cfg(windows)]
    let path = plain_windows_path(path);
    Ok(path)
}

/// `path` without its `\\?\` prefix, when it's a drive path that reads the
/// same without it; else as it is.
#[cfg(any(windows, test))]
fn plain_windows_path(path: PathBuf) -> PathBuf {
    // The longest path the plain form allows (MAX_PATH less the end NUL).
    const MAX_PLAIN: usize = 259;
    const RESERVED: [&str; 4] = ["CON", "PRN", "AUX", "NUL"];
    let Some(plain) = path.to_str().and_then(|p| p.strip_prefix(r"\\?\")) else {
        return path;
    };
    let bytes = plain.as_bytes();
    let drive = bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && &bytes[1..3] == b":\\";
    let safe_name = |name: &str| {
        // The device names are reserved with any extension, and ignore case
        // and trailing spaces: `nul.txt`, `COM1 `.
        let stem = name
            .split('.')
            .next()
            .unwrap_or("")
            .trim_end()
            .to_ascii_uppercase();
        let numbered = |prefix: &str| {
            let mut rest = stem.strip_prefix(prefix).unwrap_or("").chars();
            matches!(
                (rest.next(), rest.next()),
                (Some('0'..='9' | '¹' | '²' | '³'), None)
            )
        };
        let device = RESERVED.contains(&stem.as_str()) || numbered("COM") || numbered("LPT");
        !name.is_empty()
            && name != "."
            && name != ".."
            && !name.ends_with(['.', ' '])
            && !name
                .chars()
                .any(|c| c.is_control() || "<>:\"/|?*".contains(c))
            && !device
    };
    // A trailing `\` only on the drive's root (`C:\`), which has no names.
    let names = plain.get(3..).unwrap_or("");
    if drive && plain.len() <= MAX_PLAIN && (names.is_empty() || names.split('\\').all(safe_name)) {
        PathBuf::from(plain)
    } else {
        path
    }
}

/// One problem in the configuration.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfigError {
    /// The file (or directory) it's in, if any.
    pub file: Option<PathBuf>,
    /// Where in the file, as a key path such as `commands[3].args[1]`.
    pub key: Option<String>,
    pub message: String,
}

impl ConfigError {
    pub fn new(file: Option<&Path>, key: &str, message: impl Into<String>) -> Self {
        ConfigError {
            file: file.map(Path::to_path_buf),
            key: (!key.is_empty()).then(|| key.to_string()),
            message: message.into(),
        }
    }
}

impl fmt::Display for ConfigError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(file) = &self.file {
            write!(f, "{}: ", file.display())?;
        }
        if let Some(key) = &self.key {
            write!(f, "{key}: ")?;
        }
        f.write_str(&self.message)
    }
}

/// All the problems found; never empty.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfigErrors(pub Vec<ConfigError>);

impl fmt::Display for ConfigErrors {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        for (i, error) in self.0.iter().enumerate() {
            if i > 0 {
                f.write_str("\n")?;
            }
            write!(f, "{error}")?;
        }
        Ok(())
    }
}

/// `parent.name`; either may be empty.
pub(crate) fn child_key(parent: &str, name: &str) -> String {
    match (parent.is_empty(), name.is_empty()) {
        (true, _) => name.to_string(),
        (false, true) => parent.to_string(),
        (false, false) => format!("{parent}.{name}"),
    }
}

/// `parent[i]`.
pub(crate) fn index_key(parent: &str, i: usize) -> String {
    format!("{parent}[{i}]")
}

#[cfg(test)]
pub(crate) mod testing {
    use std::fs;
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicUsize, Ordering};

    use super::ConfigError;
    use super::system::{self, Env, SystemConfig};

    /// `env`, with `dir` as `SURF_SCOTER_HOME`: the user's setup file is
    /// `dir/setup.yaml`.
    pub(crate) fn home_env(dir: &Path, env: Env) -> Env {
        Env {
            scoter_home: Some(dir.to_path_buf()),
            ..env
        }
    }

    /// Load the system configuration with `file` (named `setup.yaml` or
    /// `setup.yml`) as the user's setup file.
    pub(crate) fn load_setup(
        file: &Path,
        distribution_dir: Option<&Path>,
        project_dir: Option<&Path>,
        env: Env,
    ) -> Result<SystemConfig, Vec<ConfigError>> {
        let name = file.file_name().and_then(|n| n.to_str());
        assert!(
            matches!(name, Some("setup.yaml" | "setup.yml")),
            "{} must be named setup.yaml",
            file.display()
        );
        let env = home_env(file.parent().unwrap(), env);
        system::load(distribution_dir, project_dir, env)
    }

    /// `unix` (an absolute Unix path, such as `/opt/x`) made absolute on
    /// this system: on Windows, on drive `C:` (`C:/opt/x`).
    pub(crate) fn abs(unix: &str) -> String {
        assert!(unix.starts_with('/'), "{unix}");
        if cfg!(windows) {
            format!("C:{unix}")
        } else {
            unix.to_string()
        }
    }

    /// A uniquely named directory, removed (with its contents) on drop.
    pub(crate) struct TempDir(PathBuf);

    impl TempDir {
        pub(crate) fn new() -> Self {
            static COUNTER: AtomicUsize = AtomicUsize::new(0);
            let n = COUNTER.fetch_add(1, Ordering::Relaxed);
            let path =
                std::env::temp_dir().join(format!("scoter-config-test-{}-{n}", std::process::id()));
            let _ = fs::remove_dir_all(&path);
            fs::create_dir_all(&path).unwrap();
            TempDir(crate::config::canonical(&path).unwrap())
        }

        pub(crate) fn path(&self) -> &Path {
            &self.0
        }

        /// `name` (`/`-separated) in the directory, with this system's
        /// separators: on Windows, `dir.join("a/b")` is `C:\dir\a\b`, as
        /// the tools give it, where `Path::join` would give `C:\dir\a/b`.
        pub(crate) fn join(&self, name: &str) -> PathBuf {
            let mut path = self.0.clone();
            path.extend(name.split('/'));
            path
        }

        /// Write `text` to `name` (creating directories), returning its path.
        pub(crate) fn write(&self, name: &str, text: &str) -> PathBuf {
            let path = self.join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(&path, text).unwrap();
            path
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::testing::TempDir;
    use super::*;
    use std::collections::HashMap;

    const DEV_ENV: &str = "user: ubuntu\nmounts:\n  project-clone: /workspace\n  persistent-store: /store\n  setup: /setup\nbroker-bin: /usr/local/bin/scoter-container\nsshd-port: 22022\n";

    fn dev_container(dir: &TempDir, at: &str) {
        dir.write(&format!("{at}/Dockerfile"), "FROM scratch\n");
        dir.write(&format!("{at}/dev-env.yaml"), DEV_ENV);
    }

    /// The setup every project needs: the name of its files directory, as
    /// the distribution's setup file gives it.
    const FILES_DIR_SETUP: &str = "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n    project-file-name: project.yaml\n";

    /// The user's setup file, as `env` finds it.
    fn user_setup(dir: &TempDir) -> PathBuf {
        dir.join("home/setup.yaml")
    }

    /// The environment, with `home` in `dir` as `SURF_SCOTER_HOME`.
    fn env(dir: &TempDir) -> Env {
        testing::home_env(&dir.join("home"), Env::default())
    }

    /// Options for `project`, with the user's setup file (see `env`) naming
    /// the project files directory, then `setup`, which mustn't have a
    /// `scoter` section.
    fn options(dir: &TempDir, project: Option<&str>, setup: Option<&str>) -> LoadOptions {
        dir.write(
            "home/setup.yaml",
            &format!("{FILES_DIR_SETUP}{}", setup.unwrap_or("")),
        );
        LoadOptions {
            project_dir: project.map(|p| {
                dir.write("project/.surf-scoter.d/project.yaml", p);
                dir.join("project")
            }),
            ..LoadOptions::default()
        }
    }

    fn messages(errors: ConfigErrors) -> Vec<String> {
        errors
            .0
            .into_iter()
            .map(|e| format!("{}: {}", e.key.unwrap_or_default(), e.message))
            .collect()
    }

    #[test]
    fn load_with_dev_container_path() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        let opts = options(&dir, Some("container:\n  dev-container-path: env\n"), None);
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert_eq!(
            config.project.unwrap().path,
            dir.join("project/.surf-scoter.d/project.yaml")
        );
        let dev = config.dev_container.unwrap();
        assert_eq!(dev.dir, dir.join("project/.surf-scoter.d/env"));
        assert_eq!(dev.env.broker_bin, "/usr/local/bin/scoter-container");
        assert_eq!(config.system.files(), &[user_setup(&dir)]);
    }

    #[test]
    fn load_finds_project_with_setup() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        let project = "container:\n  dev-container-path: env\n";
        let set = |text: &str| dir.write("home/setup.yaml", text);

        // The setup must name the files directory, and the file.
        let opts = options(&dir, Some(project), None);
        for (setup, key) in [
            (
                "scoter:\n  values:\n    project-file-name: project.yaml\n",
                "project-files-dir`, the directory holding the project file",
            ),
            (
                "scoter:\n  values:\n    project-files-dir: .surf-scoter.d\n",
                "project-file-name`, the project file's name",
            ),
        ] {
            set(setup);
            let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
            assert_eq!(
                errors,
                [format!(
                    ": the system configuration sets no `scoter` `values: {key}"
                )]
            );
        }

        // Other names work.
        dev_container(&dir, "other/.scoter-files/env");
        dir.write("other/.scoter-files/main.yaml", project);
        set(
            "scoter:\n  values:\n    project-files-dir: .scoter-files\n    project-file-name: main.yaml\n",
        );
        let other = LoadOptions {
            project_dir: Some(dir.join("other")),
            ..LoadOptions::default()
        };
        let config = load_all_with_env(&other, env(&dir)).unwrap();
        assert_eq!(
            config.project.unwrap().path,
            dir.join("other/.scoter-files/main.yaml")
        );
        assert_eq!(
            config.dev_container.unwrap().dir,
            dir.join("other/.scoter-files/env")
        );

        // The project directory must hold the project file.
        set(FILES_DIR_SETUP);
        let errors = messages(load_all_with_env(&other, env(&dir)).unwrap_err());
        assert_eq!(errors.len(), 1, "{errors:?}");
        assert!(
            errors[0].starts_with(": cannot read the file: "),
            "{errors:?}"
        );

        // Each must be a single name.
        for key in ["project-files-dir", "project-file-name"] {
            for bad in ["''", "a/b", "'..'", "5"] {
                set(&FILES_DIR_SETUP.replace(
                    &format!("{key}: "),
                    &format!("{key}: {bad}\n    was-{key}: "),
                ));
                let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
                assert_eq!(errors.len(), 1, "{key} {bad}: {errors:?}");
                assert!(
                    errors[0].starts_with(&format!(
                        ": the system configuration's `scoter` `values: {key}`"
                    )),
                    "{key} {bad}: {errors:?}"
                );
            }
        }
    }

    #[test]
    fn load_with_dev_container_name() {
        let dir = TempDir::new();
        dev_container(&dir, "containers/dev-env");
        let opts = options(&dir, Some("container:\n  dev-container: dev-env\n"), None);
        dir.write(
            "home/setup.yaml",
            &format!(
                "{FILES_DIR_SETUP}  path-lists:\n    dev-containers-search:\n      - {}/missing\n      - {}/containers\n",
                dir.path().display(),
                dir.path().display()
            ),
        );
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert_eq!(
            config.dev_container.unwrap().dir,
            dir.join("containers/dev-env")
        );
        assert_eq!(config.system.files(), &[user_setup(&dir)]);
    }

    #[test]
    fn config_dir_given() {
        let dir = TempDir::new();
        // The live files say one thing, the copy another; only the copy is read.
        dev_container(&dir, "project/.surf-scoter.d/live");
        dev_container(&dir, "copy/env");
        dir.write(
            "copy/project.yaml",
            "container:\n  dev-container-path: env\n",
        );
        let mut opts = options(&dir, Some("container:\n  dev-container-path: live\n"), None);
        let location =
            |config: &FullConfig, key| config.system.get_path(system::SCOTER_SECTION, key);

        // Without it, the config directory is the project files directory.
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert_eq!(
            location(&config, system::CONFIG_DIR),
            Some(dir.join("project/.surf-scoter.d"))
        );

        opts.config_dir = Some(dir.join("copy"));
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert_eq!(
            location(&config, system::CONFIG_DIR),
            Some(dir.join("copy"))
        );
        assert_eq!(
            location(&config, system::PROJECT_CONFIG),
            Some(dir.join("copy/project.yaml"))
        );
        assert_eq!(
            location(&config, system::PROJECT_DIR),
            Some(dir.join("project"))
        );
        assert_eq!(
            config.dev_container.as_ref().unwrap().dir,
            dir.join("copy/env")
        );

        // It carries over with the project, but not to a project given again.
        let first = dir.write(
            "first.json",
            &crate::universal::to_json(
                &crate::universal::build_brokering_project(&config).unwrap(),
            ),
        );
        let again = LoadOptions {
            universal: Some(first.clone()),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let config = load_all_with_env(&again, env(&dir)).unwrap();
        assert_eq!(
            location(&config, system::CONFIG_DIR),
            Some(dir.join("copy"))
        );
        let config = load_universal_with_env(&first, env(&dir)).unwrap();
        assert_eq!(
            location(&config, system::CONFIG_DIR),
            Some(dir.join("copy"))
        );
        let other = LoadOptions {
            project_dir: Some(dir.join("project")),
            ..again
        };
        let config = load_all_with_env(&other, env(&dir)).unwrap();
        assert_eq!(
            location(&config, system::CONFIG_DIR),
            Some(dir.join("project/.surf-scoter.d"))
        );
    }

    #[test]
    fn live_files_refused_with_a_copy() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        dev_container(&dir, "copy/env");
        let project = "container:\n  dev-container-path: env\nenv:\n  set:\n    LIVE: ${scoter:project-dir}/.surf-scoter.d/secret\n    NEAR: ${scoter:project-dir}/.surf-scoter.dx\ncommands:\n  - command: x\n    args: []\n    env:\n      default:\n        DIR: ${scoter:project-dir}/.surf-scoter.d\n";
        dir.write("copy/project.yaml", project);
        let mut opts = options(&dir, Some(project), None);
        // Reading the live files, they're what the values name: nothing to refuse.
        load_all_with_env(&opts, env(&dir)).unwrap();
        opts.config_dir = Some(dir.join("copy"));
        let errors: Vec<String> = load_all_with_env(&opts, env(&dir))
            .unwrap_err()
            .0
            .iter()
            .map(|e| format!("{}: {}", e.key.clone().unwrap_or_default(), e.message))
            .collect();
        assert_eq!(errors.len(), 2, "{errors:?}");
        assert!(
            errors[0].starts_with("env.set.LIVE: names the project's live files"),
            "{errors:?}"
        );
        assert!(
            errors[1].starts_with("commands[0].env.default.DIR: names"),
            "{errors:?}"
        );
    }

    #[test]
    fn config_dir_errors() {
        let dir = TempDir::new();
        let mut opts = options(&dir, Some("container:\n  dev-container: dev-env\n"), None);
        opts.config_dir = Some(dir.join("missing"));
        let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
        assert_eq!(errors[0], ": the --config-dir directory doesn't exist");
        // The project files directory isn't read in its place.
        assert!(
            errors[1..].iter().all(|e| !e.contains(".surf-scoter.d")),
            "{errors:?}"
        );

        // It's where a project's files are read from, so it needs a project.
        dir.write("copy/project.yaml", "");
        let opts = LoadOptions {
            config_dir: Some(dir.join("copy")),
            ..options(&dir, None, None)
        };
        assert_eq!(
            messages(load_all_with_env(&opts, env(&dir)).unwrap_err()),
            [": --config-dir needs a project directory (--project-dir) to go with it"]
        );
    }

    #[test]
    fn config_dir_searched_first() {
        let dir = TempDir::new();
        // A container named in the project is found in the copy, though no
        // search directory lists it, and before the user's.
        dev_container(&dir, "copy/dev-env");
        dev_container(&dir, "containers/dev-env");
        dir.write(
            "copy/project.yaml",
            "container:\n  dev-container: dev-env\n",
        );
        let mut opts = options(
            &dir,
            Some("container:\n  dev-container: dev-env\n"),
            Some(&format!(
                "  path-lists:\n    dev-containers-search: ['{}/containers']\n",
                dir.path().display()
            )),
        );
        opts.config_dir = Some(dir.join("copy"));
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert_eq!(config.dev_container.unwrap().dir, dir.join("copy/dev-env"));
    }

    #[test]
    fn search_in_project_refused() {
        let dir = TempDir::new();
        dev_container(&dir, "repo/project/.surf-scoter.d/env");
        dir.write(
            "repo/project/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: env\n",
        );
        let setup = |entry: &str| {
            dir.write(
                "home/setup.yaml",
                &format!(
                    "{FILES_DIR_SETUP}  path-lists:\n    dev-containers-search: ['{entry}']\n"
                ),
            );
        };
        let opts = LoadOptions {
            project_dir: Some(dir.join("repo/project")),
            vcs_root: Some(dir.join("repo")),
            project_clone_dir: Some(dir.join("clone")),
            ..LoadOptions::default()
        };
        let root = dir.path().display().to_string();
        for (entry, listed, location) in [
            (
                format!("{root}/repo/project/.surf-scoter.d"),
                format!("{root}/repo/project/.surf-scoter.d"),
                "scoter:project-dir",
            ),
            (
                "./containers".to_string(),
                // Worked out from the project directory: this system's separators.
                dir.join("repo/project/containers").display().to_string(),
                "scoter:project-dir",
            ),
            (
                format!("{root}/repo/other"),
                format!("{root}/repo/other"),
                "scoter:vcs-root",
            ),
            (
                format!("{root}/clone/x"),
                format!("{root}/clone/x"),
                "scoter:project-clone-dir",
            ),
        ] {
            setup(&entry);
            assert_eq!(
                messages(load_all_with_env(&opts, env(&dir)).unwrap_err()),
                [format!(
                    ": `scoter:dev-containers-search` lists {listed}, which is in the project (`{location}`); the project's own containers are always searched first, so list only directories outside the project"
                )],
                "{entry}"
            );
        }

        // Followed through a symlink.
        #[cfg(unix)]
        {
            std::fs::create_dir_all(dir.join("elsewhere")).unwrap();
            std::os::unix::fs::symlink(
                dir.join("repo/project/.surf-scoter.d"),
                dir.join("elsewhere/link"),
            )
            .unwrap();
            setup(&format!("{root}/elsewhere/link"));
            assert_eq!(
                messages(load_all_with_env(&opts, env(&dir)).unwrap_err()).len(),
                1
            );
        }

        // Outside the project, it's fine.
        setup(&format!("{root}/containers"));
        assert!(load_all_with_env(&opts, env(&dir)).is_ok());
    }

    #[test]
    fn load_without_project() {
        let dir = TempDir::new();
        let opts = options(&dir, None, Some("ssh:\n  paths:\n    home: /h\n"));
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert!(config.project.is_none());
        assert!(config.dev_container.is_none());
        assert_eq!(config.system.get("ssh", "home").as_deref(), Some("/h"));
    }

    #[test]
    fn load_dev_container_not_found() {
        let dir = TempDir::new();
        let opts = options(&dir, Some("container:\n  dev-container: dev-env\n"), None);
        let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
        assert_eq!(errors.len(), 1, "{errors:?}");
        assert!(
            errors[0].starts_with("container.dev-container: can't find dev container 'dev-env'"),
            "{errors:?}"
        );
    }

    #[test]
    fn load_gathers_all_file_errors() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        dir.write(
            "project/.surf-scoter.d/env/dev-env.yaml",
            "user: ''\nsshd-port: 0\n",
        );
        let opts = options(
            &dir,
            Some(concat!(
                "container:\n  dev-container-path: env\n",
                "commands:\n",
                "  - {command: a/b, args: []}\n",
                "  - {command: ok, args: [5]}\n",
                "  - {command: ok, program: '', args: []}\n",
            )),
            Some("ssh:\n  paths:\n    a: ${nope}\n    b: ${ssh:missing}\n"),
        );
        let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
        // 2 references.  The project isn't read: without the system
        // configuration, where its file is in the project directory isn't known.
        assert_eq!(errors.len(), 2, "{errors:#?}");
        assert!(
            errors
                .iter()
                .any(|e| e == "ssh.paths.a: unknown reference `${ssh:nope}`"),
            "{errors:#?}"
        );
        assert!(
            errors
                .iter()
                .any(|e| e == "ssh.paths.b: unknown reference `${ssh:missing}`"),
            "{errors:#?}"
        );

        // With the system configuration whole, the dev container's errors are
        // gathered too: 3 command entries + 4 dev-env.yaml fields.
        let opts = options(
            &dir,
            Some(concat!(
                "container:\n  dev-container-path: env\n",
                "commands:\n",
                "  - {command: a/b, args: []}\n",
                "  - {command: ok, args: [5]}\n",
                "  - {command: ok, program: '', args: []}\n",
            )),
            None,
        );
        let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
        assert_eq!(errors.len(), 7, "{errors:#?}");
        for i in 0..3 {
            assert!(
                errors
                    .iter()
                    .any(|e| e.starts_with(&format!("commands[{i}]: "))),
                "{errors:#?}"
            );
        }
        assert!(
            errors.iter().any(|e| e.starts_with("sshd-port: ")),
            "{errors:#?}"
        );
    }

    #[test]
    fn project_errors_skip_container() {
        let dir = TempDir::new();
        let opts = options(
            &dir,
            Some("container: {dev-container: a, dev-container-path: b}\n"),
            None,
        );
        let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
        assert_eq!(errors.len(), 1, "{errors:?}");
    }

    #[test]
    fn load_in_two_steps() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        dir.write(
            "home/setup.yaml",
            &format!(
                "a:\n  paths:\n    local: ./here\n  values:\n    project-file: ./scoter.yaml\n{FILES_DIR_SETUP}"
            ),
        );
        let first = load_all_with_env(&LoadOptions::default(), env(&dir)).unwrap();
        assert!(first.project.is_none());
        assert_eq!(first.system.get("a", "local").as_deref(), Some("./here"));
        let universal = crate::universal::build_brokering_project(&first).unwrap();
        let first_file = dir.write("first.json", &crate::universal::to_json(&universal));

        // The second step adds the project found with the first's help.
        let project = dir.write(
            "project/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: env\n",
        );
        let second = LoadOptions {
            project_dir: Some(dir.join("project")),
            universal: Some(first_file.clone()),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let second = load_all_with_env(&second, env(&dir)).unwrap();
        assert_eq!(second.project.as_ref().unwrap().path, project);
        assert_eq!(
            second.system.get("a", "local"),
            Some(dir.join("project/here").display().to_string())
        );
        assert!(second.dev_container.is_some());

        // The project given is recorded, most recent first.
        let universal = crate::universal::build_brokering_project(&second).unwrap();
        assert_eq!(
            universal.loaded_from.project_config,
            [project.display().to_string()]
        );
        let second_file = dir.write("second.json", &crate::universal::to_json(&universal));

        // Without `--project-dir`, the most recent project is used, and the
        // record is left as it is.
        let third = LoadOptions {
            universal: Some(second_file.clone()),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let third = load_all_with_env(&third, env(&dir)).unwrap();
        assert_eq!(third.project.as_ref().unwrap().path, project);
        assert_eq!(
            third.system.loaded_from().project_config,
            [project.display().to_string()]
        );

        // Another project goes first.
        dev_container(&dir, "other/.surf-scoter.d/env");
        let other = dir.write(
            "other/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: env\n",
        );
        let fourth = LoadOptions {
            project_dir: Some(dir.join("other")),
            universal: Some(second_file),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let fourth = load_all_with_env(&fourth, env(&dir)).unwrap();
        assert_eq!(fourth.project.unwrap().path, other);
        assert_eq!(
            fourth.system.loaded_from().project_config,
            [other.display().to_string(), project.display().to_string()]
        );
    }

    #[test]
    fn in_effect_kept_without_search() {
        let dir = TempDir::new();
        let user = dir.write(
            "home/.config/surf-scoter.d/setup.yaml",
            "a:\n  values:\n    v: 1\n",
        );
        let env = Env {
            home: Some(dir.join("home")),
            ..Env::default()
        };
        let first = load_all_with_env(&LoadOptions::default(), env.clone()).unwrap();
        let universal = crate::universal::build_brokering_project(&first).unwrap();
        let first_file = dir.write("first.json", &crate::universal::to_json(&universal));

        // The user file is gone, and isn't looked for: the record stands in.
        std::fs::remove_file(&user).unwrap();
        let second = LoadOptions {
            universal: Some(first_file),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let second = load_all_with_env(&second, env).unwrap();
        assert_eq!(
            second
                .system
                .get(system::SCOTER_SECTION, system::USER_SETUP_FILE),
            Some(user.display().to_string())
        );
        assert_eq!(
            second.system.get(system::SCOTER_SECTION, system::USER_DIR),
            Some(dir.join("home/.config/surf-scoter.d").display().to_string())
        );
        assert_eq!(
            second.system.value("a", "v"),
            Some(system::ScalarValue::Int(1))
        );
    }

    #[test]
    fn vcs_root_given() {
        let dir = TempDir::new();
        dev_container(&dir, "repo/project/.surf-scoter.d/env");
        dir.write(
            "repo/project/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: env\n",
        );
        let mut opts = options(&dir, None, None);
        opts.project_dir = Some(dir.join("repo/project"));
        let vcs_root = |config: &FullConfig| {
            config
                .system
                .get_path(system::SCOTER_SECTION, system::VCS_ROOT)
        };

        // It holds the project, and is recorded; `..` is worked out.
        opts.vcs_root = Some(dir.join("repo/project/.."));
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        assert_eq!(vcs_root(&config), Some(dir.join("repo")));
        let universal = crate::universal::build_brokering_project(&config).unwrap();
        assert_eq!(
            universal.active_config_locations.vcs_root,
            Some(dir.join("repo").display().to_string())
        );
        // The project directory itself can be the root.
        opts.vcs_root = Some(dir.join("repo/project"));
        assert!(load_all_with_env(&opts, env(&dir)).is_ok());

        // It carries over with the project, but not to a project given again.
        opts.vcs_root = Some(dir.join("repo"));
        let config = load_all_with_env(&opts, env(&dir)).unwrap();
        let first = dir.write(
            "first.json",
            &crate::universal::to_json(
                &crate::universal::build_brokering_project(&config).unwrap(),
            ),
        );
        let again = LoadOptions {
            universal: Some(first.clone()),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let config = load_all_with_env(&again, env(&dir)).unwrap();
        assert_eq!(vcs_root(&config), Some(dir.join("repo")));
        let again = LoadOptions {
            project_dir: Some(dir.join("repo/project")),
            ..again
        };
        let config = load_all_with_env(&again, env(&dir)).unwrap();
        assert_eq!(vcs_root(&config), None);

        // It must hold the project directory, and exist.
        std::fs::create_dir_all(dir.join("elsewhere")).unwrap();
        for (root, message) in [
            ("elsewhere", "doesn't hold the project directory"),
            (
                "repo/project/.surf-scoter.d",
                "doesn't hold the project directory",
            ),
            ("missing", "the --vcs-root directory doesn't exist"),
        ] {
            opts.vcs_root = Some(dir.join(root));
            let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
            assert_eq!(errors.len(), 1, "{root}: {errors:?}");
            assert!(errors[0].contains(message), "{root}: {errors:?}");
        }
    }

    #[test]
    fn project_dir_given() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        let project_dir = |config: &FullConfig| {
            config
                .system
                .get_path(system::SCOTER_SECTION, system::PROJECT_DIR)
        };
        let mut opts = options(
            &dir,
            Some("container:\n  dev-container-path: env\n"),
            Some("a:\n  paths:\n    x: ./x\n"),
        );
        let ran_in = Env {
            cwd: Some(dir.join("somewhere/else")),
            ..env(&dir)
        };
        let config = load_all_with_env(&opts, ran_in.clone()).unwrap();
        // The project file is in it, and `./` paths start there.
        assert_eq!(project_dir(&config), Some(dir.join("project")));
        assert_eq!(
            config.project.as_ref().unwrap().path,
            dir.join("project/.surf-scoter.d/project.yaml")
        );
        assert_eq!(
            config.system.get_path("a", "x"),
            Some(dir.join("project/x"))
        );
        // `cwd` is still where the tool ran.
        assert_eq!(
            config.system.get_path(system::SCOTER_SECTION, system::CWD),
            Some(dir.join("somewhere/else"))
        );

        // Given with `..`, it's the directory it names.
        let roundabout = LoadOptions {
            project_dir: Some(dir.join("somewhere/../project")),
            ..opts.clone()
        };
        std::fs::create_dir_all(dir.join("somewhere")).unwrap();
        let config = load_all_with_env(&roundabout, env(&dir)).unwrap();
        assert_eq!(project_dir(&config), Some(dir.join("project")));
        assert_eq!(
            config.project.as_ref().unwrap().path,
            dir.join("project/.surf-scoter.d/project.yaml")
        );

        // It carries over, unless another project is given.
        let universal = crate::universal::build_brokering_project(&config).unwrap();
        let first = dir.write("first.json", &crate::universal::to_json(&universal));
        let again = LoadOptions {
            universal: Some(first.clone()),
            no_setup_search: true,
            ..LoadOptions::default()
        };
        let config = load_all_with_env(&again, env(&dir)).unwrap();
        assert_eq!(project_dir(&config), Some(dir.join("project")));
        dev_container(&dir, "other/.surf-scoter.d/env");
        dir.write(
            "other/.surf-scoter.d/project.yaml",
            "container:\n  dev-container-path: env\n",
        );
        let again = LoadOptions {
            project_dir: Some(dir.join("other")),
            ..again
        };
        let config = load_all_with_env(&again, env(&dir)).unwrap();
        assert_eq!(project_dir(&config), Some(dir.join("other")));

        opts.project_dir = Some(dir.join("missing"));
        let errors = load_all_with_env(&opts, env(&dir)).unwrap_err();
        assert_eq!(
            errors.to_string(),
            format!(
                "{}: the --project-dir directory doesn't exist",
                dir.join("missing").display()
            )
        );
    }

    #[test]
    fn container_mount_dirs() {
        let dir = TempDir::new();
        let get = |config: &FullConfig, key| config.system.get_path(system::SCOTER_SECTION, key);
        let first = LoadOptions {
            project_clone_dir: Some(dir.join("ws")),
            // Made absolute; it needn't exist yet.
            dev_container_settings_dir: Some(PathBuf::from("relative/settings")),
            ..LoadOptions::default()
        };
        let config = load_all_with_env(&first, env(&dir)).unwrap();
        assert_eq!(
            get(&config, system::PROJECT_CLONE_DIR),
            Some(dir.join("ws"))
        );
        let settings = absolute(Path::new("relative/settings"));
        assert_eq!(
            get(&config, system::DEV_CONTAINER_SETTINGS_DIR),
            Some(settings.clone())
        );
        let universal = crate::universal::build_brokering_project(&config).unwrap();
        assert_eq!(
            universal.active_config_locations.dev_container_settings_dir,
            Some(settings.display().to_string())
        );

        // They carry over, unless given again.
        let first_file = dir.write("first.json", &crate::universal::to_json(&universal));
        let again = LoadOptions {
            universal: Some(first_file),
            no_setup_search: true,
            project_clone_dir: Some(dir.join("other")),
            ..LoadOptions::default()
        };
        let config = load_all_with_env(&again, env(&dir)).unwrap();
        assert_eq!(
            get(&config, system::PROJECT_CLONE_DIR),
            Some(dir.join("other"))
        );
        assert_eq!(
            get(&config, system::DEV_CONTAINER_SETTINGS_DIR),
            Some(settings)
        );

        // Without them, they're not set.
        let config = load_all_with_env(&LoadOptions::default(), env(&dir)).unwrap();
        assert_eq!(get(&config, system::PROJECT_CLONE_DIR), None);
    }

    #[test]
    fn command_envs_are_worked_out() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        let opts = options(
            &dir,
            Some(concat!(
                "container:\n  dev-container-path: env\n",
                "env:\n  allow: [LANG]\n  set: {HOME: '@HOME@', TOOL: '${a:t}'}\n",
                "commands:\n",
                "  - {command: one, args: []}\n",
                "  - command: two\n    args: []\n    env:\n",
                "      allow: [TERM]\n      set: {TOOL: own, DEV: '${scoter:dev-container-path}'}\n",
            )),
            Some("a:\n  paths:\n    t: /opt/t\n"),
        );
        let env = Env {
            vars: HashMap::from([("HOME".to_string(), "/home/me".to_string())]),
            ..env(&dir)
        };
        let config = load_all_with_env(&opts, env).unwrap();
        let mut project = config.project.unwrap();
        // `@NAME@` is left for the program running the commands.
        assert_eq!(project.commands[0].env_plan.set["HOME"], "@HOME@");
        expand_host_environments(&mut project, &config.system).unwrap();
        let commands = &project.commands;
        let one = &commands[0].env_plan;
        assert_eq!(one.allow, ["LANG"]);
        assert_eq!(one.set["HOME"], "/home/me");
        assert_eq!(one.set["TOOL"], "/opt/t");
        let two = &commands[1].env_plan;
        assert_eq!(two.allow, ["LANG", "TERM"]);
        assert_eq!(two.set["HOME"], "/home/me");
        assert_eq!(two.set["TOOL"], "own");
        assert_eq!(
            two.set["DEV"],
            dir.join("project/.surf-scoter.d/env").display().to_string()
        );
    }

    #[test]
    fn command_environment_errors() {
        let dir = TempDir::new();
        dev_container(&dir, "project/.surf-scoter.d/env");
        let opts = options(
            &dir,
            Some(concat!(
                "container:\n  dev-container-path: env\n",
                "env:\n  set: {A: '${a:missing}'}\n",
                "commands:\n",
                "  - command: one\n    args: []\n    env:\n      default: {B: '${b:missing}'}\n",
                "  - {command: two, args: []}\n",
            )),
            None,
        );
        let errors = messages(load_all_with_env(&opts, env(&dir)).unwrap_err());
        // The project's block is reported once, not per command.
        assert_eq!(
            errors,
            [
                "env.set.A: unknown reference `${a:missing}`",
                "commands[0].env.default.B: unknown reference `${b:missing}`",
            ]
        );
    }

    /// A universal configuration file for a project with a dev container,
    /// made in `dir`, as `gen-scoter-uc` would; and the files it came from.
    fn universal_for(dir: &TempDir, env: Env) -> (PathBuf, Vec<PathBuf>) {
        dev_container(dir, "project/.surf-scoter.d/env");
        dir.write(
            "project/.surf-scoter.d/project.yaml",
            concat!(
                "container:\n  dev-container-path: env\n",
                "env:\n  allow: [LANG]\n  set: {LOCAL: '${a:local}', HOME: '@HOME@'}\n",
                "commands:\n  - {command: one, args: [x]}\n",
            ),
        );
        let opts = LoadOptions {
            project_dir: Some(dir.join("project")),
            ..LoadOptions::default()
        };
        dir.write(
            "home/setup.yaml",
            &format!("a:\n  paths:\n    local: ./here\n{FILES_DIR_SETUP}"),
        );
        let env = testing::home_env(&dir.join("home"), env);
        let config = load_all_with_env(&opts, env).unwrap();
        let json =
            crate::universal::to_json(&crate::universal::build_brokering_project(&config).unwrap());
        let sources = vec![
            dir.join("project/.surf-scoter.d/project.yaml"),
            dir.join("project/.surf-scoter.d/env/dev-env.yaml"),
            dir.join("home/setup.yaml"),
        ];
        (dir.write("universal.json", &json), sources)
    }

    #[test]
    fn universal_reads_no_other_file() {
        let dir = TempDir::new();
        let made_with = Env {
            vars: HashMap::from([("HOME".to_string(), "/home/me".to_string())]),
            cwd: Some(PathBuf::from("/where/it/was/made")),
            ..Env::default()
        };
        let (universal, sources) = universal_for(&dir, made_with.clone());
        let expected = load_universal_with_env(&universal, made_with.clone()).unwrap();

        // The files it came from change, or go away: nothing changes.
        for file in &sources {
            std::fs::remove_file(file).unwrap();
        }
        // Run with another environment: it's that one's `@NAME@` values.
        let now = Env {
            cwd: Some(PathBuf::from("/somewhere/else")),
            vars: HashMap::from([("HOME".to_string(), "/home/runner".to_string())]),
            ..made_with
        };
        let mut config = load_universal_with_env(&universal, now).unwrap();
        expand_host_environments(config.project.as_mut().unwrap(), &config.system).unwrap();
        let project = config.project.as_ref().unwrap();
        assert_eq!(
            project.path,
            dir.join("project/.surf-scoter.d/project.yaml")
        );
        assert_eq!(
            project.commands[0].args,
            expected.project.as_ref().unwrap().commands[0].args
        );
        let plan = &project.commands[0].env_plan;
        assert_eq!(plan.allow, ["LANG"]);
        assert_eq!(
            plan.set["LOCAL"],
            dir.join("project/here").display().to_string()
        );
        assert_eq!(plan.set["HOME"], "/home/runner");
        assert_eq!(config.dev_container, expected.dev_container);
        assert_eq!(
            config.dev_container.unwrap().env.broker_bin,
            "/usr/local/bin/scoter-container"
        );
        // The locations are as recorded, `cwd` included.
        assert_eq!(
            config.system.get_path(system::SCOTER_SECTION, system::CWD),
            Some(PathBuf::from("/where/it/was/made"))
        );
        assert_eq!(
            config
                .system
                .get_path(system::SCOTER_SECTION, system::DEV_CONTAINER_PATH),
            Some(dir.join("project/.surf-scoter.d/env"))
        );
    }

    #[test]
    fn universal_matches_locations() {
        let dir = TempDir::new();
        let (universal, _) = universal_for(&dir, Env::default());
        let edit = |change: &dyn Fn(&mut serde_json::Value)| {
            let mut json: serde_json::Value =
                serde_json::from_str(&std::fs::read_to_string(&universal).unwrap()).unwrap();
            change(&mut json);
            let file = dir.write("edited.json", &json.to_string());
            messages(load_universal_with_env(&file, Env::default()).unwrap_err())
        };
        assert_eq!(
            edit(&|j| j["current-project-setup"] = serde_json::Value::Null),
            [
                "current-project-setup: goes with `active-config-locations.project-config`, which doesn't match it"
            ]
        );
        assert_eq!(
            edit(&|j| j["active-config-locations"]["dev-container-path"] = serde_json::Value::Null),
            [
                "dev-container: goes with `active-config-locations.dev-container-path`, which doesn't match it"
            ]
        );
        // The contents are checked as the files would be.
        let errors = edit(&|j| j["dev-container"]["sshd-port"] = serde_json::json!("nope"));
        assert!(errors[0].starts_with("sshd-port: "), "{errors:?}");
        let errors = edit(&|j| j["current-project-setup"]["commands"] = serde_json::json!("nope"));
        assert_eq!(errors, ["commands: must be a list of entries"]);

        // Without a project, there's none, nor a dev container.
        let config = load_universal_with_env(
            &dir.write(
                "plain.json",
                &crate::universal::to_json(
                    &crate::universal::build_brokering_project(
                        &load_all_with_env(&LoadOptions::default(), env(&dir)).unwrap(),
                    )
                    .unwrap(),
                ),
            ),
            Env::default(),
        )
        .unwrap();
        assert!(config.project.is_none() && config.dev_container.is_none());
    }

    #[test]
    fn universal_runs_host_brokered() {
        let dir = TempDir::new();
        let (universal, _) = universal_for(&dir, Env::default());
        let load = |change: &dyn Fn(&mut serde_json::Value)| {
            let mut json: serde_json::Value =
                serde_json::from_str(&std::fs::read_to_string(&universal).unwrap()).unwrap();
            change(&mut json);
            let file = dir.write("edited.json", &json.to_string());
            load_universal_with_env(&file, Env::default())
        };

        // What's in `host-brokered` runs, not what's in `project`.
        let one = testing::abs("/usr/bin/one");
        let config = load(&|j| {
            let entry = &mut j["host-brokered"][0];
            entry["args"] = serde_json::json!(["y"]);
            entry["program"] = serde_json::json!(one);
            entry["env"]["set"]["EXTRA"] = serde_json::json!("from the list");
        })
        .unwrap();
        let project = config.project.unwrap();
        let rule = &project.commands[0];
        assert_eq!(rule.args, [project::Token::Literal("y".to_string())]);
        assert_eq!(rule.program.as_deref(), Some(one.as_str()));
        assert!(!rule.unavailable);
        assert_eq!(rule.env_plan.set["EXTRA"], "from the list");
        // Already expanded when the file was made; `@NAME@` is still to do.
        assert_eq!(rule.env_plan.set["HOME"], "@HOME@");
        assert_eq!(project.raw["commands"][0]["args"][0], "x");

        // A program that wasn't found makes the command unavailable.
        let config = load(&|j| j["host-brokered"][0]["program"] = serde_json::Value::Null).unwrap();
        assert!(config.project.unwrap().commands[0].unavailable);

        let errors = messages(
            load(&|j| {
                j["host-brokered"][0]
                    .as_object_mut()
                    .unwrap()
                    .remove("program");
            })
            .unwrap_err(),
        );
        assert_eq!(
            errors,
            ["host-brokered[0]: needs `program`: the absolute path of the program found, or null"]
        );
        // A relative program would be found wherever scoter-host runs.
        let errors = messages(
            load(&|j| j["host-brokered"][0]["program"] = serde_json::json!("bin/one")).unwrap_err(),
        );
        assert_eq!(
            errors,
            ["host-brokered[0]: needs `program`: the absolute path of the program found, or null"]
        );
        let errors = messages(
            load(&|j| j["host-brokered"][0]["shell"] = serde_json::json!(true)).unwrap_err(),
        );
        assert!(
            errors[0].starts_with("host-brokered[0]: unknown field `shell`"),
            "{errors:?}"
        );
    }

    #[test]
    fn load_from_bad_universal_file() {
        let dir = TempDir::new();
        let bad = dir.write("bad.json", "{\"resolved\": {}}");
        let options = LoadOptions {
            universal: Some(bad.clone()),
            ..LoadOptions::default()
        };
        let errors = load_all_with_env(&options, env(&dir)).unwrap_err();
        assert_eq!(errors.0.len(), 1, "{errors}");
        assert_eq!(errors.0[0].file.as_deref(), Some(bad.as_path()));
        assert!(
            errors.0[0]
                .message
                .starts_with("not a universal configuration file: missing field `setup`"),
            "{errors}"
        );
        let options = LoadOptions {
            universal: Some(dir.join("missing.json")),
            ..LoadOptions::default()
        };
        assert!(load_all_with_env(&options, env(&dir)).is_err());
    }

    #[test]
    fn error_display() {
        let error = ConfigError::new(Some(Path::new("/a/b.yaml")), "commands[0]", "bad");
        assert_eq!(error.to_string(), "/a/b.yaml: commands[0]: bad");
        assert_eq!(ConfigError::new(None, "", "bad").to_string(), "bad");
        let errors = ConfigErrors(vec![error, ConfigError::new(None, "k", "worse")]);
        assert_eq!(errors.to_string(), "/a/b.yaml: commands[0]: bad\nk: worse");
    }

    #[test]
    fn plain_windows_paths() {
        let plain = |p: &str| plain_windows_path(PathBuf::from(p));
        // A drive path that reads the same without the prefix loses it.
        for (verbatim, expected) in [
            (r"\\?\C:\Users\me\proj", r"C:\Users\me\proj"),
            (r"\\?\d:\a b\c.d", r"d:\a b\c.d"),
            (r"\\?\C:\", r"C:\"),
            (
                r"\\?\C:\cons.d\COM10\nuls\x.con",
                r"C:\cons.d\COM10\nuls\x.con",
            ),
        ] {
            assert_eq!(plain(verbatim), PathBuf::from(expected), "{verbatim}");
        }
        // Anything else stays as it is.
        let long = format!(r"\\?\C:\{}", "a".repeat(257));
        for kept in [
            r"C:\already\plain",
            "/unix/path",
            r"\\?\UNC\server\share\dir",
            r"\\?\Volume{0}\dir",
            r"\\?\C:\dir\NUL",
            r"\\?\C:\dir\nul.txt",
            r"\\?\C:\con.d\x",
            r"\\?\C:\dir\Com1",
            r"\\?\C:\dir\LPT³.log",
            r"\\?\C:\dir\aux \x",
            r"\\?\C:\dir\ends.",
            r"\\?\C:\dir\ends ",
            r"\\?\C:\dir\..\x",
            r"\\?\C:\dir\.\x",
            r"\\?\C:\a/b",
            r"\\?\C:\a\\b",
            r"\\?\C:\a\b\",
            r"\\?\C:\a\b:stream",
            r"\\?\C:dir",
            long.as_str(),
        ] {
            assert_eq!(plain(kept), PathBuf::from(kept), "{kept}");
        }
        assert_eq!(long.len() - 4, 260);
    }
}
