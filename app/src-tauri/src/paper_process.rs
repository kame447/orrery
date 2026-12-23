//! macOS subprocess only. No Tauri command or PDF/file access here.
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const INPUT_MAX: usize = 512;
const HEADER: usize = 44;
const PCM_MAX: usize = 24_000 * 20 * 2;
const OUTPUT_MAX: usize = HEADER + PCM_MAX;
const PDF_INPUT_MAX: usize = 32 * 1024 * 1024;
const PDF_OUTPUT_MAX: usize = 512 * 1024;
const PDF_TEXT_MAX: usize = 80_000;
const TIMEOUT: Duration = Duration::from_secs(8);
const CHECK_MS: libc::c_int = 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Error {
    InvalidInput,
    NotSupported,
    Unavailable,
    WorkerFailed,
    InvalidOutput,
    TimedOut,
    Cancelled,
    Pdf(PdfFault),
}

fn usable(meta: &std::fs::Metadata) -> bool {
    // Package signing establishes identity; the runtime also rejects writable
    // group/world nodes or an unexpected file owner. Never follow a helper symlink.
    let uid = unsafe { libc::geteuid() };
    (meta.uid() == 0 || meta.uid() == uid) && meta.permissions().mode() & 0o022 == 0
}

/// The bundled page reader, for the owned backend's selectable page text.
pub(crate) fn page_reader() -> Option<PathBuf> {
    bundle_helper(Helper::Pdf(1, None)).ok()
}

fn bundle_helper(kind: Helper) -> Result<PathBuf, Error> {
    let executable = std::env::current_exe()
        .and_then(std::fs::canonicalize)
        .map_err(|_| Error::Unavailable)?;
    helper_beside_app(&executable, kind)
}

fn helper_beside_app(executable: &Path, kind: Helper) -> Result<PathBuf, Error> {
    let macos = executable.parent().ok_or(Error::Unavailable)?;
    let contents = macos.parent().ok_or(Error::Unavailable)?;
    let bundle = contents.parent().ok_or(Error::Unavailable)?;
    if macos.file_name().and_then(|s| s.to_str()) != Some("MacOS")
        || contents.file_name().and_then(|s| s.to_str()) != Some("Contents")
        || bundle.extension().and_then(|s| s.to_str()) != Some("app")
    {
        return Err(Error::Unavailable);
    }
    for dir in [bundle, contents, macos] {
        let meta = std::fs::symlink_metadata(dir).map_err(|_| Error::Unavailable)?;
        if !meta.is_dir() || !usable(&meta) {
            return Err(Error::Unavailable);
        }
    }
    let helper = macos.join(kind.name());
    let meta = std::fs::symlink_metadata(&helper).map_err(|_| Error::Unavailable)?;
    if !meta.is_file() || !usable(&meta) || meta.nlink() != 1 || meta.permissions().mode() & 0o111 == 0 {
        return Err(Error::Unavailable);
    }
    Ok(helper)
}

struct OwnedChild(Child);
impl Drop for OwnedChild {
    fn drop(&mut self) {
        if !matches!(self.0.try_wait(), Ok(Some(_))) {
            let _ = self.0.kill();
            loop {
                match self.0.wait() {
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                    _ => break,
                }
            }
        }
    }
}

fn valid_input(text: &str) -> bool {
    !text.trim().is_empty()
        && text.len() <= INPUT_MAX
        && !text
            .chars()
            .any(|c| (c.is_control() && c != '\t') || matches!(c, '\u{2028}' | '\u{2029}'))
}

fn checkpoint(cancelled: &AtomicBool, limit: Instant) -> Result<(), Error> {
    if cancelled.load(Ordering::Acquire) {
        return Err(Error::Cancelled);
    }
    if Instant::now() >= limit {
        return Err(Error::TimedOut);
    }
    Ok(())
}

fn nonblocking(fd: RawFd) -> Result<(), Error> {
    // The descriptors come from the two pipe ends we own.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags == -1 || unsafe { libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK) } == -1 {
        return Err(Error::WorkerFailed);
    }
    Ok(())
}

#[derive(Clone, Copy)]
enum Helper { Chibi, Pdf(u32, Option<u32>) }

