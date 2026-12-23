//! A private broker provider for the macOS paper-speech commands.
//! This module has no public command, HTTP route, path, URL, or caller-supplied owner.
use crate::paper_speech::PaperReaderBroker;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

const MAX_BYTES: usize = 16 * 1024 * 1024;
const PENDING: Duration = Duration::from_secs(8);
const ACTIVE: Duration = Duration::from_secs(20 * 60);

/// The main app creates this from its *verified*, mounted local Reader only.
/// Its implementation holds the exact fixed grant and an owner/view revocation
/// signal. It may not look up a grant or an owner supplied by the webview.
/// read_saved_pdf is the bounded V2 fixed-grant transport; it must check its
/// own current owner as well as this cancellation callback before returning.
pub(crate) trait VerifiedPaperView: Send + Sync + 'static {
    fn current(&self) -> bool;
    fn read_saved_pdf(&self, ready: &dyn Fn() -> bool) -> Option<Arc<[u8]>>;
}

struct View {
    ticket: String,
    authority: Arc<dyn VerifiedPaperView>,
}

struct Lease {
    id: String,
    until: Instant,
    pdf: Option<Arc<[u8]>>,
    started: bool,
}

#[derive(Default)]
struct State {
    serial: u64,
    view: Option<View>,
    lease: Option<Lease>,
}

pub(crate) type Retire = Arc<dyn Fn(&str) + Send + Sync>;

pub(crate) struct VerifiedPaperReaderBroker {
    state: Mutex<State>,
    // Supplied by the native app's approved entropy source, never by the UI.
    nonce: fn() -> Option<String>,
    now: fn() -> Instant,
    // The native integration supplies a weak PaperSpeech::retire_lease hook.
    retire: OnceLock<Retire>,
}

impl VerifiedPaperReaderBroker {
    pub(crate) fn new(nonce: fn() -> Option<String>) -> Self {
        Self { state: Mutex::new(State::default()), nonce, now: Instant::now, retire: OnceLock::new() }
    }

    pub(crate) fn connect_retirement(&self, hook: Retire) -> bool {
        self.retire.set(hook).is_ok()
    }

    fn id(&self, state: &mut State, nonce: &str) -> Option<String> {
        if !(22..=80).contains(&nonce.len()) || !nonce.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_') {
            return None;
        }
        state.serial = state.serial.checked_add(1)?;
        Some(format!("{}-{nonce}", state.serial))
    }

    fn retire(&self, gone: Option<Lease>) {
        if let (Some(lease), Some(hook)) = (gone, self.retire.get()) {
            hook(&lease.id);
        }
    }

    // Called by the trusted main broker on mount of an admitted fixed PDF.
    // No file read occurs here. A replacement retires only the old lease.
    pub(crate) fn publish(&self, authority: Arc<dyn VerifiedPaperView>) -> Option<String> {
        self.retire.get()?;
        if !authority.current() { return None; }
        let nonce = (self.nonce)()?;
        let (ticket, gone, old_view) = {
            let mut s = self.state.lock().ok()?;
            let ticket = self.id(&mut s, &nonce)?;
            let gone = s.lease.take();
            let old_view = s.view.replace(View { ticket: ticket.clone(), authority });
            (ticket, gone, old_view)
        };
        self.retire(gone);
        drop(old_view);
        Some(ticket)
    }

    // Only a known mounted view can reserve. The reservation, including a lost
    // register response, expires until the first native open claims its bytes.
    // Run this method on the existing blocking worker, never the UI thread.
    pub(crate) fn register(&self, ticket: &str) -> Option<String> {
        self.expire();
        let nonce = (self.nonce)()?;
        let (id, authority) = {
            let mut s = self.state.lock().ok()?;
            if s.lease.is_some() { return None; }
            let authority = Arc::clone(&s.view.as_ref().filter(|v| v.ticket == ticket)?.authority);
            let id = self.id(&mut s, &nonce)?;
            s.lease = Some(Lease { id: id.clone(), until: (self.now)() + PENDING, pdf: None, started: false });
            (id, authority)
        };
        let current = || self.is_live(&id);
        let pdf = if current() { authority.read_saved_pdf(&current) } else { None };
        let installed = (|| {
            let pdf = pdf.filter(|p| (5..=MAX_BYTES).contains(&p.len()) && p.starts_with(b"%PDF-"))?;
            if !current() { return None; }
            let mut s = self.state.lock().ok()?;
            let l = s.lease.as_mut().filter(|l| l.id == id && l.until > (self.now)())?;
            l.pdf = Some(pdf);
            // Give the caller a bounded window after the read as well.
            l.until = (self.now)() + PENDING;
            Some(())
        })().is_some();
        if installed && self.is_live(&id) {
            return Some(id);
        }
        self.revoke(&id);
        None
    }

    pub(crate) fn close_view(&self, ticket: &str) {
        let (gone, old_view) = {
            let Ok(mut s) = self.state.lock() else { return; };
            if !s.view.as_ref().is_some_and(|v| v.ticket == ticket) { return; }
            (s.lease.take(), s.view.take())
        };
        self.retire(gone);
        drop(old_view);
    }

    /// Native main-window navigation/close/hide invalidates every prior
    /// Reader view, including a pending open with no returned job ID.
    pub(crate) fn close_current_main_view(&self) {
        let (gone, old_view) = {
            let Ok(mut s) = self.state.lock() else { return; };
            (s.lease.take(), s.view.take())
        };
        self.retire(gone);
        drop(old_view);
    }

    // Natural end or Stop retires this play, not the mounted view's ticket.
    pub(crate) fn revoke(&self, lease: &str) {
        let gone = {
            let Ok(mut s) = self.state.lock() else { return; };
            if !s.lease.as_ref().is_some_and(|l| l.id == lease) { return; }
            s.lease.take()
        };
        self.retire(gone);
    }

    // The owned main lifecycle's existing time source also calls this when
    // idle. Calling it from the next registration releases a lost reply slot.
    pub(crate) fn expire(&self) {
        let gone = {
            let Ok(mut s) = self.state.lock() else { return; };
            if !s.lease.as_ref().is_some_and(|l| l.until <= (self.now)()) { return; }
            s.lease.take()
        };
        self.retire(gone);
    }
}

