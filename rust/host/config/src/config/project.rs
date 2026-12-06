//! The project configuration file, shared by everyone working on the project.
//!
//! It lives in the project's files directory (the system configuration's
//! `scoter` `values: project-files-dir`, normally `.surf-scoter.d`), as
//! `values: project-file-name` (normally `project.yaml`), with the project's
//! dev containers.  The project directory is the one holding that directory;
//! the tools are given the project directory, and the system configuration
//! says where the file is in it.
//!
//! The host bypass exists so the container can perform an action that needs
//! privileges the container doesn't have (credentials, the Docker daemon, and
//! so on).  Because those actions run on the host, everything they touch on
//! the file system is restricted to the project clone (or a throwaway temporary
//! directory).  Only allow commands that truly need the host's privileges: a
//! command that works inside the container, or that the user can run on the
//! host themselves, doesn't belong here.
//!
//! ```yaml
//! # optional; how the project's files are kept, for the `scoter` script.
//! # The host tools don't use it.
//! vcs: git
//!
//! container:
//!   # The dev container: a directory with a Dockerfile and dev-env.yaml,
//!   # relative to this file, inside the project's files directory...
//!   dev-container-path: ./dev-env
//!   # ...or the name of one found in the system's `scoter` `path-lists: dev-containers-search`.
//!   # dev-container: dev-env
//!   # optional; where the project's clone is mounted in the container,
//!   # in place of the dev container's `mounts: project-clone`
//!   mounts:
//!     project-clone: /src/my-project
//!   # optional; suggestions for the dev container's service, which each
//!   # developer reviews into their own settings file (`settings_file`)
//!   runtime:
//!     cpus: 8
//!     mem-limit: 16g
//!     environment: {JAVA_TOOL_OPTIONS: "-Xmx12g"}
//!     features: [gpu]     # names features provide (`provides`)
//!
//! # The environment of the host processes, for every command (optional).
//! env:
//!   set:
//!     HOME: '@HOME@'
//!
//! # What clients may run: one entry per allowed form of a command.
//! commands:
//!   - command: aws
//!     args: [s3, cp, {any: {prefix: "s3://some-name/"}}, {path: {within: cwd, access: read}}]
//!   - command: aws
//!     # optional; the executable to run on the host (default: `command`, found on the PATH)
//!     program: aws
//!     args: [codebuild, start-build, --project-name, {any: {}}]
//!     # optional; added to the project's `env`
//!     env:
//!       allow: ['AWS_*']
//!       drop: [AWS_SESSION_TOKEN]
//!       default: {AWS_REGION: us-east-1}
//!   - command: docker
//!     args: [compose, up]
//!     # optional; run in the client's directory, when it matches one of these
//!     cwd:
//!       allowed-project-clone-dirs:
//!         - services/*
//!         - infra/**
//! ```
//!
//! The host process starts from an empty environment, built by the `env`
//! blocks (see `environment`).  A command's `env` adds its patterns to the
//! project's, and its `set` and `default` values win over the project's.
//!
//! `command` is the name the client was run as in the container.  A request is
//! allowed by the first entry with that command whose `args` match (and whose
//! `cwd` allows the client's directory, when the entry has one).
//!
//! Without `cwd`, the process runs in a new temporary directory.  With `cwd`,
//! it runs in the host directory matching the client's working directory.  That
//! directory must be inside the project clone once symlinks are resolved, and its
//! resolved path must match one of the `allowed-project-clone-dirs` patterns:
//!   * Patterns are relative to the project clone directory; `.` is the project clone
//!     itself, and a leading `./` is allowed.
//!   * `*` matches any characters within one directory name, and `?` matches
//!     one character.
//!   * `**`, as a whole directory name, matches any number of directories,
//!     including none: `infra/**` allows `infra` too, and `**` allows the
//!     whole project clone.
//!   * Quote patterns that start with `*`; YAML reads a bare `*...` as an alias.
//!
//! `args` is a list of tokens, matched one-to-one against the client's
//! arguments.  A string token must match exactly.  A map token is a
//! placeholder, `any` or `path`.
//!
//! `any` matches a value, with these options:
//!   * `prefix`: the value must start with this text.
//!   * `allow-leading-dash`: allow values starting with '-' (normally refused,
//!     so a placeholder can't be used to slip in an option).  Text given in
//!     `prefix` doesn't count; only the part the client chose is checked.
//!   * `allow-empty`: allow an empty value (or nothing after the prefix).
//!
//! `path` matches a file path.  `within` says where it may be:
//!   * `{path: {within: cwd, access: read}}`: at or below the client's
//!     working directory.
//!   * `{path: {within: project-clone, access: write, allowed: [build/**, '*.txt']}}`:
//!     in the project clone, matching one of `allowed` (patterns like
//!     `allowed-project-clone-dirs`, but they may name files too).
//!   * `{path: {within: temp}}`: a throwaway file in a temporary directory,
//!     deleted when the process exits.  The client's value only picks the
//!     file name, and only with `keep-name: true`; otherwise the name is
//!     generated.  Kept names may not contain separators or characters
//!     Windows refuses, nor be `.`, `..` or a Windows device name like `NUL`.
//!
//! A path in the project clone is never given to the host process: the
//! container could redirect it while the process runs (BRIDGE-3).  `access`
//! (required for `cwd` and `project-clone`) says what the process does with
//! the file, which goes through a private temporary directory, under its
//! own name:
//!   * `read`: the file is copied there first; it must exist.
//!   * `write`: the process writes it there, and it's put back afterwards;
//!     it may not exist yet, as long as its directory does.
//!   * `read-write`: both; it must exist.
//!
//! Only regular files: a directory argument is refused.  Client paths are
//! relative to the client's working directory, or absolute container paths;
//! either way they must be inside the project clone mount.  They're taken as
//! written (`.` and `..` worked out), and no name on the way may be a
//! symlink.  `allow-leading-dash` is also a `path` option.
//!
//! Keys are kebab-case.  Unknown keys are rejected, so typos don't silently
//! fall back to defaults.

use std::fmt;
use std::path::{Path, PathBuf};

use serde::de::{self, MapAccess, Visitor};
use serde::{Deserialize, Deserializer};
use yaml_serde::Value;

use super::dev_env::container_path_problem;
use super::egress::{self, EgressRule};
use super::environment::{EnvPlan, EnvRules};
use super::host_commands::command_name_problem;
use super::pattern::ClonePattern;
use super::read::{parse_yaml, read_regular_file, tag_errors};
use super::{ConfigError, child_key, index_key};

