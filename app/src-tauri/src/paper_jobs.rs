//! App-private, one-job paper speech state. No Tauri commands, file opens,
//! capabilities, WebView values, audio route, or persistence in this module.
use crate::paper_process::{self, Error as WorkerError, PdfPage, SpeechClip};
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

/// Clips of one job that may be synthesized at once. One voice helper is a single
/// busy core, 6 to 10 times faster than speech. Measured on ten cores: three at
/// once make 14x, four make 18x, enough to stay ahead of 16x playback.
const PARALLEL: usize = 4;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct JobId(u64);

impl JobId {
    pub(crate) fn to_wire(self) -> String {
        self.0.to_string()
    }

    pub(crate) fn from_wire(wire: &str) -> Option<Self> {
        if wire.is_empty() || wire.len() > 20 || wire.starts_with('0')
            || !wire.bytes().all(|c| c.is_ascii_digit())
        {
            return None;
        }
        wire.parse::<u64>().ok().map(Self)
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Error {
    Busy,
    Stale,
    OutOfOrder,
    End,
    UnsupportedLanguage,
    UnverifiedLayout,
    Unavailable,
    Worker(WorkerError),
}

/// A place selected on the page. `text` is what the reader saw there: another
/// saved version of the PDF must not start at an unrelated sentence.
pub(crate) struct Start {
    pub(crate) at: u32,
    pub(crate) text: String,
}

fn begins_with(page: &str, seen: &str) -> bool {
    let mut page = page.chars().filter(|c| !c.is_whitespace() && !c.is_control());
    seen.chars().filter(|c| !c.is_whitespace() && !c.is_control()).all(|c| page.next() == Some(c))
}

// Intentionally no Debug on the result carrying PCM or any state storing text.
pub(crate) struct Ready {
    pub(crate) count: usize,
    pub(crate) page_count: u32,
    /// Some passages have no Japanese and are not read by this voice.
    pub(crate) skipped: bool,
}

pub(crate) struct Clip {
    pub(crate) index: usize, // one-based
    pub(crate) count: usize,
    pub(crate) wav: Vec<u8>,
    /// The page characters that this clip reads; see `SpeechClip`.
    pub(crate) spans: Vec<[u32; 2]>,
}

struct Active<K> {
    scope: K,
    id: JobId,
    cancel: Arc<AtomicBool>,
    /// Workers not yet finished. The slot is not freed before this is zero.
    running: usize,
    count: usize,
    next: usize,
    clips: VecDeque<SpeechClip>,
}

struct State<K> {
    last: u64,
    active: Option<Active<K>>,
    /// The last job that reached its end, not one that was stopped or failed.
    ended: u64,
}

/// K is the authenticated, app-owned window/document scope, not an IPC argument.
/// The adapter must retire the old scope on navigation, owner change, or Stop,
/// and confirm the same scope and job after joining before exposing any result.
pub(crate) struct PaperJobs<K> {
    inner: Arc<Mutex<State<K>>>,
}

impl<K> Default for PaperJobs<K> {
    fn default() -> Self {
        Self { inner: Arc::new(Mutex::new(State { last: 0, active: None, ended: 0 })) }
    }
}

impl<K> Drop for PaperJobs<K> {
    fn drop(&mut self) {
        let mut state = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(active) = state.active.as_mut() {
            active.cancel.store(true, Ordering::Release);
            active.clips.clear();
        }
    }
}

fn lock<K>(inner: &Mutex<State<K>>) -> Result<MutexGuard<'_, State<K>>, Error> {
    inner.lock().map_err(|_| Error::Unavailable)
}

impl<K: Eq> PaperJobs<K> {
    /// Reserve before dispatching to a blocking thread. The caller has already
    /// authorized/bounded these bytes and selected this explicit physical page.
    #[cfg(test)]
    pub(crate) fn open(&self, scope: K, pdf: Vec<u8>, page: u32) -> Result<Open<K>, Error> {
        self.open_pinned(scope, pdf.into(), page, None)
    }

