//! macOS main-Cockpit paper IPC. This module does not mint grants or load files.
use std::sync::Arc;

use serde_json::{json, Value};
use tauri::{Manager, WebviewWindow};

use crate::paper_jobs::{Error, JobId, Open, PaperJobs, Start};
use crate::paper_process::{Error as WorkerError, PdfFault};

const MAX_PDF_BYTES: usize = 32 * 1024 * 1024;
const MAX_PAGE: u32 = 10_000;
const MAX_INDEX: usize = 256;
const MAX_START: u32 = 80_000;
const MAX_START_TEXT: usize = 256;

/// Provided only by the trusted Reader broker, never synthesized from an IPC
/// URL, path, owner or generation. A lease is unique to a verified main-WebView
/// instance/epoch and its authorized document generation. Snapshots are already
/// bounded and pinned; these methods neither fetch nor wait on the UI thread.
pub(crate) trait PaperReaderBroker: Send + Sync + 'static {
    fn is_live(&self, lease: &str) -> bool;
    fn pinned_pdf(&self, lease: &str) -> Option<Arc<[u8]>>;
}

pub(crate) struct PaperSpeech {
    broker: Arc<dyn PaperReaderBroker>,
    jobs: PaperJobs<String>,
}

impl PaperSpeech {
    pub(crate) fn new(broker: Arc<dyn PaperReaderBroker>) -> Self {
        Self { broker, jobs: PaperJobs::default() }
    }

    /// Trusted broker hook, not an IPC command: mark the lease dead first, then
    /// invoke this on close/replace/hide/Stop/owner/epoch change or expiry.
    /// Works even when JS has not yet received the new jobId.
    pub(crate) fn retire_lease(&self, lease: &str) {
        let _ = self.jobs.revoke_scope(&lease.to_owned());
    }

    fn reserve_open(&self, scope: String, page: u32, start: Option<Start>) -> Result<Open<String>, Error> {
        if !self.broker.is_live(&scope) {
            return Err(Error::Stale);
        }
        let pdf = self.broker.pinned_pdf(&scope).ok_or(Error::Stale)?;
        if pdf.len() > MAX_PDF_BYTES || !pdf.starts_with(b"%PDF-") {
            return Err(Error::Unavailable);
        }
        // No provider calls, filesystem lookups or JS bytes in this worker.
        let opening = self.jobs.open_pinned(scope.clone(), pdf, page, start)?;
        let id = opening.id();
        // Covers a retire event between the initial check and reservation.
        if !self.broker.is_live(&scope) {
            let _ = self.jobs.revoke(&scope, id);
            return Err(Error::Stale);
        }
        Ok(opening)
    }

    fn current(&self, scope: &String, id: JobId) -> bool {
        self.broker.is_live(scope) && self.jobs.is_current(scope, id)
    }

    fn may_deliver(&self, scope: &String, id: JobId) -> bool {
        self.broker.is_live(scope) && self.jobs.may_deliver(scope, id)
    }
}

fn allowed_origin(label: &str, url: &str) -> bool {
    label == "main" && url == crate::BACKEND_URL
}

fn is_on(value: Option<&str>) -> bool {
    value == Some("1")
}

/// Whether this app was started with reading aloud switched on.
pub(crate) fn switched_on() -> bool {
    is_on(std::env::var("ORRERY_ENABLE_PRIVATE_PAPER_BRIDGE").ok().as_deref())
}

fn allowed_window(window: &WebviewWindow) -> bool {
    window.url().ok().is_some_and(|url| allowed_origin(window.label(), url.as_str()))
}

pub(crate) fn playback_window(window: &WebviewWindow) -> bool {
    allowed_window(window)
        && window.is_visible().ok() == Some(true)
        && window.is_minimized().ok() == Some(false)
}

fn speech_state(window: &WebviewWindow) -> Option<Arc<PaperSpeech>> {
    if !allowed_window(window) {
        return None;
    }
    // Without the state every call is denied, including from the main Cockpit.
    window.try_state::<Arc<PaperSpeech>>().map(|state| Arc::clone(state.inner()))
}

fn valid_lease(lease: &str) -> bool {
    (1..=128).contains(&lease.len())
        && lease.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
}

fn reason(error: Option<Error>) -> &'static str {
    match error {
        Some(Error::Worker(WorkerError::Pdf(PdfFault::NoText))) => "empty",
        Some(Error::Worker(WorkerError::Pdf(PdfFault::PageOutOfRange))) => "page-range",
        Some(Error::UnsupportedLanguage) => "language",
        Some(Error::UnverifiedLayout) => "layout",
        _ => "unavailable",
    }
}

/// Both parts or neither: a place without the text seen there cannot be checked.
fn selected_start(at: Option<u32>, text: Option<String>) -> Option<Option<Start>> {
    match (at, text) {
        (None, None) => Some(None),
        (Some(at), Some(text)) if at <= MAX_START && !text.trim().is_empty() && text.len() <= MAX_START_TEXT => {
            Some(Some(Start { at, text }))
        }
        _ => None,
    }
}