impl PaperReaderBroker for VerifiedPaperReaderBroker {
    fn is_live(&self, lease: &str) -> bool {
        let authority = (|| {
            let s = self.state.lock().ok()?;
            s.lease.as_ref().filter(|l| l.id == lease && l.until > (self.now)())?;
            Some(Arc::clone(&s.view.as_ref()?.authority))
        })();
        // No callback, IO, process, or native worker lock under the state lock.
        if !authority.is_some_and(|view| view.current()) { return false; }
        self.state.lock().ok().is_some_and(|s|
            s.lease.as_ref().is_some_and(|l| l.id == lease && l.until > (self.now)()))
    }

    fn pinned_pdf(&self, lease: &str) -> Option<Arc<[u8]>> {
        if !self.is_live(lease) { return None; }
        let pdf = {
            let mut s = self.state.lock().ok()?;
            let l = s.lease.as_mut().filter(|l| l.id == lease && l.until > (self.now)())?;
            let pdf = Arc::clone(l.pdf.as_ref()?);
            if !l.started {
                l.started = true;
                l.until = (self.now)() + ACTIVE;
            }
            pdf
        };
        self.is_live(lease).then_some(pdf)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};

    static SECONDS: AtomicU64 = AtomicU64::new(0);
    static EPOCH: OnceLock<Instant> = OnceLock::new();
    fn clock() -> Instant {
        *EPOCH.get_or_init(Instant::now) + Duration::from_secs(SECONDS.load(Ordering::Acquire))
    }
    fn nonce() -> Option<String> { Some("fixture_nonce_only_for_test".to_owned()) }

    #[derive(Default)]
    struct ViewProof {
        alive: AtomicBool,
        reads: AtomicU64,
        loses_owner_in_read: AtomicBool,
    }
    impl VerifiedPaperView for ViewProof {
        fn current(&self) -> bool { self.alive.load(Ordering::Acquire) }
        fn read_saved_pdf(&self, ready: &dyn Fn() -> bool) -> Option<Arc<[u8]>> {
            if !ready() { return None; }
            self.reads.fetch_add(1, Ordering::AcqRel);
            if self.loses_owner_in_read.load(Ordering::Acquire) {
                self.alive.store(false, Ordering::Release);
            }
            ready().then(|| Arc::<[u8]>::from(&b"%PDF-fixture"[..]))
        }
    }
    fn proof() -> Arc<ViewProof> {
        let view = Arc::new(ViewProof::default());
        view.alive.store(true, Ordering::Release);
        view
    }

    #[test]
    fn same_view_replay_pending_reply_timeout_and_stale_owner_are_bounded() {
        let mut raw = VerifiedPaperReaderBroker::new(nonce);
        raw.now = clock;
        let broker = Arc::new(raw);
        let stats = Arc::new(Mutex::new(Vec::new()));
        let weak = Arc::downgrade(&broker);
        let log = Arc::clone(&stats);
        assert!(broker.connect_retirement(Arc::new(move |id| {
            // Would deadlock if the broker called a worker hook under its lock.
            assert!(!weak.upgrade().unwrap().is_live(id));
            log.lock().unwrap().push(id.to_owned());
        })));
        let owner = proof();
        let ticket = broker.publish(owner.clone()).unwrap();
        assert_eq!(owner.reads.load(Ordering::Acquire), 0);
        assert!(broker.register("unauthenticated").is_none());
        assert_eq!(owner.reads.load(Ordering::Acquire), 0);
        let one = broker.register(&ticket).unwrap();
        assert!(broker.register(&ticket).is_none());
        let bytes = broker.pinned_pdf(&one).unwrap();
        assert_eq!(bytes.as_ref(), b"%PDF-fixture");
        broker.revoke(&one);
        assert!(broker.pinned_pdf(&one).is_none());
        let lost = broker.register(&ticket).unwrap();
        assert_ne!(lost, one);
        assert!(broker.register(&ticket).is_none());
        SECONDS.fetch_add(8, Ordering::AcqRel);
        let replay = broker.register(&ticket).unwrap();
        assert_ne!(replay, lost);
        assert!(!broker.is_live(&lost));
        assert_eq!(stats.lock().unwrap().as_slice(), &[one, lost]);
        broker.close_view(&ticket);
        assert!(!broker.is_live(&replay));
        assert!(broker.register(&ticket).is_none());

        let old_owner = proof();
        old_owner.loses_owner_in_read.store(true, Ordering::Release);
        let old_ticket = broker.publish(old_owner.clone()).unwrap();
        assert!(broker.register(&old_ticket).is_none());
        assert_eq!(old_owner.reads.load(Ordering::Acquire), 1);
        let new_owner = proof();
        let new_ticket = broker.publish(new_owner).unwrap();
        assert_ne!(new_ticket, old_ticket);
        broker.close_view(&old_ticket);
        let new_lease = broker.register(&new_ticket).unwrap();
        broker.close_current_main_view();
        assert!(!broker.is_live(&new_lease));
        assert!(broker.register(&new_ticket).is_none());
    }
}