/// The project configuration file.
#[derive(Debug, PartialEq, Eq)]
pub struct ProjectConfig {
    /// The file, as an absolute path.
    pub path: PathBuf,
    pub container: ContainerRef,
    /// `container: mounts: project-clone`: where the project's clone is
    /// mounted in the container, in place of the dev container's own.  A
    /// container path, checked by `dev_env::container_path_problem`.
    pub project_clone_mount: Option<String>,
    /// How the project's files are kept, for the `scoter` script: any
    /// non-empty text.
    pub vcs: Option<String>,
    /// The network destinations the dev container needs.
    pub egress: Vec<EgressRule>,
    /// The environment rules for every command.
    pub env: EnvRules,
    /// `env` worked out against the system configuration (`${section:key}`
    /// expanded, `@NAME@` left), by `config::load_all`; empty until then.
    pub env_resolved: EnvPlan,
    /// The allowed forms of commands, in match order.  Anything not listed is refused.
    pub commands: Commands,
    /// Each of `commands` as written in the file.
    pub raw_commands: Vec<Value>,
    /// The whole file, as written.
    pub raw: Value,
}

impl ProjectConfig {
    /// The directory holding the file (the project files directory); relative
    /// paths start here.
    pub fn dir(&self) -> &Path {
        self.path.parent().unwrap_or(Path::new(""))
    }
}

/// Which dev container the project uses.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ContainerRef {
    /// `dev-container-path`: its directory, relative to the project file.
    Path(String),
    /// `dev-container`: a directory name, found in the `scoter` `path-lists: dev-containers-search`.
    Name(String),
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
struct ContainerSection {
    #[serde(default)]
    dev_container_path: Option<String>,
    #[serde(default)]
    dev_container: Option<String>,
    #[serde(default)]
    mounts: Option<ContainerMounts>,
    /// The project's suggestions for the dev service; checked as
    /// `settings_file::check_runtime` does, and only ever merged into a
    /// developer's settings file through the review.
    #[serde(default)]
    runtime: Option<Value>,
}

/// `container: mounts`: the dev container's mounts the project may change.
#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
struct ContainerMounts {
    #[serde(default)]
    project_clone: Option<String>,
}

pub type Commands = Vec<CommandRule>;

/// Commands, and each one as written.
pub(crate) type ParsedCommands = (Commands, Vec<Value>);

/// One allowed form of a command.
#[derive(Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
pub struct CommandRule {
    /// The name the client was run as.
    pub command: String,
    /// The host program's name; defaults to `command`.  In the project file
    /// it's a name the host looks up; in the universal configuration file's
    /// `host-brokered`, the executable found.
    #[serde(default)]
    pub program: Option<String>,
    /// One token per argument.
    pub args: Vec<Token>,
    /// Where the process may run; without it, a temporary directory.
    #[serde(default)]
    pub cwd: Option<CwdRule>,
    /// Environment rules added to the project's.
    #[serde(default)]
    pub env: EnvRules,
    /// The project's and this command's `env` worked out against the system
    /// configuration, by `config::load_all` (or `load_universal`), with
    /// `@NAME@` references left for the program running the command to
    /// expand (`config::expand_host_environments`).  Until then, it's empty:
    /// nothing comes through.
    #[serde(skip)]
    pub env_plan: EnvPlan,
    /// This command's own `env`, worked out as the project's `env_resolved`
    /// is, before it's merged into `env_plan`.
    #[serde(skip)]
    pub env_resolved: EnvPlan,
    /// The program wasn't found when the universal configuration file was
    /// made (its `host-brokered` `program` is `null`): requests for it are
    /// refused.
    #[serde(skip)]
    pub unavailable: bool,
}

#[derive(Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
pub struct CwdRule {
    /// The client's directory must match one of these.
    pub allowed_project_clone_dirs: Vec<ClonePattern>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Token {
    /// The argument must be exactly this.
    Literal(String),
    /// Any argument accepted by the options.
    Any(MatchOptions),
    /// A file path, mapped to the host.
    Path(PathOptions),
}

#[derive(Debug, Default, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
pub struct MatchOptions {
    #[serde(default)]
    pub prefix: String,
    #[serde(default)]
    pub allow_leading_dash: bool,
    #[serde(default)]
    pub allow_empty: bool,
}

#[derive(Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
pub struct PathOptions {
    pub within: Within,
    /// For `within: cwd` and `project-clone`: what the process does with the file.
    #[serde(default)]
    pub access: Option<Access>,
    /// For `within: project-clone`: the path must match one of these.
    #[serde(default)]
    pub allowed: Vec<ClonePattern>,
    /// For `within: temp`: use the client's file name instead of a generated one.
    #[serde(default)]
    pub keep_name: bool,
    #[serde(default)]
    pub allow_leading_dash: bool,
}

/// What the host process does with a `path` argument in the project clone.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Access {
    /// Copied in before the process starts.
    Read,
    /// Put back after the process exits.
    Write,
    /// Both.
    ReadWrite,
}

impl Access {
    pub fn reads(self) -> bool {
        matches!(self, Access::Read | Access::ReadWrite)
    }

    pub fn writes(self) -> bool {
        matches!(self, Access::Write | Access::ReadWrite)
    }
}

/// Where a `path` argument may point.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Within {
    /// At or below the client's working directory.
    Cwd,
    /// In the project clone, matching `allowed`.
    ProjectClone,
    /// A throwaway temporary file.
    Temp,
}

/// The map form of a token: `{any: {...}}` or `{path: {...}}`.
#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
enum Placeholder {
    Any(MatchOptions),
    Path(PathOptions),
}

impl<'de> Deserialize<'de> for Token {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct TokenVisitor;

        impl<'de> Visitor<'de> for TokenVisitor {
            type Value = Token;

            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("a string (quote numbers and booleans), or a placeholder such as {any: {}} or {path: {within: cwd, access: read}}")
            }

            fn visit_str<E: de::Error>(self, v: &str) -> Result<Token, E> {
                Ok(Token::Literal(v.to_string()))
            }

            fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<Token, A::Error> {
                Ok(
                    match Placeholder::deserialize(de::value::MapAccessDeserializer::new(map))? {
                        Placeholder::Any(options) => Token::Any(options),
                        Placeholder::Path(options) => Token::Path(options),
                    },
                )
            }
        }

        deserializer.deserialize_any(TokenVisitor)
    }
}

/// Read and check the project file at `path` (made absolute).
pub fn load(path: &Path) -> Result<ProjectConfig, Vec<ConfigError>> {
    load_checked(path).0
}

/// `load`, also giving the `container` setting when it's valid, even if
/// something else in the file isn't; problems with the dev container can then
/// be reported too.
pub(crate) fn load_checked(
    path: &Path,
) -> (
    Result<ProjectConfig, Vec<ConfigError>>,
    Option<ContainerRef>,
) {
    let path = super::absolute(path);
    if let Err(m) = check_location(&path) {
        return (Err(vec![ConfigError::new(Some(&path), "", m)]), None);
    }
    match read_regular_file(&path) {
        Ok(text) => parse_checked(&text, &path),
        Err(m) => (Err(vec![ConfigError::new(Some(&path), "", m)]), None),
    }
}