fn open_blocked(error: Option<Error>) -> Value {
    json!({ "kind": "blocked", "reason": reason(error) })
}

fn next_blocked(job_id: &str, index: usize, error: Option<Error>) -> Value {
    json!({ "kind": "blocked", "jobId": job_id, "index": index, "reason": reason(error) })
}

fn opened_response(id: JobId, page: u32, page_count: u32, skipped: bool, page_info: bool) -> Option<Value> {
    if !page_info {
        return Some(json!({ "kind": "opened", "jobId": id.to_wire() }));
    }
    if !(1..=MAX_PAGE).contains(&page) || !(page..=MAX_PAGE).contains(&page_count) {
        return None;
    }
    Some(json!({ "kind": "opened", "jobId": id.to_wire(), "page": page, "pageCount": page_count, "skipped": skipped }))
}

/// Only on or off, so that the cockpit can keep the button and say why reading
/// is not ready, or show nothing at all.
#[tauri::command]
pub(crate) fn paper_speech_enabled(window: WebviewWindow) -> bool {
    allowed_window(&window) && switched_on()
}

#[tauri::command]
pub(crate) async fn paper_speech_open(
    window: WebviewWindow, lease_id: String, page: u32, page_info: Option<bool>,
    start: Option<u32>, start_text: Option<String>,
) -> Value {
    let Some(start) = selected_start(start, start_text) else { return open_blocked(None) };
    if !valid_lease(&lease_id) || !(1..=MAX_PAGE).contains(&page) || !playback_window(&window) {
        return open_blocked(None);
    }
    let Some(state) = speech_state(&window) else { return open_blocked(None) };
    let opening = match state.reserve_open(lease_id.clone(), page, start) {
        Ok(ticket) => ticket,
        Err(error) => return open_blocked(Some(error)),
    };
    let id = opening.id();
    let ready = match tauri::async_runtime::spawn_blocking(move || opening.run()).await {
        Ok(Ok(ready)) => ready,
        Ok(Err(error)) if playback_window(&window) && state.broker.is_live(&lease_id) => {
            return open_blocked(Some(error));
        }
        Ok(Err(_)) => return open_blocked(None),
        Err(_) => return open_blocked(None),
    };
    if !playback_window(&window) || !state.current(&lease_id, id) {
        let _ = state.jobs.revoke(&lease_id, id);
        return open_blocked(None);
    }
    let Some(response) = opened_response(id, page, ready.page_count, ready.skipped, page_info == Some(true)) else {
        let _ = state.jobs.revoke(&lease_id, id);
        return open_blocked(None);
    };
    response
}

#[tauri::command]
pub(crate) async fn paper_speech_next(window: WebviewWindow, lease_id: String, job_id: String, index: usize) -> Value {
    let Some(id) = JobId::from_wire(&job_id) else { return next_blocked("", 0, None) };
    if !valid_lease(&lease_id) || index > MAX_INDEX || !playback_window(&window) {
        return next_blocked(&job_id, index, None);
    }
    let Some(state) = speech_state(&window) else { return next_blocked(&job_id, index, None) };
    if !state.broker.is_live(&lease_id) {
        let _ = state.jobs.revoke(&lease_id, id);
        return next_blocked(&job_id, index, None);
    }
    let pull = match state.jobs.pull_for_playback(&lease_id, id, index) {
        Ok(Some(pull)) => pull,
        Ok(None) if playback_window(&window) && state.broker.is_live(&lease_id) => {
            return json!({ "kind": "done", "jobId": job_id, "index": index });
        }
        Ok(None) => return next_blocked(&job_id, index, None),
        Err(error) => return next_blocked(&job_id, index, Some(error)),
    };
    let clip = match tauri::async_runtime::spawn_blocking(move || pull.run()).await {
        Ok(Ok(clip)) => clip,
        Ok(Err(error)) if playback_window(&window) && state.broker.is_live(&lease_id) => {
            return next_blocked(&job_id, index, Some(error));
        }
        Ok(Err(_)) => return next_blocked(&job_id, index, None),
        Err(_) => return next_blocked(&job_id, index, None),
    };
    if !playback_window(&window) || !state.may_deliver(&lease_id, id) {
        let _ = state.jobs.revoke(&lease_id, id);
        return next_blocked(&job_id, index, None);
    }
    // The runner has already validated and capped PCM. The JS transport
    // converts the bounded byte array, then rechecks its playback generation.
    // `from` is where reading this clip again starts; in a table it can exceed `to`.
    let (Some(first), Some(last)) = (clip.spans.first(), clip.spans.last()) else {
        return next_blocked(&job_id, index, None);
    };
    json!({ "kind": "chunk", "jobId": job_id, "index": index, "wav": clip.wav,
        "from": first[0], "to": last[1], "spans": clip.spans })
}

