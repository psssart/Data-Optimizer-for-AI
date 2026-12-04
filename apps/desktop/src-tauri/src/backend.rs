//! Starts the Python API server (`dataopt serve`) as a sidecar process.
//!
//! Handshake (see `docs/architecture.md`, "Sidecar protocol"):
//!
//! 1. Generate a random token and pass it in `DATAOPT_TOKEN` (never on the command line).
//! 2. Start `dataopt serve --port 0 --exit-on-stdin-close` with piped stdin/stdout.
//! 3. Wait for one JSON line on stdout: `{"event":"ready","host":..,"port":..,..}`.
//! 4. Keep the child's stdin open; closing it (or our own process dying) stops the server.
//!
//! Which `dataopt` is started:
//! * `DATAOPT_SERVER_CMD` (path to a `dataopt` executable), if set;
//! * otherwise, in debug builds, `uv run` against the repository's `backend/` workspace;
//! * release builds will bundle a frozen server (Phase 6); until then they need the variable.

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Mutex, mpsc};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State};

pub const TOKEN_ENV_VAR: &str = "DATAOPT_TOKEN";
pub const SERVER_CMD_ENV_VAR: &str = "DATAOPT_SERVER_CMD";
pub const API_VERSION: &str = "v1";
pub const STATUS_EVENT: &str = "backend-status";

/// The first `uv run` may need to create the virtual environment, so be generous.
const READY_TIMEOUT: Duration = Duration::from_secs(120);
const SHUTDOWN_GRACE: Duration = Duration::from_secs(5);

const SERVE_ARGS: [&str; 4] = ["serve", "--port", "0", "--exit-on-stdin-close"];

// --- protocol ----------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct ReadyMessage {
    pub event: String,
    pub host: String,
    pub port: u16,
    pub pid: u32,
    pub api_version: String,
}

impl ReadyMessage {
    /// Origin of the server; API paths (`/api/v1/...`) are appended by the client.
    pub fn base_url(&self) -> String {
        if self.host.contains(':') {
            format!("http://[{}]:{}", self.host, self.port)
        } else {
            format!("http://{}:{}", self.host, self.port)
        }
    }
}

pub fn parse_ready_line(line: &str) -> Result<ReadyMessage, String> {
    let message: ReadyMessage = serde_json::from_str(line.trim())
        .map_err(|err| format!("Unexpected output from the backend ({err}): {line}"))?;
    if message.event != "ready" {
        return Err(format!("Expected a 'ready' event, got '{}'", message.event));
    }
    if message.api_version != API_VERSION {
        return Err(format!(
            "Backend speaks API {}, this app needs {API_VERSION}",
            message.api_version
        ));
    }
    if !matches!(message.host.as_str(), "127.0.0.1" | "::1" | "localhost") {
        return Err(format!(
            "Backend listens on non-loopback host {}",
            message.host
        ));
    }
    Ok(message)
}

pub fn generate_token() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|err| format!("Cannot generate API token: {err}"))?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

// --- launching ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LaunchSpec {
    pub program: String,
    pub args: Vec<String>,
}

impl LaunchSpec {
    pub fn describe(&self) -> String {
        std::iter::once(self.program.as_str())
            .chain(self.args.iter().map(String::as_str))
            .collect::<Vec<_>>()
            .join(" ")
    }
}

fn repo_backend_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../backend")
}

pub fn resolve_launch_spec(
    server_cmd: Option<String>,
    debug_build: bool,
) -> Result<LaunchSpec, String> {
    let serve_args = SERVE_ARGS.iter().map(|s| s.to_string());
    if let Some(program) = server_cmd.filter(|cmd| !cmd.trim().is_empty()) {
        return Ok(LaunchSpec {
            program,
            args: serve_args.collect(),
        });
    }
    if debug_build {
        let backend = repo_backend_dir();
        let backend = backend.canonicalize().unwrap_or(backend);
        let mut args = vec![
            "run".to_string(),
            "--quiet".to_string(),
            "--frozen".to_string(),
            "--project".to_string(),
            backend.to_string_lossy().into_owned(),
            "dataopt".to_string(),
        ];
        args.extend(serve_args);
        return Ok(LaunchSpec {
            program: "uv".to_string(),
            args,
        });
    }
    Err(format!(
        "No bundled backend in this build yet. Set {SERVER_CMD_ENV_VAR} to the path of a \
         `dataopt` executable."
    ))
}