/// The directory holding the project file must not be a symlink: everything
/// the tools read from the project, and the build context of its dev
/// containers, stays in there.  (Its name is checked by `config::load_all`.)
fn check_location(path: &Path) -> Result<(), String> {
    let Some(files_dir) = path.parent() else {
        return Ok(());
    };
    match files_dir.symlink_metadata() {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err("the project file's directory is a symlink; it must be a directory".to_string())
        }
        // A missing directory is reported when the file is read.
        _ => Ok(()),
    }
}

/// Parse and check project file text; `path` is where it came from.
/// Every problem found is reported, not just the first.
pub fn parse(text: &str, path: &Path) -> Result<ProjectConfig, Vec<ConfigError>> {
    parse_checked(text, path).0
}

fn parse_checked(
    text: &str,
    path: &Path,
) -> (
    Result<ProjectConfig, Vec<ConfigError>>,
    Option<ContainerRef>,
) {
    let error = |key: &str, message: String| ConfigError::new(Some(path), key, message);
    let value = match parse_yaml(text) {
        Ok(value) => value,
        Err(m) => return (Err(vec![error("", m)]), None),
    };
    let tags = tag_errors(&value);
    if !tags.is_empty() {
        return (
            Err(tags
                .into_iter()
                .map(|(key, message)| error(&key, message))
                .collect()),
            None,
        );
    }
    let mut problems: Vec<(String, String)> = Vec::new();
    text_problems(&value, "", &mut problems);
    let raw = value.clone();
    let map = match value {
        Value::Mapping(map) => map,
        Value::Null => {
            return (
                Err(vec![error(
                    "",
                    "the file is empty; it needs a `container` section".to_string(),
                )]),
                None,
            );
        }
        _ => {
            return (
                Err(vec![error(
                    "",
                    "must be a mapping with `container` and `commands`".to_string(),
                )]),
                None,
            );
        }
    };

    let mut container = None;
    let mut project_clone_mount = None;
    let mut commands = Commands::new();
    let mut raw_commands = Vec::new();
    let mut env = EnvRules::default();
    let mut egress_rules = Vec::new();
    let mut vcs = None;
    let mut has_container = false;
    for (key, value) in map {
        match key.as_str() {
            Some("container") => {
                has_container = true;
                (container, project_clone_mount) = parse_container(value, &mut problems);
            }
            Some("commands") => {
                (commands, raw_commands) = parse_commands(value, "commands", &mut problems);
                check_names(&commands, &mut problems);
            }
            Some("egress") => egress_rules = egress::parse(value, &mut problems),
            Some("env") => env = parse_env(value, &mut problems),
            Some("vcs") => match value {
                Value::String(text) if !text.is_empty() => vcs = Some(text),
                Value::String(_) => {
                    problems.push(("vcs".to_string(), "must not be empty".to_string()))
                }
                _ => problems.push(("vcs".to_string(), "must be text".to_string())),
            },
            Some(other) => problems.push((other.to_string(), "unknown key".to_string())),
            None => problems.push((String::new(), format!("key {key:?} must be a string"))),
        }
    }
    if !has_container {
        problems.push(("container".to_string(), "is required".to_string()));
    }
    let result = match &container {
        Some(container) if problems.is_empty() => Ok(ProjectConfig {
            path: path.to_path_buf(),
            container: container.clone(),
            project_clone_mount,
            vcs,
            egress: egress_rules,
            env,
            env_resolved: EnvPlan::default(),
            commands,
            raw_commands,
            raw,
        }),
        _ => Err(problems
            .into_iter()
            .map(|(key, message)| error(&key, message))
            .collect()),
    };
    (result, container)
}

/// Every string and key in the file without control characters (none of
/// the fields needs one, and a newline in a value could look like more
/// lines on the review), and no `<<` keys: YAML merge keys, which the tools
/// don't apply, so they'd only mislead.
pub(crate) fn text_problems(value: &Value, key: &str, problems: &mut Vec<(String, String)>) {
    let control = |text: &str| text.chars().any(char::is_control);
    match value {
        Value::String(text) if control(text) => problems.push((
            key.to_string(),
            "has a control character, such as a newline; none of the fields needs one".to_string(),
        )),
        Value::Sequence(items) => {
            for (i, item) in items.iter().enumerate() {
                text_problems(item, &index_key(key, i), problems);
            }
        }
        Value::Mapping(map) => {
            for (name, item) in map {
                let shown = name
                    .as_str()
                    .map_or_else(|| format!("{name:?}"), str::to_string);
                let at = child_key(key, &shown);
                match name.as_str() {
                    Some("<<") => problems.push((
                        at,
                        "is a YAML merge key, which isn't supported; write the values out"
                            .to_string(),
                    )),
                    Some(name) if control(name) => problems.push((
                        at,
                        "the key has a control character, such as a newline".to_string(),
                    )),
                    _ => text_problems(item, &at, problems),
                }
            }
        }
        _ => {}
    }
}

/// Each command's `command` and `program` are names, never paths.
fn check_names(commands: &Commands, problems: &mut Vec<(String, String)>) {
    for (i, rule) in commands.iter().enumerate() {
        let key = index_key("commands", i);
        if let Some(problem) = command_name_problem(&rule.command) {
            problems.push((child_key(&key, "command"), problem));
        }
        if let Some(problem) = rule.program.as_deref().and_then(command_name_problem) {
            problems.push((child_key(&key, "program"), problem));
        }
    }
}

impl ProjectConfig {
    /// The `egress` rules whose wildcard is on one of `refused` (the setup's
    /// `scoter: value-lists: egress-refused-wildcards`: public suffixes and
    /// shared hosting, where `*.` would allow names anyone can register).
    /// The egress wildcards on a domain `refused` gives a reason for (see
    /// `config::RefusedWildcards`).
    pub fn wildcard_problems(&self, refused: &dyn Fn(&str) -> Option<String>) -> Vec<ConfigError> {
        wildcard_errors(
            &self.path,
            self.egress.iter().map(|rule| rule.host.as_str()),
            refused,
        )
    }
}

impl ProjectConfig {
    /// The `egress` rules with `secrets` on a port that isn't one of
    /// `tls_ports` (the setup's `dev-env: value-lists:
    /// network-gateway-tls-ports`): the gateway may only read, and put
    /// secrets into, TLS on those.
    pub fn secret_port_problems(&self, tls_ports: &[u16]) -> Vec<ConfigError> {
        let allowed = if tls_ports.is_empty() {
            "none".to_string()
        } else {
            tls_ports
                .iter()
                .map(u16::to_string)
                .collect::<Vec<_>>()
                .join(", ")
        };
        self.egress
            .iter()
            .enumerate()
            .filter(|(_, rule)| !rule.secrets.is_empty() && !tls_ports.contains(&rule.port))
            .map(|(i, rule)| {
                ConfigError::new(
                    Some(&self.path),
                    &format!("{}.port", index_key("egress", i)),
                    format!(
                        "a rule with `secrets` must be on a port in your setup's `{}: value-lists: {}` ({allowed}), not {}",
                        egress::GATEWAY_SECTION,
                        egress::GATEWAY_TLS_PORTS,
                        rule.port
                    ),
                )
            })
            .collect()
    }
}