#[tauri::command]
pub(crate) fn paper_speech_cancel(window: WebviewWindow, lease_id: String, job_id: String) {
    if valid_lease(&lease_id) {
        if let (Some(id), Some(state)) = (JobId::from_wire(&job_id), speech_state(&window)) {
            // Same opaque lease + exact job required, including on best-effort
            // cleanup after UI cancellation; no result reveals another job.
            let _ = state.jobs.revoke(&lease_id, id);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paper_page_count_is_opt_in_and_bounded_by_the_physical_page() {
        let id = JobId::from_wire("1").unwrap();
        assert_eq!(opened_response(id, 1, 2, false, false), Some(json!({ "kind":"opened", "jobId":"1" })));
        assert_eq!(opened_response(id, 2, 3, true, true), Some(json!({
            "kind":"opened", "jobId":"1", "page":2, "pageCount":3, "skipped":true
        })));
        for (page, count) in [(0, 2), (2, 1), (1, 0), (1, MAX_PAGE + 1)] {
            assert_eq!(opened_response(id, page, count, false, true), None);
        }
        assert!(selected_start(None, None).is_some_and(|s| s.is_none()));
        assert!(selected_start(Some(3), Some("本文".to_owned())).is_some_and(|s| s.is_some()));
        for (at, text) in [(Some(3), None), (None, Some("本文")), (Some(3), Some(" ")), (Some(MAX_START + 1), Some("本文"))] {
            assert!(selected_start(at, text.map(str::to_owned)).is_none());
        }
    }

    #[test]
    fn paper_faults_render_only_fixed_safe_codes() {
        assert_eq!(reason(Some(Error::UnsupportedLanguage)), "language");
        assert_eq!(reason(Some(Error::UnverifiedLayout)), "layout");
        assert_eq!(reason(Some(Error::Worker(WorkerError::Pdf(PdfFault::PageOutOfRange)))), "page-range");
        assert_eq!(reason(Some(Error::Worker(WorkerError::Pdf(PdfFault::NoText)))), "empty");
        // NotSupported alone is not proof of an unreadable layout or language.
        assert_eq!(reason(Some(Error::Worker(WorkerError::NotSupported))), "unavailable");
        assert_eq!(reason(Some(Error::Stale)), "unavailable");
        assert_eq!(reason(None), "unavailable");
    }

    #[test]
    fn paper_open_without_the_bundled_helpers_says_unavailable() {
        struct Granted;
        impl PaperReaderBroker for Granted {
            fn is_live(&self, _: &str) -> bool { true }
            fn pinned_pdf(&self, _: &str) -> Option<Arc<[u8]>> { Some(Arc::from(&b"%PDF-1.4"[..])) }
        }
        // A test binary is not inside an app bundle, so no helper is beside it.
        let state = PaperSpeech::new(Arc::new(Granted));
        let lease = "fixture".to_owned();
        for _ in 0..2 {
            let opening = state.reserve_open(lease.clone(), 1, None).expect("a job is reserved");
            let error = opening.run().err().expect("no helper to run");
            assert_eq!(error, Error::Worker(WorkerError::Unavailable));
            assert_eq!(open_blocked(Some(error)), json!({ "kind":"blocked", "reason":"unavailable" }));
        }
    }

    #[test]
    fn paper_reading_is_off_unless_the_switch_is_exactly_one() {
        assert!(is_on(Some("1")));
        for value in [None, Some(""), Some("0"), Some("true"), Some("1 ")] {
            assert!(!is_on(value), "{value:?}");
        }
    }

    #[test]
    fn paper_ipc_requires_exact_main_cockpit_origin() {
        let url = crate::BACKEND_URL;
        assert!(allowed_origin("main", url));
        assert!(!allowed_origin("pane-1", url));
        assert!(!allowed_origin("main", &url.replace("/cockpit.html", "/")));
        assert!(!allowed_origin("main", &url.replace("/cockpit.html", "/other.html")));
        assert!(!allowed_origin("main", &format!("{url}?solo=1")));
        assert!(!allowed_origin("main", &format!("{url}#p")));
        assert!(!allowed_origin("main", &url.replace("127.0.0.1", "localhost")));
        assert!(!allowed_origin("main", "tauri://localhost/index.html"));
        assert!(!allowed_origin("main", "http://example.test:8791/cockpit.html"));
    }

    #[test]
    fn paper_ipc_rejects_unbounded_or_pathlike_lease_and_noncanonical_job() {
        assert!(valid_lease("fixture_1-ok"));
        assert!(!valid_lease(&"x".repeat(129)));
        assert!(!valid_lease(""));
        assert!(!valid_lease("../lease"));
        for token in ["00", "0", "+1", "01", "1.0", "18446744073709551616", "../1"] {
            assert!(JobId::from_wire(token).is_none(), "{token}");
        }
        assert_eq!(JobId::from_wire("42").unwrap().to_wire(), "42");
    }
}