/// A started server: dropping `stdin` asks it to shut down.
#[derive(Debug)]
pub struct Running {
    child: Child,
    stdin: Option<ChildStdin>,
    pub ready: ReadyMessage,
}

impl Running {
    /// Close stdin so the server exits on its own; kill it if it does not within `grace`.
    pub fn shutdown(mut self, grace: Duration) {
        drop(self.stdin.take());
        let deadline = Instant::now() + grace;
        while Instant::now() < deadline {
            match self.child.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) => thread::sleep(Duration::from_millis(50)),
                Err(_) => break,
            }
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub fn launch(spec: &LaunchSpec, token: &str, timeout: Duration) -> Result<Running, String> {
    let mut child = Command::new(&spec.program)
        .args(&spec.args)
        .env(TOKEN_ENV_VAR, token)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|err| format!("Cannot start `{}`: {err}", spec.describe()))?;

    let stdout = child.stdout.take().expect("stdout is piped");
    let (sender, receiver) = mpsc::channel::<String>();
    thread::spawn(move || {
        let mut lines = BufReader::new(stdout).lines();
        for line in lines.by_ref().map_while(Result::ok) {
            if !line.trim().is_empty() {
                let _ = sender.send(line);
                break;
            }
        }
        // stdout must keep being drained so the server never blocks on a full pipe.
        for line in lines.map_while(Result::ok) {
            eprintln!("[dataopt stdout] {line}");
        }
    });

    let outcome = match receiver.recv_timeout(timeout) {
        Ok(line) => parse_ready_line(&line),
        Err(mpsc::RecvTimeoutError::Timeout) => Err(format!(
            "The backend did not become ready within {} s.",
            timeout.as_secs()
        )),
        Err(mpsc::RecvTimeoutError::Disconnected) => {
            let status = child.wait().map(|s| s.to_string()).unwrap_or_default();
            Err(format!(
                "The backend exited before becoming ready ({status}). See its log output."
            ))
        }
    };
    match outcome {
        Ok(ready) => {
            let stdin = child.stdin.take();
            Ok(Running {
                child,
                stdin,
                ready,
            })
        }
        Err(message) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(message)
        }
    }
}

// --- Tauri state and commands ------------------------------------------------------------

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum BackendStatus {
    Starting {
        command: String,
    },
    Ready {
        base_url: String,
        token: String,
        pid: u32,
    },
    Failed {
        message: String,
    },
}

#[derive(Default)]
pub struct Backend {
    status: Mutex<Option<BackendStatus>>,
    running: Mutex<Option<Running>>,
}

impl Backend {
    fn set_status(&self, app: &AppHandle, status: BackendStatus) {
        *self.status.lock().expect("status lock") = Some(status.clone());
        let _ = app.emit(STATUS_EVENT, status);
    }

    fn is_starting(&self) -> bool {
        matches!(
            *self.status.lock().expect("status lock"),
            Some(BackendStatus::Starting { .. })
        )
    }

    pub fn shutdown(&self) {
        if let Some(running) = self.running.lock().expect("process lock").take() {
            running.shutdown(SHUTDOWN_GRACE);
        }
    }
}

/// Start the server on a background thread; progress is reported via `backend-status` events.
pub fn start(app: AppHandle) {
    let backend = app.state::<Backend>();
    let spec = match resolve_launch_spec(
        std::env::var(SERVER_CMD_ENV_VAR).ok(),
        cfg!(debug_assertions),
    ) {
        Ok(spec) => spec,
        Err(message) => return backend.set_status(&app, BackendStatus::Failed { message }),
    };
    backend.set_status(
        &app,
        BackendStatus::Starting {
            command: spec.describe(),
        },
    );

    let app = app.clone();
    thread::spawn(move || {
        let backend = app.state::<Backend>();
        let status = match generate_token()
            .and_then(|token| launch(&spec, &token, READY_TIMEOUT).map(|running| (running, token)))
        {
            Ok((running, token)) => {
                let status = BackendStatus::Ready {
                    base_url: running.ready.base_url(),
                    token,
                    pid: running.ready.pid,
                };
                *backend.running.lock().expect("process lock") = Some(running);
                status
            }
            Err(message) => BackendStatus::Failed { message },
        };
        backend.set_status(&app, status);
    });
}

