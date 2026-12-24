//! Private, app-owned AF_UNIX socketpair, never a listener or a web route.
use std::io::{self, Read, Write};
use std::os::fd::OwnedFd;
use std::os::unix::net::UnixStream;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::paper_reader_broker::{VerifiedPaperReaderBroker, VerifiedPaperView};
use crate::paper_speech::PaperReaderBroker;

const HEADER_MAX: usize = 2048;
const PDF_MAX: usize = 16 * 1024 * 1024;
const LIMIT: Duration = Duration::from_secs(8);

/// The main window exclusively owns the epoch. A response started before
/// native window reload/hide/close cannot publish after that transition.
pub(crate) struct NativePaperIngress {
    epoch: Mutex<u64>,
    broker: Arc<VerifiedPaperReaderBroker>,
}
impl NativePaperIngress {
    pub(crate) fn new(broker: Arc<VerifiedPaperReaderBroker>) -> Self {
        Self { epoch: Mutex::new(1), broker }
    }
    pub(crate) fn invalidate(&self) {
        if let Ok(mut seq) = self.epoch.lock() {
            *seq = if *seq == 0 { 0 } else { seq.checked_add(1).unwrap_or(0) };
            self.broker.close_current_main_view();
        }
    }
    fn capture(&self, main: &dyn Fn() -> bool) -> Option<u64> {
        let start = *self.epoch.lock().ok()?;
        if start == 0 || !main() { return None; }
        (*self.epoch.lock().ok()? == start).then_some(start)
    }
    fn publish(&self, epoch: u64, proof: Arc<Pinned>, main: &dyn Fn() -> bool) -> Option<(String, String)> {
        if !main() { return None; }
        // Never query the native window while holding this lock: its delegate
        // may be synchronously invalidating the main on the UI thread.
        let guard = self.epoch.lock().ok()?;
        if *guard != epoch || epoch == 0 { return None; }
        let ticket = self.broker.publish(proof)?;
        match self.broker.register(&ticket) {
            Some(lease) => Some((ticket, lease)),
            None => { self.broker.close_view(&ticket); None }
        }
    }
}

struct Pinned {
    current: AtomicBool,
    pdf: Arc<[u8]>,
}
impl VerifiedPaperView for Pinned {
    fn current(&self) -> bool { self.current.load(Ordering::Acquire) }
    fn read_saved_pdf(&self, ready: &dyn Fn() -> bool) -> Option<Arc<[u8]>> {
        (self.current() && ready()).then(|| Arc::clone(&self.pdf))
    }
}
struct Active {
    source: String,
    native_ticket: String,
    lease: String,
    proof: Arc<Pinned>,
}
fn retire(ingress: &NativePaperIngress, active: Option<Active>) {
    if let Some(active) = active {
        active.proof.current.store(false, Ordering::Release);
        ingress.broker.close_view(&active.native_ticket);
    }
}
struct Pending {
    source: String,
    turn: String,
    epoch: u64,
    deadline: Instant,
}

fn timeout_error(err: &io::Error) -> bool {
    matches!(err.kind(), io::ErrorKind::Interrupted | io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock)
}

fn fill(stream: &mut UnixStream, data: &mut [u8], end: Instant) -> Option<()> {
    let mut received = 0;
    while received < data.len() && Instant::now() < end {
        match stream.read(&mut data[received..]) {
            Ok(0) => return None,
            Ok(n) => received += n,
            Err(err) if timeout_error(&err) => {}
            Err(_) => return None,
        }
    }
    (received == data.len() && Instant::now() < end).then_some(())
}

/// Wait idle without starting a request deadline; once the first byte arrives
/// the full header and body share one absolute deadline.
fn request(stream: &mut UnixStream, mut idle: impl FnMut()) -> Option<(Value, Instant)> {
    stream.set_read_timeout(Some(Duration::from_secs(1))).ok()?;
    let mut len = [0; 4];
    loop {
        match stream.read(&mut len[..1]) {
            Ok(1) => break,
            Err(err) if timeout_error(&err) => idle(),
            _ => return None,
        }
    }
    stream.set_read_timeout(Some(Duration::from_millis(25))).ok()?;
    let end = Instant::now() + LIMIT;
    fill(stream, &mut len[1..], end)?;
    let len = u32::from_be_bytes(len) as usize;
    if !(1..=HEADER_MAX).contains(&len) { return None; }
    let mut raw = vec![0; len];
    fill(stream, &mut raw, end)?;
    let value = serde_json::from_slice(&raw).ok()?;
    Some((value, end))
}