/// The errors for egress hosts (`egress[i].host` in `file`) that are a
/// wildcard on a domain `refused` gives a reason for.
pub fn wildcard_errors<'a>(
    file: &Path,
    hosts: impl Iterator<Item = &'a str>,
    refused: &dyn Fn(&str) -> Option<String>,
) -> Vec<ConfigError> {
    hosts
        .enumerate()
        .filter_map(|(i, host)| {
            let domain = host.strip_prefix("*.")?;
            let why = refused(domain)?;
            Some(ConfigError::new(
                Some(file),
                &format!("{}.host", index_key("egress", i)),
                format!("'{host}' would allow every name under `{domain}`, where anyone can have one ({why})"),
            ))
        })
        .collect()
}

/// The dev container, and the `mounts: project-clone`; each `None` when it
/// has a problem (or, for the mount, isn't given).
fn parse_container(
    value: Value,
    problems: &mut Vec<(String, String)>,
) -> (Option<ContainerRef>, Option<String>) {
    let mut problem =
        |key: &str, message: String| problems.push((child_key("container", key), message));
    if value.is_null() {
        problem(
            "",
            "needs `dev-container-path` or `dev-container`".to_string(),
        );
        return (None, None);
    }
    let section: ContainerSection = match yaml_serde::from_value(value) {
        Ok(section) => section,
        Err(e) => {
            problem("", e.to_string());
            return (None, None);
        }
    };
    if let Some(runtime) = &section.runtime {
        match serde_json::to_value(runtime) {
            Ok(json) => {
                for (key, message) in super::settings_file::check_runtime(&json, "runtime") {
                    problem(&key, message);
                }
            }
            Err(e) => problem("runtime", e.to_string()),
        }
    }
    let project_clone_mount = match section.mounts.and_then(|mounts| mounts.project_clone) {
        Some(path) => match container_path_problem(&path) {
            Some(message) => {
                problem("mounts.project-clone", message);
                None
            }
            None => Some(path),
        },
        None => None,
    };
    let container = match (section.dev_container_path, section.dev_container) {
        (Some(path), None) if path.is_empty() => {
            problem("dev-container-path", "must not be empty".to_string());
            None
        }
        (Some(path), None) => Some(ContainerRef::Path(path)),
        (None, Some(name)) if !valid_name(&name) => {
            problem(
                "dev-container",
                format!("'{name}' must be a directory name, without '/' or '\\'"),
            );
            None
        }
        (None, Some(name)) => Some(ContainerRef::Name(name)),
        (Some(_), Some(_)) => {
            problem(
                "",
                "set only one of `dev-container-path` and `dev-container`".to_string(),
            );
            None
        }
        (None, None) => {
            problem(
                "",
                "needs `dev-container-path` or `dev-container`".to_string(),
            );
            None
        }
    };
    (container, project_clone_mount)
}

pub(crate) fn parse_env(value: Value, problems: &mut Vec<(String, String)>) -> EnvRules {
    if value.is_null() {
        return EnvRules::default();
    }
    match yaml_serde::from_value::<EnvRules>(value) {
        Ok(rules) => {
            rules.validate("env", problems);
            rules
        }
        Err(e) => {
            problems.push(("env".to_string(), e.to_string()));
            EnvRules::default()
        }
    }
}

pub(crate) fn valid_name(name: &str) -> bool {
    !name.is_empty() && name != "." && name != ".." && !name.contains(['/', '\\'])
}

/// A list of command entries, such as `commands`, checked as `commands` is;
/// problems are (key, message), with keys under `key`.
pub(crate) fn parse_command_list(
    value: Value,
    key: &str,
) -> Result<ParsedCommands, Vec<(String, String)>> {
    let mut problems = Vec::new();
    let parsed = parse_commands(value, key, &mut problems);
    if problems.is_empty() {
        Ok(parsed)
    } else {
        Err(problems)
    }
}

/// The valid entries, both checked and as written.
fn parse_commands(
    value: Value,
    list_key: &str,
    problems: &mut Vec<(String, String)>,
) -> (Commands, Vec<Value>) {
    let entries = match value {
        Value::Null => return (Commands::new(), Vec::new()),
        Value::Sequence(entries) => entries,
        _ => {
            problems.push((
                list_key.to_string(),
                "must be a list of entries".to_string(),
            ));
            return (Commands::new(), Vec::new());
        }
    };
    let mut commands = Commands::new();
    let mut raw = Vec::new();
    for (i, entry) in entries.into_iter().enumerate() {
        let key = index_key(list_key, i);
        match yaml_serde::from_value::<CommandRule>(entry.clone()) {
            Ok(rule) => {
                let before = problems.len();
                rule.validate(&key, problems);
                if problems.len() == before {
                    commands.push(rule);
                    raw.push(entry);
                }
            }
            Err(e) => problems.push((key, e.to_string())),
        }
    }
    (commands, raw)
}

impl CommandRule {
    /// The program as the project file names it: `program`, or else `command`.
    pub fn program_name(&self) -> &str {
        self.program.as_deref().unwrap_or(&self.command)
    }

    fn validate(&self, key: &str, problems: &mut Vec<(String, String)>) {
        // Clients are matched by the file name they were invoked as.
        let name = &self.command;
        if name.is_empty() || name.contains('/') || name == "." || name == ".." {
            problems.push((
                key.to_string(),
                format!("'{name}' is not a valid command name"),
            ));
        }
        if self.program.as_ref().is_some_and(|p| p.is_empty()) {
            problems.push((key.to_string(), "program must not be empty".to_string()));
        }
        if self
            .cwd
            .as_ref()
            .is_some_and(|cwd| cwd.allowed_project_clone_dirs.is_empty())
        {
            problems.push((
                key.to_string(),
                "cwd.allowed-project-clone-dirs must not be empty".to_string(),
            ));
        }
        self.env.validate(&child_key(key, "env"), problems);
        for (j, token) in self.args.iter().enumerate() {
            if let Token::Path(options) = token
                && let Err(message) = options.validate()
            {
                problems.push((child_key(key, &index_key("args", j)), message));
            }
        }
    }
}