impl Helper {
    fn name(self) -> &'static str {
        match self {
            Self::Chibi => "orrery-chibi-speak",
            Self::Pdf(..) => "orrery-pdf-page-reader",
        }
    }
    fn output_cap(self) -> usize {
        match self { Self::Chibi => OUTPUT_MAX, Self::Pdf(..) => PDF_OUTPUT_MAX }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum PdfFault {
    InputReadFailed,
    InvalidPdf,
    Locked,
    CopyNotAllowed,
    PageOutOfRange,
    TextLimit,
    NoText,
    StartNotFound,
    OutputTooLarge,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum PdfWarning {
    RotatedPage,
    UnverifiedLineGeometry,
    PossibleTableOrExtraColumns,
    AmbiguousColumns,
    UnverifiedSegmentText,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum PageLayout {
    OneColumn,
    TwoColumn,
    SourceOrder(PdfWarning),
}

// Intentionally no Debug implementation: never stringify a private page in logs.
pub(crate) struct PdfPage {
    pub(crate) page: u32,
    pub(crate) page_count: u32,
    pub(crate) text: String,
    pub(crate) layout: PageLayout,
    /// For each byte of `text`: its character's number among the page's visible
    /// characters. None for the spaces and line ends the helper put between them.
    pub(crate) places: Vec<Option<u32>>,
}

/// The helper's `[start, count]` runs, one place for every character of `text`
/// except the spaces and line ends it added.
fn places(text: &str, runs: &serde_json::Value) -> Option<Vec<Option<u32>>> {
    let mut left = Vec::new();
    for run in runs.as_array()? {
        let [from, count] = run.as_array()?.as_slice() else { return None };
        let (from, count) = (from.as_u64()?, count.as_u64()?);
        let end = from.checked_add(count).filter(|end| count > 0 && *end <= PDF_TEXT_MAX as u64)?;
        if left.len() + count as usize > text.len() {
            return None;
        }
        left.extend(from as u32..end as u32);
    }
    let mut left = left.into_iter();
    let mut result = Vec::with_capacity(text.len());
    for ch in text.chars() {
        let place = if matches!(ch, ' ' | '\n') { None } else { Some(left.next()?) };
        result.resize(result.len() + ch.len_utf8(), place);
    }
    left.next().is_none().then_some(result)
}

impl PdfPage {
    /// Positions in the original UTF-8 text; never use these as TeX source offsets.
    /// A fallback/table page is available for human reading, not automatic speech.
    pub(crate) fn candidate_paragraphs(&self) -> Vec<std::ops::Range<usize>> {
        if matches!(self.layout, PageLayout::SourceOrder(_)) {
            return Vec::new();
        }
        let mut result = Vec::new();
        let mut start = None;
        let mut pos = 0;
        let push = |result: &mut Vec<_>, from, to| {
            let raw: &str = &self.text[from..to];
            let trimmed = raw.trim();
            if !trimmed.is_empty() {
                let lead = raw.len() - raw.trim_start().len();
                result.push(from + lead..from + lead + trimmed.len());
            }
        };
        for line in self.text.split_inclusive('\n') {
            if line.trim().is_empty() {
                if let Some(from) = start.take() {
                    push(&mut result, from, pos);
                }
            } else if start.is_none() {
                start = Some(pos);
            }
            pos += line.len();
        }
        if let Some(from) = start {
            push(&mut result, from, pos);
        }
        result
    }
}

fn strict_wav(bytes: &[u8]) -> bool {
    if !(HEADER + 2..=OUTPUT_MAX).contains(&bytes.len()) {
        return false;
    }
    let u16_at = |i| u16::from_le_bytes([bytes[i], bytes[i + 1]]);
    let u32_at = |i| u32::from_le_bytes([bytes[i], bytes[i + 1], bytes[i + 2], bytes[i + 3]]);
    let data = &bytes[HEADER..];
    &bytes[0..4] == b"RIFF"
        && u32_at(4) as usize == bytes.len() - 8
        && &bytes[8..16] == b"WAVEfmt "
        && u32_at(16) == 16
        && u16_at(20) == 1
        && u16_at(22) == 1
        && u32_at(24) == 24_000
        && u32_at(28) == 48_000
        && u16_at(32) == 2
        && u16_at(34) == 16
        && &bytes[36..40] == b"data"
        && u32_at(40) as usize == data.len()
        && data.len() % 2 == 0
        && data.iter().any(|b| *b != 0)
}

fn checked_output(status: ExitStatus, bytes: Vec<u8>) -> Result<Vec<u8>, Error> {
    match status.code() {
        Some(0) if strict_wav(&bytes) => Ok(bytes),
        Some(0) => Err(Error::InvalidOutput),
        // This private caller already enforced the entire input wire schema.
        // Among valid input frames, code 65 means unsupported Japanese script.
        Some(65) => Err(Error::NotSupported),
        Some(69) => Err(Error::Unavailable),
        _ => Err(Error::WorkerFailed),
    }
}

fn read_pdf_response(status: ExitStatus, bytes: &[u8], requested: u32) -> Result<PdfPage, Error> {
    use serde_json::Value;
    if !matches!(status.code(), Some(0 | 65)) {
        return Err(Error::WorkerFailed);
    }
    if bytes.len() > PDF_OUTPUT_MAX || bytes.last() != Some(&b'\n')
        || bytes[..bytes.len() - 1].iter().any(|b| matches!(*b, b'\r' | b'\n'))
    {
        return Err(Error::InvalidOutput);
    }
    let result: Value = serde_json::from_slice(bytes).map_err(|_| Error::InvalidOutput)?;
    let object = result.as_object().ok_or(Error::InvalidOutput)?;
    // A readable page also says where on the page its characters are.
    if object.len() != if status.code() == Some(0) { 6 } else { 5 } {
        return Err(Error::InvalidOutput);
    }
    let read_u32 = |key| {
        object.get(key).and_then(Value::as_u64).and_then(|u| u32::try_from(u).ok())
            .ok_or(Error::InvalidOutput)
    };
    let page = read_u32("page")?;
    let page_count = read_u32("page_count")?;
    let text = object.get("text").and_then(Value::as_str).ok_or(Error::InvalidOutput)?;
    let layout = object.get("layout").and_then(Value::as_str).ok_or(Error::InvalidOutput)?;
    let warnings = object.get("warnings").and_then(Value::as_array).ok_or(Error::InvalidOutput)?;
    if page != requested || requested == 0 {
        return Err(Error::InvalidOutput);
    }

    if status.code() == Some(65) {
        let fault = match (layout, text, warnings.as_slice()) {
            ("error", "", [warning]) => match warning.as_str() {
                Some("input_read_failed") => PdfFault::InputReadFailed,
                Some("invalid_pdf") => PdfFault::InvalidPdf,
                Some("locked_pdf") => PdfFault::Locked,
                Some("copy_not_allowed") => PdfFault::CopyNotAllowed,
                Some("page_out_of_range") if page > page_count => PdfFault::PageOutOfRange,
                Some("text_limit") if page <= page_count => PdfFault::TextLimit,
                Some("no_text_layer") if page <= page_count => PdfFault::NoText,
                Some("start_not_found") if page <= page_count => PdfFault::StartNotFound,
                Some("output_too_large") if page <= page_count => PdfFault::OutputTooLarge,
                _ => return Err(Error::InvalidOutput),
            },
            _ => return Err(Error::InvalidOutput),
        };
        return Err(Error::Pdf(fault));
    }

    if page > page_count || text.trim().is_empty() || text.encode_utf16().count() > PDF_TEXT_MAX {
        return Err(Error::InvalidOutput);
    }
    let layout = match (layout, warnings.as_slice()) {
        ("one_column", []) => PageLayout::OneColumn,
        ("two_column", []) => PageLayout::TwoColumn,
        ("source_order", [warning]) => PageLayout::SourceOrder(match warning.as_str() {
            Some("rotated_page") => PdfWarning::RotatedPage,
            Some("unverified_line_geometry") => PdfWarning::UnverifiedLineGeometry,
            Some("possible_table_or_extra_columns") => PdfWarning::PossibleTableOrExtraColumns,
            Some("ambiguous_columns") => PdfWarning::AmbiguousColumns,
            Some("unverified_segment_text") => PdfWarning::UnverifiedSegmentText,
            _ => return Err(Error::InvalidOutput),
        }),
        _ => return Err(Error::InvalidOutput),
    };
    let runs = object.get("at").ok_or(Error::InvalidOutput)?;
    let places = if matches!(layout, PageLayout::SourceOrder(_)) {
        if !runs.as_array().is_some_and(|runs| runs.is_empty()) {
            return Err(Error::InvalidOutput);
        }
        Vec::new()
    } else {
        places(text, runs).ok_or(Error::InvalidOutput)?
    };
    Ok(PdfPage { page, page_count, text: text.to_owned(), layout, places })
}

fn ready(input: Option<RawFd>, output: Option<RawFd>, cancelled: &AtomicBool, limit: Instant) -> Result<(), Error> {
    loop {
        checkpoint(cancelled, limit)?;
        let mut polls = [
            libc::pollfd { fd: input.unwrap_or(-1), events: libc::POLLOUT, revents: 0 },
            libc::pollfd { fd: output.unwrap_or(-1), events: libc::POLLIN, revents: 0 },
        ];
        let remaining_ms = limit.saturating_duration_since(Instant::now()).as_millis();
        let ms = remaining_ms.min(CHECK_MS as u128) as libc::c_int;
        let result = unsafe { libc::poll(polls.as_mut_ptr(), 2, ms.max(1)) };
        if result > 0 {
            if polls.iter().any(|item| item.revents & libc::POLLNVAL != 0) {
                return Err(Error::WorkerFailed);
            }
            return Ok(());
        }
        if result < 0 && io::Error::last_os_error().kind() != io::ErrorKind::Interrupted {
            return Err(Error::WorkerFailed);
        }
    }
}

fn run(kind: Helper, body: &[u8], cancelled: &AtomicBool, limit: Instant) -> Result<(ExitStatus, Vec<u8>), Error> {
    checkpoint(cancelled, limit)?;
    let helper = bundle_helper(kind)?;
    checkpoint(cancelled, limit)?;
    let mut command = Command::new(helper);
    if let Helper::Pdf(page, start) = kind {
        command.arg(page.to_string()).args(start.map(|at| at.to_string()));
    }
    let mut child = OwnedChild(command
        .env_clear().env("LC_CTYPE", "UTF-8").current_dir("/")
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null())
        .spawn().map_err(|_| Error::Unavailable)?);
    let mut input = child.0.stdin.take();
    let mut output = child.0.stdout.take();
    nonblocking(input.as_ref().ok_or(Error::WorkerFailed)?.as_raw_fd())?;
    nonblocking(output.as_ref().ok_or(Error::WorkerFailed)?.as_raw_fd())?;

    let cap = kind.output_cap();
    let mut bytes = Vec::with_capacity(cap);
    let mut tail = body;
    let mut buf = [0u8; 16 * 1024];

    // Always drive both pipes; a non-conforming helper cannot deadlock when
    // it fills stdout before consuming a large PDF. One chunk per direction per pass.
    while input.is_some() || output.is_some() {
        checkpoint(cancelled, limit)?;
        let mut progress = false;
        if let Some(writer) = input.as_mut() {
            if !tail.is_empty() {
                match writer.write(&tail[..tail.len().min(64 * 1024)]) {
                    Ok(0) => return Err(Error::WorkerFailed),
                    Ok(n) => { tail = &tail[n..]; progress = true; }
                    Err(e) if matches!(e.kind(), io::ErrorKind::Interrupted | io::ErrorKind::WouldBlock) => {}
                    // A rejecting helper can close stdin early. Drain only its bounded
                    // reply; a "successful" response after partial input is never accepted.
                    Err(e) if e.kind() == io::ErrorKind::BrokenPipe => {
                        input = None; progress = true;
                    }
                    Err(_) => return Err(Error::WorkerFailed),
                }
            }
            if tail.is_empty() { input = None; progress = true; }
        }
        if let Some(reader) = output.as_mut() {
            match reader.read(&mut buf) {
                Ok(0) => { output = None; progress = true; }
                Ok(n) if n <= cap - bytes.len() => {
                    bytes.extend_from_slice(&buf[..n]); progress = true;
                }
                Ok(_) => return Err(Error::InvalidOutput),
                Err(e) if matches!(e.kind(), io::ErrorKind::Interrupted | io::ErrorKind::WouldBlock) => {}
                Err(_) => return Err(Error::WorkerFailed),
            }
        }
        if !progress && (input.is_some() || output.is_some()) {
            ready(input.as_ref().map(AsRawFd::as_raw_fd),
                  output.as_ref().map(AsRawFd::as_raw_fd), cancelled, limit)?;
        }
    }

    let status = loop {
        checkpoint(cancelled, limit)?;
        match child.0.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => std::thread::sleep(Duration::from_millis(10)),
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {},
            Err(_) => return Err(Error::WorkerFailed),
        }
    };
    if status.success() && !tail.is_empty() {
        return Err(Error::InvalidOutput);
    }
    Ok((status, bytes))
}

/// Blocking: dispatch on a worker, not the UI/event loop. On Stop/scope change
/// set the job's flag (Release) and await it. Do not abandon the owner of a live child.
pub(crate) fn synthesize(text: &str, cancelled: &AtomicBool) -> Result<Vec<u8>, Error> {
    let limit = Instant::now() + TIMEOUT;
    checkpoint(cancelled, limit)?;
    if !valid_input(text) {
        return Err(Error::InvalidInput);
    }
    let (status, bytes) = run(Helper::Chibi, text.as_bytes(), cancelled, limit)?;
    let result = checked_output(status, bytes)?;
    checkpoint(cancelled, limit)?;
    Ok(result)
}

/// One character the voice cannot say, such as a rare kanji in a name, must not
/// end the reading of a paper. Only then is the clip divided to leave it out.
pub(crate) fn synthesize_around(
    text: &str, cancelled: &AtomicBool, speak: &dyn Fn(&str, &AtomicBool) -> Result<Vec<u8>, Error>,
) -> Result<Vec<u8>, Error> {
    match speak(text, cancelled) {
        Err(Error::WorkerFailed) if text.chars().nth(1).is_some() => {}
        result => return result,
    }
    let middle = text.char_indices().nth(text.chars().count() / 2).map_or(0, |(at, _)| at);
    let mut joined: Vec<u8> = Vec::new();
    for half in [text[..middle].trim(), text[middle..].trim()] {
        if half.is_empty() {
            continue;
        }
        match synthesize_around(half, cancelled, speak) {
            Ok(wav) if joined.is_empty() => joined = wav,
            Ok(wav) => joined.extend_from_slice(&wav[HEADER..]),
            Err(Error::WorkerFailed | Error::NotSupported) => {}
            Err(error) => return Err(error),
        }
    }
    if joined.is_empty() {
        return Err(Error::WorkerFailed);
    }
    let size = joined.len() as u32;
    joined[4..8].copy_from_slice(&(size - 8).to_le_bytes());
    joined[40..44].copy_from_slice(&(size - HEADER as u32).to_le_bytes());
    if strict_wav(&joined) { Ok(joined) } else { Err(Error::WorkerFailed) }
}

/// The caller must bind bytes and page to the exact authenticated local viewer
/// before and after this call. This function cannot open a filesystem path.
/// `start` counts the page's visible characters, as the helper reports them.
pub(crate) fn extract_page(pdf: &[u8], page: u32, start: Option<u32>, cancelled: &AtomicBool) -> Result<PdfPage, Error> {
    let limit = Instant::now() + TIMEOUT;
    checkpoint(cancelled, limit)?;
    if pdf.len() > PDF_INPUT_MAX || !pdf.starts_with(b"%PDF-") || !(1..=999_999).contains(&page)
        || start.is_some_and(|at| at as usize > PDF_TEXT_MAX)
    {
        return Err(Error::InvalidInput);
    }
    let (status, bytes) = run(Helper::Pdf(page, start), pdf, cancelled, limit)?;
    let result = read_pdf_response(status, &bytes, page);
    checkpoint(cancelled, limit)?;
    result
}

/// Speech length of one character, in units of an ordinary kana or kanji. The voice
/// helper refuses more than 20 seconds; digits and symbols are read out as whole words.
fn weight(ch: char) -> usize {
    if ch.is_alphabetic() || ch.is_whitespace() { 2 } else if ch.is_ascii() || ch.is_numeric() { 5 } else { 2 }
}

/// About 80 kana or kanji: 13 seconds, well inside the voice helper's limit.
const CLIP_WEIGHT_MAX: usize = 160;

fn wide(ch: char) -> bool {
    ch >= '\u{2e80}'
}

/// Wrapped lines become one line. Japanese continues without a space; a Latin
/// word at the line end keeps one. A gap inside a line of Japanese divides a
/// heading or a table cell from what follows, so it is read as a pause.
/// `places` belongs to the bytes of `paragraph`; the second result to those of the
/// joined text, with None for what is added here.
fn unwrap_lines(paragraph: &str, places: &[Option<u32>]) -> (String, Vec<Option<u32>>) {
    let mut joined = String::with_capacity(paragraph.len());
    let mut kept = Vec::with_capacity(paragraph.len());
    for line in paragraph.lines() {
        for (at, part) in line.split_whitespace().enumerate() {
            if let Some(last) = joined.chars().last() {
                if !(wide(last) && part.starts_with(wide)) {
                    joined.push(' ');
                } else if at > 0 && last.is_alphanumeric() && part.starts_with(char::is_alphanumeric) {
                    joined.push('、');
                }
            }
            kept.resize(joined.len(), None);
            let offset = part.as_ptr() as usize - paragraph.as_ptr() as usize;
            kept.extend_from_slice(&places[offset..offset + part.len()]);
            joined.push_str(part);
        }
    }
    (joined, kept)
}

/// Byte offset of the longest natural beginning that fits one clip.
fn clip_end(text: &str) -> usize {
    let (mut used, mut sentence, mut pause, mut last) = (0, 0, 0, 0);
    let mut chars = text.char_indices().peekable();
    while let Some((at, ch)) = chars.next() {
        used += weight(ch);
        let after = at + ch.len_utf8();
        if used > CLIP_WEIGHT_MAX || after > INPUT_MAX {
            return [sentence, pause, last].into_iter().find(|end| *end > 0).unwrap_or(after);
        }
        last = after;
        let next = chars.peek().map(|(_, c)| *c);
        match ch {
            '。' | '！' | '？' | '!' | '?' => sentence = after,
            // Not the point of a number such as 3．5 or 6.10.
            '．' if !next.is_some_and(char::is_numeric) => sentence = after,
            '.' if next.is_some_and(char::is_whitespace) => sentence = after,
            '、' | '，' | ';' | '；' | ':' | '：' | ' ' => pause = after,
            ',' if !next.is_some_and(char::is_numeric) => pause = after,
            _ => {}
        }
    }
    text.len()
}

/// One clip of speech and the page characters that it reads, counted like a line's
/// `start`: half-open `[from, to)` spans in reading order, never empty. Reading
/// order need not be page order, as in a table.
pub(crate) struct SpeechClip {
    pub(crate) text: String,
    pub(crate) spans: Vec<[u32; 2]>,
}

/// Divide a page into clips the voice helper can always finish. The raw page
/// text is untouched; only this separate speech copy is unwrapped.
pub(crate) fn speech_clips(page: &PdfPage) -> Result<Vec<SpeechClip>, Error> {
    const CLIP_COUNT_MAX: usize = 256;
    if matches!(page.layout, PageLayout::SourceOrder(_)) {
        return Err(Error::NotSupported);
    }
    let mut clips = Vec::new();
    for range in page.candidate_paragraphs() {
        let (line, places) = unwrap_lines(&page.text[range.clone()], &page.places[range]);
        let mut tail = line.as_str();
        while !tail.is_empty() {
            let end = clip_end(tail);
            let clip = tail[..end].trim();
            if clips.len() >= CLIP_COUNT_MAX || !valid_input(clip) {
                return Err(Error::NotSupported);
            }
            let at = clip.as_ptr() as usize - line.as_ptr() as usize;
            let mut spans: Vec<[u32; 2]> = Vec::new();
            for place in clip.char_indices().filter_map(|(byte, _)| places[at + byte]) {
                match spans.last_mut() {
                    Some(span) if span[1] == place => span[1] += 1,
                    _ => spans.push([place, place + 1]),
                }
            }
            // Nothing but an added pause has no place, and nothing to say.
            if !spans.is_empty() {
                clips.push(SpeechClip { text: clip.to_owned(), spans });
            }
            tail = tail[end..].trim_start();
        }
    }
    if clips.is_empty() { return Err(Error::NotSupported); }
    Ok(clips)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::process::ExitStatusExt;

    /// A page whose characters are numbered in text order.
    fn page(text: String, layout: PageLayout) -> PdfPage {
        let mut next = 0..;
        let places = text.chars().flat_map(|c| {
            let place = if c.is_whitespace() { None } else { next.next() };
            std::iter::repeat_n(place, c.len_utf8())
        }).collect();
        PdfPage {page: 1, page_count: 1, text, layout, places}
    }

    fn texts(clips: &[SpeechClip]) -> Vec<&str> {
        clips.iter().map(|c| c.text.as_str()).collect()
    }

    fn sample() -> Vec<u8> {
        let mut bytes = b"RIFF\x26\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00".to_vec();
        bytes.extend(24_000u32.to_le_bytes());
        bytes.extend(48_000u32.to_le_bytes());
        bytes.extend(b"\x02\x00\x10\x00data\x02\x00\x00\x00\x01\x00");
        bytes
    }

    #[test]
    fn admits_only_complete_successful_canonical_wav() {
        let good = sample();
        assert_eq!(checked_output(ExitStatus::from_raw(0), good.clone()).unwrap(), good);
        for offset in [0, 4, 8, 16, 20, 22, 24, 28, 32, 34, 36, 40] {
            let mut bad = sample();
            bad[offset] ^= 0xff;
            assert_eq!(checked_output(ExitStatus::from_raw(0), bad), Err(Error::InvalidOutput));
        }
        for (n, want) in [(65, Error::NotSupported), (69, Error::Unavailable), (70, Error::WorkerFailed)] {
            assert_eq!(checked_output(ExitStatus::from_raw(n << 8), sample()), Err(want));
        }
        let mut trailing = sample();
        trailing.push(0);
        assert!(!strict_wav(&trailing));
        let mut silent = sample();
        silent[44] = 0;
        assert!(!strict_wav(&silent));
        assert!(!strict_wav(&sample()[..45]));
        assert!(!strict_wav(&vec![0; OUTPUT_MAX + 1]));
    }

    #[test]
    fn short_wire_and_cancel_are_fail_closed() {
        for bad in ["", "　", "一。\n二。", "一\u{2028}二", "x\0", "x\u{7f}"] {
            assert!(!valid_input(bad));
        }
        assert!(valid_input(&"x".repeat(INPUT_MAX)));
        assert!(!valid_input(&"x".repeat(INPUT_MAX + 1)));
        assert!(valid_input("本文の引用です。"));
        assert_eq!(checkpoint(&AtomicBool::new(true), Instant::now() + TIMEOUT), Err(Error::Cancelled));
        assert_eq!(checkpoint(&AtomicBool::new(false), Instant::now()), Err(Error::TimedOut));
        assert_eq!(helper_beside_app(Path::new("/tmp/orrery"), Helper::Chibi), Err(Error::Unavailable));
    }

    fn pdf_response(page: u32, count: u32, text: &str, layout: &str, warnings: &[&str]) -> Vec<u8> {
        let mut reply = serde_json::json!({
            "page": page, "page_count": count, "text": text, "layout": layout, "warnings": warnings,
        });
        if layout != "error" {
            let ink = text.chars().filter(|c| !matches!(c, ' ' | '\n')).count();
            let runs = if layout == "source_order" { vec![] } else { vec![[0, ink]] };
            reply["at"] = serde_json::json!(runs);
        }
        let mut out = serde_json::to_vec(&reply).unwrap();
        out.push(b'\n');
        out
    }

    #[test]
    fn pdf_success_is_page_bound_and_preserves_paragraphs_and_warnings() {
        let good = pdf_response(2, 3, " あ\n投票。\n\n 二つ。 ", "two_column", &[]);
        let read = read_pdf_response(ExitStatus::from_raw(0), &good, 2).ok().unwrap();
        let parts: Vec<_> = read.candidate_paragraphs().into_iter().map(|r| &read.text[r]).collect();
        assert_eq!(parts, ["あ\n投票。", "二つ。"]);
        assert_eq!((read.page, read.page_count, read.layout), (2, 3, PageLayout::TwoColumn));
        assert_eq!(read_pdf_response(ExitStatus::from_raw(0), &good, 1).err(), Some(Error::InvalidOutput));

        let fallback = pdf_response(2, 3, "表の内容。", "source_order", &["possible_table_or_extra_columns"]);
        let result = read_pdf_response(ExitStatus::from_raw(0), &fallback, 2).ok().unwrap();
        assert_eq!(result.layout, PageLayout::SourceOrder(PdfWarning::PossibleTableOrExtraColumns));
        assert!(result.candidate_paragraphs().is_empty());
        assert_eq!(result.text, "表の内容。");

        let bad = pdf_response(2, 3, "表の内容。", "source_order", &["unrecognised"]);
        assert_eq!(read_pdf_response(ExitStatus::from_raw(0), &bad, 2).err(), Some(Error::InvalidOutput));
        let refused = pdf_response(2, 3, "", "error", &["copy_not_allowed"]);
        assert_eq!(read_pdf_response(ExitStatus::from_raw(65 << 8), &refused, 2).err(), Some(Error::Pdf(PdfFault::CopyNotAllowed)));
        assert_eq!(read_pdf_response(ExitStatus::from_raw(0), &refused, 2).err(), Some(Error::InvalidOutput));
        assert_eq!(read_pdf_response(ExitStatus::from_raw(0), b"", 2).err(), Some(Error::InvalidOutput));
        let mut trailing = good.clone();
        trailing.extend(b"{}\n");
        assert_eq!(read_pdf_response(ExitStatus::from_raw(0), &trailing, 2).err(), Some(Error::InvalidOutput));
    }

    #[test]
    fn clips_keep_every_character_in_order_and_stay_short() {
        let long = "今朝の庭では，北側の花壇と南側の花壇で色が少し違うことがある．".repeat(40);
        let raw = format!("{}\n次の行\nです。\n\n水やりは毎朝早く行う。", long);
        let page = page(raw.clone(), PageLayout::TwoColumn);
        let clips = speech_clips(&page).unwrap();
        // Each range names exactly the characters of its clip, in order.
        let ink: Vec<char> = raw.chars().filter(|c| !c.is_whitespace()).collect();
        for clip in &clips {
            let read: String = clip.spans.iter().flat_map(|s| &ink[s[0] as usize..s[1] as usize]).collect();
            assert_eq!(read, clip.text);
        }
        let clips = texts(&clips);
        assert!(clips.iter().all(|c| valid_input(c) && c.chars().map(weight).sum::<usize>() <= CLIP_WEIGHT_MAX));
        assert_eq!(clips.concat(), raw.replace('\n', ""));
        // Full stops of both Japanese styles end a clip; the wrapped line has no pause.
        assert!(clips[0].ends_with('．'));
        assert!(clips.iter().any(|c| c.contains("次の行です。")));
        assert_eq!(clips.last(), Some(&"水やりは毎朝早く行う。"));
        assert_eq!(page.text, raw);
    }

    #[test]
    fn spans_keep_page_numbers_across_added_pauses_silent_text_and_table_order() {
        // Ten characters of a figure are not read; the last row is out of page order.
        let reply = serde_json::json!({
            "page": 1, "page_count": 1, "text": "概要 本文の\n続き。\n\n次の 文。", "layout": "one_column",
            "warnings": [], "at": [[100, 5], [115, 3], [300, 2], [200, 2]],
        });
        let mut bytes = serde_json::to_vec(&reply).unwrap();
        bytes.push(b'\n');
        let read = read_pdf_response(ExitStatus::from_raw(0), &bytes, 1).ok().unwrap();
        let clips = speech_clips(&read).unwrap();
        let spans: Vec<_> = clips.iter().map(|c| (c.text.as_str(), c.spans.clone())).collect();
        assert_eq!(spans, [
            ("概要、本文の続き。", vec![[100, 105], [115, 118]]),
            ("次の、文。", vec![[300, 302], [200, 202]]),
        ]);
        for bad in [serde_json::json!([[100, 11]]), serde_json::json!([[100, 13]]), serde_json::json!([[79_999, 12]]), serde_json::json!([[0]])] {
            assert!(places("概要 本文の\n続き。\n\n次の 文。", &bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn a_clip_is_read_without_the_one_character_the_voice_cannot_say() {
        let quiet = AtomicBool::new(false);
        let speak = |text: &str, _: &AtomicBool| {
            if text.contains('龘') { Err(Error::WorkerFailed) } else { Ok(sample()) }
        };
        let wav = synthesize_around("花の名は龘である。", &quiet, &speak).unwrap();
        assert!(strict_wav(&wav) && wav.len() > sample().len());
        assert_eq!(synthesize_around("龘", &quiet, &speak), Err(Error::WorkerFailed));
        let stopped = |_: &str, _: &AtomicBool| Err(Error::Cancelled);
        assert_eq!(synthesize_around("本文。", &quiet, &stopped), Err(Error::Cancelled));
    }

    #[test]
    fn unbroken_or_numeric_text_is_divided_instead_of_refusing_the_page() {
        let clips = speech_clips(&page("あ".repeat(500), PageLayout::OneColumn)).unwrap();
        assert_eq!(texts(&clips).concat(), "あ".repeat(500));
        let numbers = "図12、表3、第6.8節、p<0.123、M=1.23、SD=4.56、N=10、t(9)=1.23、d=0.45とした．";
        let clips = speech_clips(&page(numbers.to_owned(), PageLayout::OneColumn)).unwrap();
        assert!(clips.len() > 1 && texts(&clips).concat() == numbers);
        let joined = |raw: &str| unwrap_lines(raw, &vec![None; raw.len()]).0;
        assert_eq!(joined("the garden\npath と\n呼ぶ"), "the garden path と呼ぶ");
        assert_eq!(joined("概要 花壇の\n手入れ， 続き"), "概要、花壇の手入れ， 続き".replace(' ', ""));
        let unknown = PageLayout::SourceOrder(PdfWarning::UnverifiedLineGeometry);
        assert_eq!(speech_clips(&page("本文。".to_owned(), unknown)).err(), Some(Error::NotSupported));
    }
}