#[tauri::command]
pub fn backend_status(backend: State<'_, Backend>) -> Option<BackendStatus> {
    backend.status.lock().expect("status lock").clone()
}

#[tauri::command]
pub fn restart_backend(app: AppHandle, backend: State<'_, Backend>) -> Result<(), String> {
    if backend.is_starting() {
        return Err("The backend is already starting.".to_string());
    }
    backend.shutdown();
    start(app);
    Ok(())
}

// --- tests -------------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const READY: &str =
        r#"{"event":"ready","host":"127.0.0.1","port":5123,"pid":42,"api_version":"v1"}"#;

    #[test]
    fn parses_ready_line() {
        let ready = parse_ready_line(&format!("{READY}\n")).unwrap();
        assert_eq!(ready.port, 5123);
        assert_eq!(ready.base_url(), "http://127.0.0.1:5123");
    }

    #[test]
    fn ipv6_base_url_uses_brackets() {
        let ready = parse_ready_line(&READY.replace("127.0.0.1", "::1")).unwrap();
        assert_eq!(ready.base_url(), "http://[::1]:5123");
    }

    #[test]
    fn rejects_bad_ready_lines() {
        assert!(parse_ready_line("INFO: started").is_err());
        assert!(parse_ready_line(&READY.replace("\"ready\"", "\"other\"")).is_err());
        assert!(parse_ready_line(&READY.replace("\"v1\"", "\"v2\"")).is_err());
        assert!(parse_ready_line(&READY.replace("127.0.0.1", "0.0.0.0")).is_err());
    }

    #[test]
    fn tokens_are_long_and_unique() {
        let a = generate_token().unwrap();
        assert_eq!(a.len(), 64);
        assert_ne!(a, generate_token().unwrap());
    }

    #[test]
    fn explicit_server_command_wins() {
        let spec = resolve_launch_spec(Some("/opt/dataopt".into()), true).unwrap();
        assert_eq!(spec.program, "/opt/dataopt");
        assert_eq!(spec.args, SERVE_ARGS);
    }

    #[test]
    fn debug_builds_use_uv_and_release_builds_need_a_command() {
        let spec = resolve_launch_spec(None, true).unwrap();
        assert_eq!(spec.program, "uv");
        assert!(spec.args.ends_with(&SERVE_ARGS.map(String::from)));
        assert!(resolve_launch_spec(Some("  ".into()), false).is_err());
    }

    #[cfg(unix)]
    fn fake_server(script: &str) -> LaunchSpec {
        LaunchSpec {
            program: "sh".into(),
            args: vec!["-c".into(), script.into()],
        }
    }

    #[cfg(unix)]
    #[test]
    fn launch_waits_for_ready_and_stops_on_stdin_close() {
        // Prints the token it received, then waits for stdin EOF like `--exit-on-stdin-close`.
        let script = format!(
            r#"echo; echo '{READY}'; test "${TOKEN_ENV_VAR}" = secret || exit 3; cat >/dev/null"#
        );
        let running = launch(&fake_server(&script), "secret", Duration::from_secs(10)).unwrap();
        assert_eq!(running.ready.pid, 42);
        let started = Instant::now();
        running.shutdown(Duration::from_secs(5));
        assert!(
            started.elapsed() < Duration::from_secs(4),
            "exited via stdin EOF, not kill"
        );
    }

    #[cfg(unix)]
    #[test]
    fn launch_reports_early_exit_and_garbage() {
        let err = launch(&fake_server("exit 7"), "t", Duration::from_secs(10)).unwrap_err();
        assert!(err.contains("exited before becoming ready"), "{err}");
        let err = launch(
            &fake_server("echo hello; sleep 30"),
            "t",
            Duration::from_secs(10),
        )
        .unwrap_err();
        assert!(err.contains("Unexpected output"), "{err}");
    }

    #[cfg(unix)]
    #[test]
    fn launch_times_out() {
        let err = launch(&fake_server("sleep 30"), "t", Duration::from_millis(300)).unwrap_err();
        assert!(err.contains("did not become ready"), "{err}");
    }

    #[test]
    fn missing_program_is_reported() {
        let spec = LaunchSpec {
            program: "definitely-not-a-real-binary-xyz".into(),
            args: vec![],
        };
        let err = launch(&spec, "t", Duration::from_secs(1)).err().unwrap();
        assert!(err.starts_with("Cannot start"), "{err}");
    }
}