    pub(crate) fn open_pinned(
        &self, scope: K, pdf: Arc<[u8]>, page: u32, start: Option<Start>,
    ) -> Result<Open<K>, Error> {
        let mut state = lock(&self.inner)?;
        if state.active.is_some() {
            return Err(Error::Busy);
        }
        state.last = state.last.checked_add(1).ok_or(Error::Unavailable)?;
        let id = JobId(state.last);
        let cancel = Arc::new(AtomicBool::new(false));
        state.active = Some(Active {
            scope, id, cancel: Arc::clone(&cancel), running: 1,
            count: 0, next: 1, clips: VecDeque::new(),
        });
        Ok(Open { turn: Turn::new(&self.inner, id, cancel), pdf, page, start })
    }

    pub(crate) fn pull(&self, scope: &K, id: JobId, index: usize) -> Result<Pull<K>, Error> {
        let mut state = lock(&self.inner)?;
        let active = state.active.as_mut().filter(|a| {
            a.id == id && &a.scope == scope && !a.cancel.load(Ordering::Acquire)
        }).ok_or(Error::Stale)?;
        if active.running >= PARALLEL {
            return Err(Error::Busy);
        }
        if index != active.next {
            return Err(Error::OutOfOrder);
        }
        // The end is not known while the page is being read, and is not reported
        // while a clip is still being made: that would stop its worker.
        if active.clips.is_empty() && active.running > 0 {
            return Err(Error::Busy);
        }
        let clip = active.clips.pop_front().ok_or(Error::End)?;
        active.next += 1;
        active.running += 1;
        Ok(Pull {
            turn: Turn::new(&self.inner, id, Arc::clone(&active.cancel)),
            index, count: active.count, clip,
        })
    }

    /// Adapter hand-off: its zero-based next(index) may run ahead of playback.
    /// None is wire "done" only after releasing this exact owner's job.
    pub(crate) fn pull_for_playback(
        &self, scope: &K, id: JobId, index: usize,
    ) -> Result<Option<Pull<K>>, Error> {
        let index = index.checked_add(1).ok_or(Error::OutOfOrder)?;
        match self.pull(scope, id, index) {
            Ok(clip) => Ok(Some(clip)),
            Err(Error::End) => {
                self.revoke(scope, id)?;
                lock(&self.inner)?.ended = id.0;
                Ok(None)
            }
            Err(error) => Err(error),
        }
    }

    /// Signal synchronously before awaiting the workers. A revoked job keeps the
    /// slot until every owned subprocess has stopped and been reaped.
    pub(crate) fn revoke(&self, scope: &K, id: JobId) -> Result<(), Error> {
        self.revoke_where(|active| active.id == id && &active.scope == scope)
    }

    /// Trusted Reader invalidation can arrive before open returns a job ID.
    pub(crate) fn revoke_scope(&self, scope: &K) -> Result<(), Error> {
        self.revoke_where(|active| &active.scope == scope)
    }

    fn revoke_where(&self, matches: impl FnOnce(&Active<K>) -> bool) -> Result<(), Error> {
        let mut state = lock(&self.inner)?;
        let active = state.active.as_mut().filter(|active| matches(active)).ok_or(Error::Stale)?;
        active.cancel.store(true, Ordering::Release);
        active.clips.clear();
        if active.running == 0 {
            state.active = None;
        }
        Ok(())
    }

    /// Whether a finished clip may still be handed over. "done" for a later call
    /// can free the job just before the reply for its last clip leaves.
    pub(crate) fn may_deliver(&self, scope: &K, id: JobId) -> bool {
        self.is_current(scope, id) || lock(&self.inner).ok().is_some_and(|state| state.ended == id.0)
    }

    /// An adapter-side recheck, not a substitute for current WebView authority
    /// or the receiver-side action-generation check before playing the bytes.
    pub(crate) fn is_current(&self, scope: &K, id: JobId) -> bool {
        lock(&self.inner).ok().is_some_and(|state| {
            state.active.as_ref().is_some_and(|a| {
                a.id == id && &a.scope == scope && !a.cancel.load(Ordering::Acquire)
            })
        })
    }
}

struct Turn<K> {
    inner: Arc<Mutex<State<K>>>,
    id: JobId,
    cancel: Arc<AtomicBool>,
    done: bool,
}

impl<K> Turn<K> {
    fn new(inner: &Arc<Mutex<State<K>>>, id: JobId, cancel: Arc<AtomicBool>) -> Self {
        Self { inner: Arc::clone(inner), id, cancel, done: false }
    }