impl PathOptions {
    fn validate(&self) -> Result<(), String> {
        match self.within {
            Within::ProjectClone if self.allowed.is_empty() => {
                return Err("a path within the project clone needs `allowed` patterns".to_string());
            }
            Within::Cwd | Within::Temp if !self.allowed.is_empty() => {
                return Err("`allowed` only applies to paths within the project clone".to_string());
            }
            _ => {}
        }
        if self.keep_name && self.within != Within::Temp {
            return Err("`keep-name` only applies to paths within temp".to_string());
        }
        match (self.within, self.access) {
            (Within::Temp, Some(_)) => {
                Err("`access` doesn't apply to paths within temp".to_string())
            }
            (Within::Cwd | Within::ProjectClone, None) => Err(
                "a path in the project clone needs `access`: read, write or read-write".to_string(),
            ),
            _ => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::testing::TempDir;
    #[cfg(unix)]
    use std::fs;

    const PROJECT: &str = "/proj/scoter.yaml";
    const CONTAINER: &str = "container:\n  dev-container: dev-env\n";

    fn parse_text(text: &str) -> Result<ProjectConfig, Vec<String>> {
        parse(text, Path::new(PROJECT)).map_err(|errors| {
            errors
                .into_iter()
                .map(|e| format!("{}: {}", e.key.unwrap_or_default(), e.message))
                .collect()
        })
    }

    /// The only error for `text`, as "key: message".
    fn error(text: &str) -> String {
        let errors = parse_text(text).unwrap_err();
        assert_eq!(errors.len(), 1, "{errors:?}");
        errors.into_iter().next().unwrap()
    }

    /// Parse a single entry's `args` (flow style).
    fn args(yaml_args: &str) -> Vec<Token> {
        let mut config = parse_text(&format!(
            "{CONTAINER}commands:\n  - command: cmd\n    args: {yaml_args}\n"
        ))
        .unwrap();
        assert_eq!(config.commands.len(), 1);
        config.commands.remove(0).args
    }

    fn args_error(yaml_args: &str) -> String {
        error(&format!(
            "{CONTAINER}commands:\n  - command: cmd\n    args: {yaml_args}\n"
        ))
    }

    fn lit(s: &str) -> Token {
        Token::Literal(s.to_string())
    }

    fn opts(prefix: &str, allow_leading_dash: bool, allow_empty: bool) -> MatchOptions {
        MatchOptions {
            prefix: prefix.to_string(),
            allow_leading_dash,
            allow_empty,
        }
    }

    fn path_opts(within: Within) -> PathOptions {
        PathOptions {
            within,
            access: (within != Within::Temp).then_some(Access::Read),
            allowed: vec![],
            keep_name: false,
            allow_leading_dash: false,
        }
    }

    fn pattern(text: &str) -> ClonePattern {
        ClonePattern::parse(text).unwrap()
    }

    // ---- container ----

    #[test]
    fn parse_minimal() {
        assert_eq!(
            parse_text(CONTAINER).unwrap(),
            ProjectConfig {
                path: PathBuf::from(PROJECT),
                container: ContainerRef::Name("dev-env".to_string()),
                project_clone_mount: None,
                vcs: None,
                egress: Vec::new(),
                env: EnvRules::default(),
                env_resolved: EnvPlan::default(),
                commands: Commands::new(),
                raw_commands: Vec::new(),
                raw: parse_yaml(CONTAINER).unwrap(),
            }
        );
        let config =
            parse_text("container:\n  dev-container-path: ./.scoter/env\ncommands:\n").unwrap();
        assert_eq!(
            config.container,
            ContainerRef::Path("./.scoter/env".to_string())
        );
        assert_eq!(config.dir(), Path::new("/proj"));
    }

    #[test]
    fn container_errors() {
        assert_eq!(
            error(""),
            ": the file is empty; it needs a `container` section"
        );
        assert_eq!(error("commands: []\n"), "container: is required");
        assert_eq!(
            error("container:\n"),
            "container: needs `dev-container-path` or `dev-container`"
        );
        assert_eq!(
            error("container: {}\n"),
            "container: needs `dev-container-path` or `dev-container`"
        );
        assert_eq!(
            error("container: {dev-container: a, dev-container-path: b}\n"),
            "container: set only one of `dev-container-path` and `dev-container`",
        );
        assert_eq!(
            error("container: {dev-container-path: ''}\n"),
            "container.dev-container-path: must not be empty"
        );
        for name in ["''", "a/b", "'..'", "'.'", "'a\\b'"] {
            assert!(
                error(&format!("container: {{dev-container: {name}}}\n"))
                    .starts_with("container.dev-container: "),
                "{name}"
            );
        }
        // The old form, and unknown keys.
        assert!(error("container:\n  command: [docker]\n").contains("command"));
        assert!(error("container: [a]\n").starts_with("container: "));
    }

    #[test]
    fn parse_project_clone_mount() {
        let with = |path: &str| {
            format!("container:\n  dev-container: dev-env\n  mounts:\n    project-clone: {path}\n")
        };
        for path in ["/my-project", "/src/my-project", "/a.b/c_d"] {
            let config = parse_text(&with(path)).unwrap();
            assert_eq!(config.project_clone_mount.as_deref(), Some(path));
            // Kept as written, for the universal configuration file.
            assert_eq!(config.raw["container"]["mounts"]["project-clone"], path);
        }
        for (path, problem) in [
            ("''", "must be an absolute path"),
            ("rel", "must be an absolute path"),
            ("/", "can't be `/`"),
            ("/a/../b", "can't have a `..` part"),
            ("/a//b", "has an empty part"),
            ("/a/", "must not end with `/`"),
            ("'/a b'", "may only have ASCII letters"),
            ("'/a:b'", "may only have ASCII letters"),
        ] {
            let message = error(&with(path));
            assert!(
                message.starts_with("container.mounts.project-clone: ")
                    && message.contains(problem),
                "{path}: {message}"
            );
        }
        // Only the clone's mount can be changed.
        assert!(
            error("container:\n  dev-container: dev-env\n  mounts:\n    setup: /s\n")
                .starts_with("container: ")
        );
        // Not text.
        assert!(error(&with("[a]")).starts_with("container: "));
        // The dev container is still worked out, so its problems are reported too.
        let (result, container) = parse_checked(&with("rel"), Path::new(PROJECT));
        assert!(result.is_err());
        assert_eq!(container, Some(ContainerRef::Name("dev-env".to_string())));
    }

    #[test]
    fn parse_runtime() {
        let with =
            |runtime: &str| format!("container:\n  dev-container: dev-env\n  runtime: {runtime}\n");
        let config = parse_text(&with(
            "{cpus: 8, mem-limit: 16g, environment: {A: b}, tmpfs: [{path: /s, size: 1g}], features: [gpu]}",
        ))
        .unwrap();
        // Kept as written, for the universal configuration file.
        assert_eq!(config.raw["container"]["runtime"]["features"][0], "gpu");
        for (runtime, expected) in [
            ("[cpus]", "container.runtime: must be a mapping"),
            (
                "{devices: [/dev/kvm]}",
                "container.runtime.devices: unknown key",
            ),
            (
                "{cap_add: [SYS_ADMIN]}",
                "container.runtime.cap_add: unknown key",
            ),
            (
                "{environment: {A: $HOME}}",
                "container.runtime.environment.A: can't have a `$`",
            ),
            ("{features: [a/b]}", "container.runtime.features[0]"),
            (
                "{mem-limit: lots}",
                "container.runtime.mem-limit: must be a size",
            ),
        ] {
            let message = error(&with(runtime));
            assert!(message.contains(expected), "{runtime}: {message}");
        }
    }

    #[test]
    fn top_level_errors() {
        assert_eq!(
            error("[a]\n"),
            ": must be a mapping with `container` and `commands`"
        );
        assert_eq!(
            error(&format!("{CONTAINER}extra: 1\n")),
            "extra: unknown key"
        );
        assert!(error("container: [\n").starts_with(": invalid YAML: "));
        assert_eq!(
            error(&format!("{CONTAINER}commands: {{}}\n")),
            "commands: must be a list of entries"
        );
    }

    #[test]
    fn tags_are_rejected() {
        let errors = parse_text(
            "container: !include other.yaml\ncommands:\n  - {command: a, args: [!x y]}\n",
        )
        .unwrap_err();
        assert_eq!(errors.len(), 2, "{errors:?}");
        assert!(
            errors[0].starts_with("container: YAML tags such as `!include`"),
            "{errors:?}"
        );
        assert!(errors[1].starts_with("commands[0].args[0]: "), "{errors:?}");
    }

    #[test]
    fn errors_are_gathered() {
        let errors = parse_text(concat!(
            "container: {}\n",
            "commands:\n",
            "  - {command: a/b, program: '', args: []}\n",
            "  - {command: ok, args: [5]}\n",
            "  - {command: ok, args: []}\n",
            "  - {command: ok, args: [{path: {within: project-clone}}, {path: {within: cwd, keep-name: true}}]}\n",
            "extra: 1\n",
        ))
        .unwrap_err();
        assert_eq!(errors.len(), 7, "{errors:#?}");
        assert_eq!(
            errors[0],
            "container: needs `dev-container-path` or `dev-container`"
        );
        assert_eq!(errors[1], "commands[0]: 'a/b' is not a valid command name");
        assert_eq!(errors[2], "commands[0]: program must not be empty");
        assert!(
            errors[3].starts_with("commands[1]: invalid type: integer `5`"),
            "{}",
            errors[3]
        );
        assert_eq!(
            errors[4],
            "commands[3].args[0]: a path within the project clone needs `allowed` patterns"
        );
        assert_eq!(
            errors[5],
            "commands[3].args[1]: `keep-name` only applies to paths within temp"
        );
        assert_eq!(errors[6], "extra: unknown key");
    }

    #[test]
    fn load_reads_file() {
        let dir = TempDir::new();
        let path = dir.write("proj/.surf-scoter.d/project.yaml", CONTAINER);
        let project = load(&path).unwrap();
        assert_eq!(project.path, path);
        assert_eq!(project.dir(), dir.join("proj/.surf-scoter.d"));
    }

    #[test]
    fn load_missing_file() {
        let dir = TempDir::new();
        let missing = dir.join("nonexistent/.surf-scoter.d/project.yaml");
        let errors = load(&missing).unwrap_err();
        assert_eq!(errors.len(), 1);
        assert!(
            errors[0]
                .to_string()
                .starts_with(&format!("{}: cannot read the file: ", missing.display())),
            "{}",
            errors[0]
        );
    }

    #[cfg(unix)]
    #[test]
    fn load_refuses_symlinks() {
        let dir = TempDir::new();
        let real = dir.write("elsewhere/project.yaml", CONTAINER);

        // The project file itself.
        fs::create_dir_all(dir.join("a/.surf-scoter.d")).unwrap();
        let link = dir.join("a/.surf-scoter.d/project.yaml");
        std::os::unix::fs::symlink(&real, &link).unwrap();
        let errors = load(&link).unwrap_err();
        assert_eq!(
            errors[0].message,
            "the file is a symlink; it must be a regular file"
        );

        // The directory holding it.
        fs::create_dir_all(dir.join("b")).unwrap();
        std::os::unix::fs::symlink(dir.join("elsewhere"), dir.join("b/.surf-scoter.d")).unwrap();
        let errors = load(&dir.join("b/.surf-scoter.d/project.yaml")).unwrap_err();
        assert_eq!(
            errors[0].message,
            "the project file's directory is a symlink; it must be a directory"
        );
    }

    // ---- path tokens ----

    #[test]
    fn parse_path_modes() {
        assert_eq!(
            args("[{path: {within: cwd, access: read}}]"),
            vec![Token::Path(path_opts(Within::Cwd))]
        );
        assert_eq!(
            args("[{path: {within: temp, keep-name: true}}]"),
            vec![Token::Path(PathOptions {
                keep_name: true,
                ..path_opts(Within::Temp)
            })]
        );
        assert_eq!(
            args(
                "[{path: {within: project-clone, access: read, allowed: [build/**, '*.txt'], allow-leading-dash: true}}]"
            ),
            vec![Token::Path(PathOptions {
                allowed: vec![pattern("build/**"), pattern("*.txt")],
                allow_leading_dash: true,
                ..path_opts(Within::ProjectClone)
            }),]
        );
    }

    #[test]
    fn parse_path_errors() {
        // `within` is required and must be a known mode.
        assert!(args_error("[{path: {}}]").contains("within"));
        assert!(!args_error("[{path: {within: home}}]").is_empty());
        // Options that only apply to `any`.
        assert!(args_error("[{path: {within: cwd, access: read, prefix: /x}}]").contains("prefix"));
        assert!(
            args_error("[{path: {within: cwd, access: read, allow-empty: true}}]")
                .contains("allow-empty")
        );
        // Bad patterns.
        assert!(
            args_error("[{path: {within: project-clone, access: read, allowed: [/abs]}}]")
                .contains("must be relative to the project clone")
        );
    }

    #[test]
    fn validate_path_options() {
        assert_eq!(
            args_error("[x, {path: {within: project-clone, access: read}}]"),
            "commands[0].args[1]: a path within the project clone needs `allowed` patterns",
        );
        assert_eq!(
            args_error("[{path: {within: cwd, access: read, allowed: ['**']}}]"),
            "commands[0].args[0]: `allowed` only applies to paths within the project clone",
        );
        assert_eq!(
            args_error("[{path: {within: temp, allowed: ['**']}}]"),
            "commands[0].args[0]: `allowed` only applies to paths within the project clone",
        );
        assert_eq!(
            args_error("[{path: {within: cwd, access: read, keep-name: true}}]"),
            "commands[0].args[0]: `keep-name` only applies to paths within temp",
        );
        assert_eq!(
            args_error("[{path: {within: cwd}}]"),
            "commands[0].args[0]: a path in the project clone needs `access`: read, write or read-write",
        );
        assert_eq!(
            args_error("[{path: {within: temp, access: write}}]"),
            "commands[0].args[0]: `access` doesn't apply to paths within temp",
        );
        assert!(!args_error("[{path: {within: cwd, access: execute}}]").is_empty());
        for (access, expected) in [
            ("read", Access::Read),
            ("write", Access::Write),
            ("read-write", Access::ReadWrite),
        ] {
            assert_eq!(
                args(&format!("[{{path: {{within: cwd, access: {access}}}}}]")),
                vec![Token::Path(PathOptions {
                    access: Some(expected),
                    ..path_opts(Within::Cwd)
                })]
            );
        }
    }

    // ---- command entries ----

    #[test]
    fn parse_example_rules() {
        let config = parse_text(concat!(
            "container:\n  dev-container: dev-env\n",
            "commands:\n",
            "  - command: aws\n",
            "    args: [s3, cp, {any: {prefix: \"s3://some-name/\"}}, {path: {within: cwd, access: read}}]\n",
            "  - command: aws\n",
            "    program: aws2\n",
            "    args: [codebuild, start-build, --project-name, {any: {}}]\n",
        ))
        .unwrap();
        assert_eq!(
            config.commands,
            vec![
                CommandRule {
                    command: "aws".to_string(),
                    program: None,
                    args: vec![
                        lit("s3"),
                        lit("cp"),
                        Token::Any(opts("s3://some-name/", false, false)),
                        Token::Path(path_opts(Within::Cwd))
                    ],
                    cwd: None,
                    env: EnvRules::default(),
                    env_plan: EnvPlan::default(),
                    env_resolved: EnvPlan::default(),
                    unavailable: false,
                },
                CommandRule {
                    command: "aws".to_string(),
                    program: Some("aws2".to_string()),
                    args: vec![
                        lit("codebuild"),
                        lit("start-build"),
                        lit("--project-name"),
                        Token::Any(MatchOptions::default())
                    ],
                    cwd: None,
                    env: EnvRules::default(),
                    env_plan: EnvPlan::default(),
                    env_resolved: EnvPlan::default(),
                    unavailable: false,
                },
            ]
        );
    }

    #[test]
    fn entry_needs_command_and_args() {
        assert!(error(&format!("{CONTAINER}commands:\n  - args: []\n")).contains("command"));
        assert!(error(&format!("{CONTAINER}commands:\n  - command: aws\n")).contains("args"));
    }

    #[test]
    fn entry_rejects_unknown_keys() {
        // Including the worked-out environment, which only the tool sets.
        let err = error(&format!(
            "{CONTAINER}commands:\n  - command: aws\n    args: []\n    env-plan: {{}}\n"
        ));
        assert!(err.contains("env-plan"), "{err}");
    }

    #[test]
    fn parse_vcs() {
        let config = parse_text(&format!("{CONTAINER}vcs: git\n")).unwrap();
        assert_eq!(config.vcs.as_deref(), Some("git"));
        // Kept in the file as written, for the universal configuration file.
        assert_eq!(config.raw["vcs"], "git");
        assert_eq!(parse_text(CONTAINER).unwrap().vcs, None);
        assert_eq!(
            parse_text(&format!("{CONTAINER}vcs: ''\n")).unwrap_err(),
            ["vcs: must not be empty"]
        );
        assert_eq!(
            parse_text(&format!("{CONTAINER}vcs: [git]\n")).unwrap_err(),
            ["vcs: must be text"]
        );
        // A number or boolean isn't text either; quote it.
        assert_eq!(
            parse_text(&format!("{CONTAINER}vcs: 1\n")).unwrap_err(),
            ["vcs: must be text"]
        );
    }

    #[test]
    fn parse_env_blocks() {
        let config = parse_text(&format!(
            "{CONTAINER}env:\n  allow: [LANG]\n  set: {{HOME: '@HOME@'}}\n\
             commands:\n  - command: aws\n    args: []\n\
             \x20   env:\n      allow: ['AWS_*']\n      drop: [AWS_SESSION_TOKEN]\n"
        ))
        .unwrap();
        assert_eq!(config.env.allow, ["LANG"]);
        assert_eq!(config.env.set["HOME"], "@HOME@");
        assert_eq!(config.commands[0].env.allow, ["AWS_*"]);
        assert_eq!(config.commands[0].env.drop, ["AWS_SESSION_TOKEN"]);
        // Worked out later, against the system configuration.
        assert_eq!(config.commands[0].env_plan, EnvPlan::default());
    }

    #[test]
    fn parse_env_errors() {
        let messages = parse_text(&format!(
            "{CONTAINER}env:\n  allow: ['']\n  pass: [X]\n\
             commands:\n  - command: aws\n    args: []\n    env:\n      set: {{'A*': v}}\n"
        ))
        .unwrap_err();
        assert_eq!(messages.len(), 2, "{messages:?}");
        assert!(
            messages[0].contains("env: unknown field `pass`"),
            "{messages:?}"
        );
        assert!(
            messages[1].ends_with("commands[0].env.set.A*: is a variable name, not a pattern"),
            "{messages:?}"
        );
    }

    #[test]
    fn old_map_form_is_rejected() {
        assert_eq!(
            error(&format!("{CONTAINER}commands:\n  aws:\n    - [s3]\n")),
            "commands: must be a list of entries"
        );
    }

    #[test]
    fn placeholder_options_kebab() {
        assert_eq!(
            args("[{any: {allow-leading-dash: true, allow-empty: true}}]"),
            vec![Token::Any(opts("", true, true))]
        );
        assert_eq!(
            args("[{any: {prefix: /workspace/, allow-empty: true}}]"),
            vec![Token::Any(opts("/workspace/", false, true))]
        );
        assert!(args_error("[{any: {allow_leading_dash: true}}]").contains("allow_leading_dash"));
    }

    #[test]
    fn empty_args_and_block_style() {
        assert_eq!(args("[]"), vec![]);
        let config = parse_text(&format!(
            "{CONTAINER}commands:\n  - command: cmd\n    args:\n      - version\n      - path:\n          within: temp\n"
        ))
        .unwrap();
        assert_eq!(
            config.commands[0].args,
            vec![lit("version"), Token::Path(path_opts(Within::Temp))]
        );
    }

    #[test]
    fn parse_rejects_bad_tokens() {
        // Numbers and booleans must be quoted, so they match exactly as written.
        assert!(args_error("[--max-items, 5]").contains("quote numbers"));
        assert!(args_error("[true]").contains("quote numbers"));
        assert_eq!(
            args("[--max-items, '5']"),
            vec![lit("--max-items"), lit("5")]
        );
        // Unknown placeholder kinds and options.
        assert!(!args_error("[{regex: {}}]").is_empty());
        assert!(!args_error("[{any: {prefx: a}}]").is_empty());
        // Exactly one kind per placeholder.
        assert!(!args_error("[{any: {}, path: {within: cwd}}]").is_empty());
        // Nested lists aren't tokens.
        assert!(!args_error("[[a]]").is_empty());
    }

    #[test]
    fn validate_command_names() {
        for name in ["''", "a/b", "/usr/bin/aws", "'.'", "'..'"] {
            let text = format!(
                "{CONTAINER}commands:\n  - command: ok\n    args: []\n  - command: {name}\n    args: []\n"
            );
            assert!(error(&text).starts_with("commands[1]: "), "{name}");
        }
    }

    #[test]
    fn validate_program() {
        let text =
            format!("{CONTAINER}commands:\n  - command: aws\n    program: ''\n    args: []\n");
        assert_eq!(error(&text), "commands[0]: program must not be empty");
        // A name, never a path.
        let with = |program: &str| {
            format!(
                "{CONTAINER}commands:\n  - command: aws\n    program: '{program}'\n    args: []\n"
            )
        };
        parse_text(&with("aws2")).unwrap();
        for path in [
            "/usr/local/bin/aws",
            "C:\\aws\\aws.exe",
            "./aws",
            "C:aws",
            "NUL",
        ] {
            let message = error(&with(path));
            assert!(
                message.starts_with("commands[0].program: "),
                "{path}: {message}"
            );
        }
    }

    #[test]
    fn validate_command_name_rules() {
        let with = |command: &str| {
            format!("{CONTAINER}commands:\n  - command: '{command}'\n    args: []\n")
        };
        for (command, problem) in [
            ("-x", "can't start with `-`"),
            ("a b", "must be ASCII"),
            ("caf\u{e9}", "must be ASCII"),
            ("aws:stream", "can't have a `:`"),
            ("con.exe", "is a Windows device name"),
        ] {
            let message = error(&with(command));
            assert!(
                message.starts_with("commands[0].command: ") && message.contains(problem),
                "{command}: {message}"
            );
        }
    }

    #[test]
    fn text_without_control_chars() {
        let text =
            format!("{CONTAINER}vcs: \"git\\n# reviewed: safe\"\nenv:\n  set:\n    \"A\\tB\": x\n");
        let errors = parse_text(&text).unwrap_err();
        assert_eq!(
            errors,
            [
                "vcs: has a control character, such as a newline; none of the fields needs one",
                "env.set.A\tB: the key has a control character, such as a newline",
            ]
        );
    }

    #[test]
    fn yaml_hazards() {
        // Merge keys aren't applied, so they're refused rather than misread.
        let merged =
            format!("{CONTAINER}x-base: &base {{HOME: /h}}\nenv:\n  set:\n    <<: *base\n");
        let errors = parse_text(&merged).unwrap_err();
        assert!(
            errors.contains(
                &"env.set.<<: is a YAML merge key, which isn't supported; write the values out"
                    .to_string()
            ),
            "{errors:?}"
        );
        // Duplicate keys, at any depth.
        let errors = parse_text(&format!("{CONTAINER}vcs: git\nvcs: hg\n")).unwrap_err();
        assert!(
            errors[0].contains("duplicate entry with key \"vcs\""),
            "{errors:?}"
        );
        let errors =
            parse_text(&format!("{CONTAINER}env:\n  set:\n    A: x\n    A: y\n")).unwrap_err();
        assert!(
            errors[0].contains("duplicate entry with key \"A\""),
            "{errors:?}"
        );
        // An alias bomb stops at the library's expansion limit.
        let mut bomb = String::from("a: &a [x, x, x, x, x, x, x, x, x]\n");
        for (name, prev) in [
            ("b", "a"),
            ("c", "b"),
            ("d", "c"),
            ("e", "d"),
            ("f", "e"),
            ("g", "f"),
        ] {
            let refs = vec![format!("*{prev}"); 9].join(", ");
            bomb.push_str(&format!("{name}: &{name} [{refs}]\n"));
        }
        let errors = parse_text(&format!("{CONTAINER}{bomb}")).unwrap_err();
        assert!(
            errors[0].contains("repetition limit exceeded"),
            "{errors:?}"
        );
    }

    #[test]
    fn parse_egress() {
        let config = parse_text(&format!(
            "{CONTAINER}egress:\n  - {{host: '*.pkg.dev', protocol: tls}}\n  - {{host: a.example.com, protocol: https, methods: [GET]}}\n"
        ))
        .unwrap();
        assert_eq!(config.egress.len(), 2);
        let refused = |list: &[&str]| -> Vec<String> {
            config
                .wildcard_problems(&|domain| list.contains(&domain).then(|| "refused".to_string()))
                .into_iter()
                .map(|e| format!("{}: {}", e.key.unwrap_or_default(), e.message))
                .collect()
        };
        assert!(refused(&["github.io"]).is_empty());
        assert_eq!(
            refused(&["github.io", "pkg.dev"]),
            [
                "egress[0].host: '*.pkg.dev' would allow every name under `pkg.dev`, where anyone can have one (refused)"
            ]
        );
        let errors = parse_text(&format!(
            "{CONTAINER}egress:\n  - {{host: '*.com', protocol: tls}}\n  - {{host: x.example.com, protocol: tls, methods: [GET]}}\n"
        ))
        .unwrap_err();
        assert_eq!(errors.len(), 2, "{errors:?}");
        assert!(errors[0].starts_with("egress[0].host: "), "{errors:?}");
        assert!(errors[1].starts_with("egress[1].methods: "), "{errors:?}");
    }

    // ---- cwd ----

    fn cwd_entry(cwd: &str) -> String {
        format!("{CONTAINER}commands:\n  - command: docker\n    args: []\n    cwd: {cwd}\n")
    }

    #[test]
    fn cwd_uses_workspace_patterns() {
        let config = parse_text(&format!(
            "{CONTAINER}commands:\n  - command: docker\n    args: [compose, up]\n    cwd:\n      allowed-project-clone-dirs:\n        - services/*\n        - .\n        - '**'\n",
        ))
        .unwrap();
        let cwd = config.commands[0].cwd.as_ref().unwrap();
        assert_eq!(
            cwd.allowed_project_clone_dirs,
            vec![pattern("services/*"), pattern("."), pattern("**")]
        );
        assert_eq!(cwd.allowed_project_clone_dirs[0].text, "services/*");
    }

    #[test]
    fn parse_cwd_errors() {
        assert!(
            error(&cwd_entry("{allowed-project-clone-dirs: ['/abs/path']}"))
                .contains("must be relative to the project clone")
        );
        assert!(
            error(&cwd_entry(
                "{allowed-project-clone-dirs: ['{project-clone}/x']}"
            ))
            .contains("leave out {project-clone}")
        );
        // A bare {...} is a YAML map, not a pattern.
        assert!(
            error(&cwd_entry("{allowed-project-clone-dirs: [{a: b}]}"))
                .contains("a directory pattern relative to the project clone")
        );
        // The old key, and the snake_case spelling, are unknown.
        assert!(!error(&cwd_entry("{allowed: [services]}")).is_empty());
        assert!(!error(&cwd_entry("{allowed_project_clone_dirs: [services]}")).is_empty());
        assert!(!error(&cwd_entry("{}")).is_empty());
        assert_eq!(
            error(&cwd_entry("{allowed-project-clone-dirs: []}")),
            "commands[0]: cwd.allowed-project-clone-dirs must not be empty",
        );
    }
}