fn reply(stream: &mut UnixStream, value: &Value) -> Option<()> {
    let data = serde_json::to_vec(value).ok()?;
    if data.is_empty() || data.len() > HEADER_MAX { return None; }
    stream.write_all(&(data.len() as u32).to_be_bytes()).ok()?;
    stream.write_all(&data).ok()
}

fn opaque(value: Option<&Value>) -> Option<&str> {
    let s = value?.as_str()?;
    ((1..=128).contains(&s.len())
        && s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))).then_some(s)
}

fn dispatch(
    stream: &mut UnixStream,
    ingress: &NativePaperIngress,
    main: &dyn Fn() -> bool,
    nonce: fn() -> Option<String>,
    pending: &mut Option<Pending>,
    active: &mut Option<Active>,
) -> Option<()> {
    let (value, end) = request(stream, || {
        if pending.as_ref().is_some_and(|p| Instant::now() >= p.deadline) {
            pending.take();
        }
        if active.as_ref().is_some_and(|a| !ingress.broker.is_live(&a.lease)) {
            retire(ingress, active.take());
        }
    })?;
    let msg = value.as_object()?;
    let kind = msg.get("kind")?.as_str()?;
    let response = match kind {
        "begin" if msg.len() == 2 => {
            let source = opaque(msg.get("ticket"))?;
            *pending = None;
            // Existing play cannot be replaced implicitly by another request.
            let current = active.as_ref().is_some_and(|a| ingress.broker.is_live(&a.lease));
            if current {
                json!({"kind":"denied"})
            } else {
                retire(ingress, active.take());
                match (ingress.capture(main), nonce()) {
                    (Some(epoch), Some(turn)) => {
                        *pending = Some(Pending {
                            source: source.to_owned(), turn: turn.clone(), epoch, deadline: end,
                        });
                        json!({"kind":"begun", "turn":turn})
                    }
                    _ => json!({"kind":"denied"}),
                }
            }
        }
        "pin" if msg.len() == 4 => {
            let source = opaque(msg.get("ticket"))?;
            let turn = opaque(msg.get("turn"))?;
            let size = usize::try_from(msg.get("size")?.as_u64()?).ok()?;
            // Wrong turn or oversized frame cannot be drained/reused safely.
            let p = pending.take().filter(|p| p.source == source && p.turn == turn)?;
            let end = end.min(p.deadline);
            if !(5..=PDF_MAX).contains(&size) || Instant::now() >= end { return None; }
            let mut pdf = vec![0; size];
            fill(stream, &mut pdf, end)?;
            if !pdf.starts_with(b"%PDF-") {
                json!({"kind":"denied"})
            } else {
                let proof = Arc::new(Pinned { current: AtomicBool::new(true), pdf: pdf.into() });
                match ingress.publish(p.epoch, Arc::clone(&proof), main) {
                    Some((native_ticket, lease)) => {
                        *active = Some(Active { source: p.source, native_ticket, lease: lease.clone(), proof });
                        json!({"kind":"pinned", "leaseId":lease})
                    }
                    None => json!({"kind":"denied"}),
                }
            }
        }
        "close" if msg.len() == 2 => {
            let source = opaque(msg.get("ticket"))?;
            if pending.as_ref().is_some_and(|p| p.source == source) { pending.take(); }
            if active.as_ref().is_some_and(|a| a.source == source) { retire(ingress, active.take()); }
            json!({"kind":"closed"})
        }
        "revoke" if msg.len() == 2 => {
            let lease = opaque(msg.get("leaseId"))?;
            if active.as_ref().is_some_and(|a| a.lease == lease) { retire(ingress, active.take()); }
            json!({"kind":"closed"})
        }
        _ => return None,
    };
    reply(stream, &response)
}