    fn stopped(&self) -> bool {
        self.cancel.load(Ordering::Acquire)
    }

    fn finish<R>(mut self, apply: impl FnOnce(&mut Active<K>) -> Result<R, Error>) -> Result<R, Error> {
        let mut state = lock(&self.inner)?;
        let active = state.active.as_mut().filter(|a| a.id == self.id && a.running > 0).ok_or(Error::Stale)?;
        let result = if self.stopped() { Err(Error::Stale) } else { apply(active) };
        active.running -= 1;
        if result.is_err() {
            // One failure ends the job, and with it the other workers.
            self.cancel.store(true, Ordering::Release);
            active.clips.clear();
            if active.running == 0 {
                state.active = None;
            }
        }
        self.done = true;
        result
    }
}

impl<K> Drop for Turn<K> {
    fn drop(&mut self) {
        if self.done {
            return;
        }
        // Each ticket is exclusively owned by one synchronous worker call.
        // Drop cannot free a live child: the runner unwinds its child first.
        self.cancel.store(true, Ordering::Release);
        let mut state = self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(active) = state.active.as_mut().filter(|a| a.id == self.id && a.running > 0) {
            active.running -= 1;
            active.clips.clear();
            if active.running == 0 {
                state.active = None;
            }
        }
    }
}

fn chibi_supported(text: &str) -> bool {
    // A positive script check, not language detection. Match the helper's
    // accepted normalized kana/ideograph ranges for ordinary text. Allow only
    // halfwidth kana known to normalize into those ranges (not standalone marks).
    // Unknown compatibility forms conservatively do not prove playability.
    text.chars().any(|c| matches!(c,
        '\u{3041}'..='\u{3096}' | '\u{30a1}'..='\u{30fa}' | '\u{3400}'..='\u{9fff}'
        | '\u{ff66}'..='\u{ff6f}' | '\u{ff71}'..='\u{ff9d}'))
}

pub(crate) struct Open<K> {
    turn: Turn<K>,
    pdf: Arc<[u8]>,
    page: u32,
    start: Option<Start>,
}

impl<K> Open<K> {
    pub(crate) fn id(&self) -> JobId {
        self.turn.id
    }

    pub(crate) fn run(self) -> Result<Ready, Error> {
        self.run_with(paper_process::extract_page)
    }

    fn run_with(
        self, extract: impl FnOnce(&[u8], u32, Option<u32>, &AtomicBool) -> Result<PdfPage, WorkerError>,
    ) -> Result<Ready, Error> {
        let Self { turn, pdf, page, start } = self;
        if turn.stopped() {
            return Err(Error::Stale);
        }
        let extracted = extract(&pdf, page, start.as_ref().map(|s| s.at), &turn.cancel);
        drop(pdf);
        let plan = (|| {
            let extracted = extracted.map_err(Error::Worker)?;
            if matches!(extracted.layout, paper_process::PageLayout::SourceOrder(_)) {
                return Err(Error::UnverifiedLayout);
            }
            if start.is_some_and(|s| !begins_with(&extracted.text, &s.text)) {
                return Err(Error::Stale);
            }
            let mut clips = paper_process::speech_clips(&extracted).map_err(Error::Worker)?;
            let all = clips.len();
            // An English abstract or reference must not silence the rest of the page.
            clips.retain(|clip| chibi_supported(&clip.text));
            if clips.is_empty() {
                return Err(Error::UnsupportedLanguage);
            }
            let skipped = clips.len() < all;
            Ok((clips, extracted.page_count, skipped))
        })();
        turn.finish(|active| {
            let (clips, page_count, skipped) = plan?;
            active.count = clips.len();
            active.clips = clips.into();
            Ok(Ready { count: active.count, page_count, skipped })
        })
    }
}

pub(crate) struct Pull<K> {
    turn: Turn<K>,
    index: usize,
    count: usize,
    clip: SpeechClip,
}

impl<K> Pull<K> {
    pub(crate) fn run(self) -> Result<Clip, Error> {
        self.run_with(|text, cancelled| paper_process::synthesize_around(text, cancelled, &paper_process::synthesize))
    }

    fn run_with(
        self, synthesize: impl FnOnce(&str, &AtomicBool) -> Result<Vec<u8>, WorkerError>,
    ) -> Result<Clip, Error> {
        let Self { turn, index, count, clip: SpeechClip { text, spans } } = self;
        if turn.stopped() {
            return Err(Error::Stale);
        }
        let output = synthesize(&text, &turn.cancel);
        drop(text);
        turn.finish(|_| {
            let wav = output.map_err(Error::Worker)?;
            Ok(Clip { index, count, wav, spans })
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::paper_process::{PageLayout, PdfWarning};
    use std::sync::mpsc::sync_channel;
    use std::time::Duration;

    fn doc(text: &str, layout: PageLayout) -> PdfPage {
        let mut next = 0..;
        let places = text.chars().flat_map(|c| {
            let place = if c.is_whitespace() { None } else { next.next() };
            std::iter::repeat_n(place, c.len_utf8())
        }).collect();
        PdfPage { page: 2, page_count: 2, text: text.to_owned(), layout, places }
    }

    fn prepared(store: &PaperJobs<u8>) -> JobId {
        let opening = store.open(1, b"%PDF-fixture".to_vec(), 2).ok().unwrap();
        let id = opening.id();
        let ready = opening.run_with(|bytes, page, _, flag| {
            assert_eq!(bytes, b"%PDF-fixture");
            assert_eq!(page, 2);
            assert!(!flag.load(Ordering::Acquire));
            Ok(doc("第一段。Figure 2.\n\n第二段。", PageLayout::OneColumn))
        }).ok().unwrap();
        assert_eq!(ready.count, 2);
        id
    }

    #[test]
    fn extracts_once_and_rejects_foreign_stale_duplicate_or_out_of_order_pulls() {
        let store = PaperJobs::default();
        let id = prepared(&store);
        assert_eq!(store.pull(&2, id, 1).err(), Some(Error::Stale));
        assert_eq!(store.revoke(&2, id), Err(Error::Stale));
        assert_eq!(store.pull(&1, id, 2).err(), Some(Error::OutOfOrder));
        let first = store.pull(&1, id, 1).ok().unwrap();
        assert_eq!(store.pull(&1, id, 1).err(), Some(Error::OutOfOrder));
        assert_eq!(store.open(2, vec![], 1).err(), Some(Error::Busy));
        let results = first.run_with(|clip, _| {
            assert_eq!(clip, "第一段。Figure 2.");
            Ok(vec![1])
        }).ok().unwrap();
        assert_eq!((results.index, results.count, results.wav), (1, 2, vec![1]));
        assert_eq!(results.spans, [[0, 12]]);
        assert_eq!(store.pull(&1, id, 1).err(), Some(Error::OutOfOrder));
        let results = store.pull(&1, id, 2).ok().unwrap().run_with(|clip, _| {
            assert_eq!(clip, "第二段。");
            Ok(vec![2])
        }).ok().unwrap();
        assert_eq!((results.index, results.count, results.wav), (2, 2, vec![2]));
        assert_eq!(results.spans, [[12, 16]]);
        assert!(store.is_current(&1, id)); // the final clip can still be playing
        assert_eq!(store.pull(&1, id, 3).err(), Some(Error::End));
        assert_eq!(store.revoke(&1, id), Ok(()));
        let newer = prepared(&store);
        assert_ne!(id, newer);
        assert_eq!(store.pull(&1, id, 1).err(), Some(Error::Stale));
    }

    /// An open job of five short clips.
    fn five(store: &PaperJobs<u8>) -> JobId {
        let opening = store.open(1, vec![], 2).ok().unwrap();
        let id = opening.id();
        assert_eq!(store.pull(&1, id, 1).err(), Some(Error::Busy)); // still reading the page
        let ready = opening.run_with(|_, _, _, _| {
            Ok(doc("一。\n\n二。\n\n三。\n\n四。\n\n五。", PageLayout::OneColumn))
        }).ok().unwrap();
        assert_eq!(ready.count, 5);
        id
    }

    #[test]
    fn a_few_clips_are_made_at_once_and_the_end_waits_for_all_of_them() {
        let store = PaperJobs::default();
        let id = five(&store);
        let ahead: Vec<_> = (1..=PARALLEL).map(|i| store.pull(&1, id, i).ok().unwrap()).collect();
        assert_eq!(store.pull(&1, id, PARALLEL + 1).err(), Some(Error::Busy));
        for pull in ahead.into_iter().rev() {
            assert!(pull.run_with(|_, _| Ok(vec![1])).is_ok());
        }
        let fifth = store.pull(&1, id, 5).ok().unwrap();
        assert!(matches!(store.pull_for_playback(&1, id, 5), Err(Error::Busy)));
        assert_eq!(fifth.run_with(|_, _| Ok(vec![5])).ok().unwrap().index, 5);
        assert!(store.is_current(&1, id));
        assert!(matches!(store.pull_for_playback(&1, id, 5), Ok(None)));
        assert!(!store.is_current(&1, id));
        assert!(store.may_deliver(&1, id));
        let stopped = five(&store);
        assert_eq!(store.revoke(&1, stopped), Ok(()));
        assert!(!store.may_deliver(&1, stopped));
    }

    #[test]
    fn the_slot_is_held_until_every_worker_of_a_revoked_or_failed_job_has_ended() {
        let store = PaperJobs::default();
        for fail in [false, true] {
            let id = five(&store);
            let first = store.pull(&1, id, 1).ok().unwrap();
            let second = store.pull(&1, id, 2).ok().unwrap();
            let third = store.pull(&1, id, 3).ok().unwrap();
            if fail {
                let result = second.run_with(|_, _| Err(WorkerError::InvalidOutput));
                assert_eq!(result.err(), Some(Error::Worker(WorkerError::InvalidOutput)));
            } else {
                assert_eq!(store.revoke(&1, id), Ok(()));
                drop(second); // never dispatched
            }
            assert!(!store.is_current(&1, id));
            assert_eq!(store.pull(&1, id, 4).err(), Some(Error::Stale));
            assert_eq!(store.open(2, vec![], 1).err(), Some(Error::Busy));
            assert_eq!(first.run_with(|_, _| panic!("cancelled worker started")).err(), Some(Error::Stale));
            assert_eq!(store.open(2, vec![], 1).err(), Some(Error::Busy));
            drop(third);
            assert!(store.open(2, vec![], 1).is_ok());
        }
    }

    #[test]
    fn skips_english_passages_but_reports_them_and_refuses_a_page_with_no_japanese() {
        let store = PaperJobs::default();
        let opening = store.open(1, vec![], 2).ok().unwrap();
        let id = opening.id();
        let ready = opening.run_with(|_, _, _, _| {
            Ok(doc("日本語の本文。\n\nOnly an English caption.\n\n次の本文。", PageLayout::TwoColumn))
        }).ok().unwrap();
        assert_eq!((ready.count, ready.skipped), (2, true));
        assert_eq!(store.revoke(&1, id), Ok(()));
        let opening = store.open(1, vec![], 2).ok().unwrap();
        let id = opening.id();
        let result = opening.run_with(|_, _, _, _| Ok(doc("[1] A reference.", PageLayout::OneColumn)));
        assert_eq!(result.err(), Some(Error::UnsupportedLanguage));
        assert_eq!(store.pull(&1, id, 1).err(), Some(Error::Stale));
        let opening = store.open(1, vec![], 2).ok().unwrap();
        let result = opening.run_with(|_, _, _, _| {
            Ok(doc("表の内容。", PageLayout::SourceOrder(PdfWarning::UnverifiedLineGeometry)))
        });
        assert_eq!(result.err(), Some(Error::UnverifiedLayout));
        assert!(chibi_supported("ｶﾀｶﾅ"));
        assert!(!chibi_supported("ーｰ！？１２３"));
    }

    #[test]
    fn a_selected_start_must_still_be_the_text_the_reader_saw() {
        let store = PaperJobs::default();
        for (seen, works) in [("選んだ文", true), ("別の文", false)] {
            let start = Start { at: 7, text: seen.to_owned() };
            let opening = store.open_pinned(1, Arc::from(&b"%PDF-"[..]), 2, Some(start)).ok().unwrap();
            let id = opening.id();
            let result = opening.run_with(|_, _, at, _| {
                assert_eq!(at, Some(7));
                Ok(doc("選ん\nだ文から読む。", PageLayout::TwoColumn))
            });
            assert_eq!(result.err(), if works { None } else { Some(Error::Stale) });
            let _ = store.revoke(&1, id);
        }
    }

    #[test]
    fn cancelling_during_synthesis_blocks_replacement_and_discards_even_a_late_success() {
        let store = PaperJobs::default();
        let id = prepared(&store);
        let pull = store.pull(&1, id, 1).ok().unwrap();
        let (started, wait_started) = sync_channel(1);
        let (release, wait_release) = sync_channel(1);
        let thread = std::thread::spawn(move || pull.run_with(|_, flag| {
            started.send(()).unwrap();
            wait_release.recv_timeout(Duration::from_secs(2)).unwrap();
            assert!(flag.load(Ordering::Acquire));
            Ok(vec![9]) // fake ignored cancellation; no old WAV is returned
        }));
        wait_started.recv_timeout(Duration::from_secs(2)).unwrap();
        assert_eq!(store.revoke(&1, id), Ok(()));
        assert!(!store.is_current(&1, id));
        assert_eq!(store.open(2, vec![], 1).err(), Some(Error::Busy));
        release.send(()).unwrap();
        assert_eq!(thread.join().unwrap().err(), Some(Error::Stale));
        assert_ne!(prepared(&store), id);
    }

    #[test]
    fn reader_retirement_before_open_reply_cancels_only_its_own_pending_worker() {
        let store = PaperJobs::default();
        let opening = store.open(1, vec![], 2).ok().unwrap();
        let id = opening.id();
        assert_eq!(store.revoke_scope(&2), Err(Error::Stale));
        assert!(store.is_current(&1, id));
        assert_eq!(store.revoke_scope(&1), Ok(()));
        assert!(!store.is_current(&1, id));
        assert_eq!(store.open(2, vec![], 2).err(), Some(Error::Busy));
        assert_eq!(opening.run_with(|_, _, _, _| panic!("retired worker started")).err(), Some(Error::Stale));
        assert_ne!(prepared(&store), id);
    }

    #[test]
    fn revoking_during_extraction_discards_the_late_plan_and_invalidates_the_id() {
        let store = PaperJobs::default();
        let open = store.open(1, vec![], 2).ok().unwrap();
        let id = open.id();
        let late = open.run_with(|_, _, _, flag| {
            assert_eq!(store.revoke(&1, id), Ok(()));
            assert!(flag.load(Ordering::Acquire));
            assert_eq!(store.open(2, vec![], 1).err(), Some(Error::Busy));
            Ok(doc("遅れて到着した本文。", PageLayout::OneColumn))
        });
        assert_eq!(late.err(), Some(Error::Stale));
        assert!(!store.is_current(&1, id));
        assert_ne!(prepared(&store), id);
    }

    #[test]
    fn cancelled_or_dropped_dispatch_never_starts_and_outcome_error_is_not_retried() {
        let store = PaperJobs::default();
        let opening = store.open(1, vec![], 2).ok().unwrap();
        assert_eq!(store.revoke(&1, opening.id()), Ok(()));
        assert_eq!(opening.run_with(|_, _, _, _| panic!("unexpected worker")).err(), Some(Error::Stale));
        drop(store.open(1, vec![], 2).ok().unwrap()); // queued dispatch never ran
        let id = prepared(&store);
        let result = store.pull(&1, id, 1).ok().unwrap()
            .run_with(|_, _| Err(WorkerError::InvalidOutput));
        assert_eq!(result.err(), Some(Error::Worker(WorkerError::InvalidOutput)));
        assert_eq!(store.pull(&1, id, 1).err(), Some(Error::Stale));
    }
}