/// Called at most once for the exact newly spawned sidecar. The writer cannot
/// be discovered or reconnected; no local socket path, TCP listener, reusable
/// token, browser payload, or publicly reachable command exists. Long I/O is
/// on its own thread and never new app startup or window-event synchronous IO.
pub(crate) fn start_owned_backend_channel(
    ingress: Arc<NativePaperIngress>,
    main: impl Fn() -> bool + Send + 'static,
    nonce: fn() -> Option<String>,
) -> io::Result<Stdio> {
    let (mut native, child) = UnixStream::pair()?;
    native.set_read_timeout(Some(Duration::from_millis(25)))?;
    native.set_write_timeout(Some(Duration::from_millis(250)))?;
    std::thread::Builder::new().name("paper-reader-private".to_owned()).spawn(move || {
        let mut pending = None;
        let mut active = None;
        while dispatch(&mut native, &ingress, &main, nonce, &mut pending, &mut active).is_some() {}
        retire(&ingress, active);
    })?;
    Ok(Stdio::from(OwnedFd::from(child)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture_nonce() -> Option<String> {
        Some("fixture_only_opaque_nonce_0123456789".to_owned())
    }

    fn send(peer: &mut UnixStream, head: Value, body: &[u8]) -> Value {
        reply(peer, &head).unwrap();
        peer.write_all(body).unwrap();
        // The peer can close after its final ACK. Read the buffered reply
        // without reconfiguring socket options on a disconnected AF_UNIX fd.
        let mut len = [0; 4];
        peer.read_exact(&mut len).expect("private reply length");
        let len = u32::from_be_bytes(len) as usize;
        assert!((1..=HEADER_MAX).contains(&len));
        let mut payload = vec![0; len];
        peer.read_exact(&mut payload).expect("private reply frame");
        serde_json::from_slice(&payload).expect("private reply JSON")
    }

    #[test]
    fn paper_private_pair_rejects_pre_navigation_pin_and_revokes_only_its_own_lease() {
        let broker = Arc::new(VerifiedPaperReaderBroker::new(fixture_nonce));
        assert!(broker.connect_retirement(Arc::new(|_| {})));
        let ingress = Arc::new(NativePaperIngress::new(broker.clone()));
        let child_ingress = ingress.clone();
        let (mut native, mut child) = UnixStream::pair().unwrap();
        child.set_read_timeout(Some(Duration::from_millis(100))).unwrap();
        native.set_read_timeout(Some(Duration::from_millis(100))).unwrap();
        let worker = std::thread::spawn(move || {
            let mut pending = None;
            let mut active = None;
            for _ in 0..6 {
                dispatch(&mut native, &child_ingress, &|| true, fixture_nonce, &mut pending, &mut active).unwrap();
            }
            retire(&child_ingress, active);
        });
        let old = send(&mut child, json!({"kind":"begin","ticket":"previous"}), b"");
        assert_eq!(old["kind"], "begun");
        ingress.invalidate();
        let pdf = b"%PDF-fixture";
        assert_eq!(send(&mut child, json!({"kind":"pin","ticket":"previous","turn":old["turn"],"size":pdf.len()}), pdf)["kind"], "denied");

        let fresh = send(&mut child, json!({"kind":"begin","ticket":"current"}), b"");
        let pinned = send(&mut child, json!({"kind":"pin","ticket":"current","turn":fresh["turn"],"size":pdf.len()}), pdf);
        assert_eq!(pinned["kind"], "pinned");
        let lease = pinned["leaseId"].as_str().unwrap();
        use crate::paper_speech::PaperReaderBroker;
        assert_eq!(broker.pinned_pdf(lease).as_deref(), Some(&pdf[..]));
        assert_eq!(send(&mut child, json!({"kind":"revoke","leaseId":"other_lease"}), b"")["kind"], "closed");
        assert!(broker.is_live(lease));
        assert_eq!(send(&mut child, json!({"kind":"revoke","leaseId":lease}), b"")["kind"], "closed");
        assert!(!broker.is_live(lease));
        worker.join().unwrap();
    }

    #[test]
    #[ignore = "explicit isolated Python bridge fixture; set ORRERY_PAPER_TEST_PYTHON"]
    fn paper_private_pair_cross_language_python_controls_rust_lease() {
        use std::path::{Path, PathBuf};
        use std::process::{Child, Command};
        const PDF: &[u8] = b"%PDF-transport-fixture\x00\xff\n";
        const PYTHON: &str = r#"
import asyncio
from pathlib import Path
import os
import socket
import sys

bridge = Path(sys.argv[1]).resolve(strict=True)
sys.path.insert(0, str(bridge))
import paper_private_control as private
assert Path(private.__file__).resolve() == bridge / 'paper_private_control.py'
assert Path(sys.modules['conversation_preview'].__file__).resolve() == bridge / 'conversation_preview.py'

class VerifiedFixture:
    reads = 0
    def current(self):
        return True
    def matches_preview_media(self, token, grant):
        return True
    async def verify_owner(self):
        pass
    async def read_saved_pdf(self):
        self.reads += 1
        if self.reads == 2:
            # Rust already acknowledged begin; this is strictly before pin.
            await exchange(b'I')
        return b'%PDF-transport-fixture\x00\xff\n'

async def exchange(message):
    loop = asyncio.get_running_loop()
    await asyncio.wait_for(loop.sock_sendall(sync, message), 4)
    assert await asyncio.wait_for(loop.sock_recv(sync, 1), 4) == b'G'

async def main():
    control = private.PaperPrivateControl()
    await control.attach()
    assert control.enabled
    source = VerifiedFixture()
    owner = object()
    ticket = control.publish(owner, source)
    control.media_witness('media', None)()  # The frame showed the PDF.
    try:
        await control.register(object(), ticket)
    except private.PreviewUnavailable:
        pass
    else:
        raise AssertionError('foreign synthetic owner was admitted')
    assert source.reads == 0
    try:
        first = await control.register(owner, ticket)
        assert source.reads == 1
        lease = first.encode('ascii')
        assert 1 <= len(lease) <= 128
        await exchange(b'P' + bytes([len(lease)]) + lease)
        await control.revoke(owner, first)
        try:
            await control.register(owner, ticket)
        except private.PreviewUnavailable:
            pass
        else:
            raise AssertionError('old native epoch returned a lease')
        assert source.reads == 2
        await control.close(owner, ticket)
        await asyncio.wait_for(asyncio.get_running_loop().sock_sendall(sync, b'D'), 4)
    finally:
        control.drop()

with socket.socket(fileno=os.dup(1)) as sync:
    sync.setblocking(False)
    asyncio.run(main())
"#;

        struct PythonChild(Child);
        impl Drop for PythonChild {
            fn drop(&mut self) {
                let _ = self.0.kill();
                let _ = self.0.wait();
            }
        }
        fn byte(sync: &mut UnixStream) -> u8 {
            let mut value = [0];
            sync.read_exact(&mut value).expect("Python fixture synchronization");
            value[0]
        }

        let python = PathBuf::from(std::env::var_os("ORRERY_PAPER_TEST_PYTHON")
            .expect("set ORRERY_PAPER_TEST_PYTHON to an existing isolated Python interpreter"));
        assert!(python.is_absolute() && python.is_file(), "existing absolute Python path required");
        let bridge = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().parent().unwrap().join("bridge");
        assert!(bridge.join("paper_private_control.py").is_file(), "apply the exact Python control to the test checkout");

        let broker = Arc::new(VerifiedPaperReaderBroker::new(fixture_nonce));
        let retired = Arc::new(Mutex::new(Vec::<String>::new()));
        let log = Arc::clone(&retired);
        assert!(broker.connect_retirement(Arc::new(move |lease| log.lock().unwrap().push(lease.to_owned()))));
        let ingress = Arc::new(NativePaperIngress::new(Arc::clone(&broker)));
        let fd = start_owned_backend_channel(Arc::clone(&ingress), || true, fixture_nonce).unwrap();
        let (mut sync, child_sync) = UnixStream::pair().unwrap();
        sync.set_read_timeout(Some(Duration::from_secs(4))).unwrap();
        sync.set_write_timeout(Some(Duration::from_secs(4))).unwrap();
        let synthetic_home = bridge.join("__paper_transport_fixture_no_home__");
        assert!(!synthetic_home.exists());
        let mut python = PythonChild(Command::new(python)
            .args(["-I", "-B", "-c", PYTHON]).arg(&bridge)
            .env_clear()
            .env("HOME", synthetic_home)
            .env("ORRERY_PAPER_PRIVATE_STDIN", "1")
            .stdin(fd)
            .stdout(Stdio::from(OwnedFd::from(child_sync)))
            .spawn().expect("launch only this synthetic Python child"));

        assert_eq!(byte(&mut sync), b'P');
        let len = usize::from(byte(&mut sync));
        assert!((1..=128).contains(&len));
        let mut lease = vec![0; len];
        sync.read_exact(&mut lease).unwrap();
        let lease = String::from_utf8(lease).unwrap();
        assert!(broker.is_live(&lease));
        assert_eq!(broker.pinned_pdf(&lease).as_deref(), Some(PDF));
        sync.write_all(b"G").unwrap();

        assert_eq!(byte(&mut sync), b'I');
        assert!(!broker.is_live(&lease));
        assert_eq!(retired.lock().unwrap().as_slice(), &[lease]);
        ingress.invalidate();
        sync.write_all(b"G").unwrap();
        assert_eq!(byte(&mut sync), b'D');

        let deadline = Instant::now() + Duration::from_secs(4);
        loop {
            if let Some(status) = python.0.try_wait().unwrap() {
                assert!(status.success());
                break;
            }
            assert!(Instant::now() < deadline, "Python fixture failed to exit");
            std::thread::sleep(Duration::from_millis(10));
        }
    }
}
